"""Single-table DynamoDB access for Phir Milenge.

Key design (table: PK, SK; TTL attribute: expires_at)

  Entity          PK                         SK                     Notes
  --------------  -------------------------  ---------------------  -------------------------------------------
  Cluster         CLUSTER#<cluster_id>       META                   desk_id, mode, anchor, status (derived)
  Node            CLUSTER#<cluster_id>       NODE#<person_id>       status, age, marks, qr_token?, face_id?
  QR band         (on the Node item)                                qr_token -> GSI QrTokenIndex (sparse)
  Anchor dedupe   ANCHOR#<sha256(phone)>     META                   -> cluster_id (stops duplicate tickets)
  Status link     STATUSLINK#<token>         META                   -> cluster_id (family's no-login link)
  Candidate pair  PAIR#<pair_id>             META                   desk_id, nodes, approvers, pickup hash
  Audit           AUDIT#<chain>              SEQ#<000000n>          hash-chained, see audit.py
  WebSocket       WS#<cluster_id>            CONN#<connection_id>   family status-page connections
  Counts          COUNTS                     GLOBAL                 anonymised totals for the public board
  Id counter      COUNTER#cluster            META                   CLUSTER-<n>

  GSI QrTokenIndex   PK qr_token                       (Node items that carry a band)
  GSI StatusIndex    PK gsi1pk, SK gsi1sk              overloaded, sparse:
                     STATUS#missing  / <cluster>#<person>   -> every missing person (Ishaara + matching)
                     QUEUE#<desk_id> / <created_at>#<pair>  -> a desk's verification queue

Every item gets expires_at = now + RETENTION_DAYS (DynamoDB TTL purge).
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", "7"))

# ---------------------------------------------------------------- statuses

SAFE = "safe"
MISSING = "missing"
FOUND_UNVERIFIED = "found_unverified"
HANDOVER_PENDING = "handover_pending"
REUNITED = "reunited"
NODE_STATUSES = {SAFE, MISSING, FOUND_UNVERIFIED, HANDOVER_PENDING, REUNITED}
OPEN_STATUSES = {MISSING, FOUND_UNVERIFIED, HANDOVER_PENDING}

# Allowed node transitions. Anything else is refused by a conditional write.
TRANSITIONS: dict[str, set[str]] = {
    SAFE: {MISSING, FOUND_UNVERIFIED, HANDOVER_PENDING},  # band scanned before anyone reported him
    MISSING: {FOUND_UNVERIFIED, HANDOVER_PENDING},  # QR fast path skips the queue
    FOUND_UNVERIFIED: {HANDOVER_PENDING, MISSING},  # "Not the same" puts him back to missing
    HANDOVER_PENDING: {REUNITED, MISSING},          # escalation timeout / wrong family at pickup
    REUNITED: set(),
}

CLUSTER_REGISTERED = "REGISTERED"            # preventive cluster, nobody lost
CLUSTER_OPEN = "OPEN"                        # someone lost, nobody back yet
CLUSTER_PARTIAL = "PARTIALLY_RESOLVED"       # someone back, someone still lost
CLUSTER_RESOLVED = "RESOLVED"                # everyone who was lost is back


def derive_cluster_status(node_statuses: Iterable[str]) -> str:
    statuses = list(node_statuses)
    open_ = any(s in OPEN_STATUSES for s in statuses)
    any_reunited = any(s == REUNITED for s in statuses)
    if not open_:
        return CLUSTER_RESOLVED if any_reunited else CLUSTER_REGISTERED
    return CLUSTER_PARTIAL if any_reunited else CLUSTER_OPEN


class TransitionError(Exception):
    pass


class NotFound(Exception):
    pass


# ---------------------------------------------------------------- helpers


def now() -> int:
    return int(time.time())


def expiry(ts: int | None = None) -> int:
    return (ts or now()) + RETENTION_DAYS * 86400


def new_qr_token() -> str:
    """Opaque band token. Never contains the cluster id; resolving it needs Cognito."""
    return f"QR-{uuid.uuid4()}"


def anchor_hash(phone_or_chat: str) -> str:
    digits = "".join(ch for ch in phone_or_chat if ch.isdigit()) or phone_or_chat
    return hashlib.sha256(digits[-10:].encode()).hexdigest()


def _clean(item: dict) -> dict:
    """Decimal -> int/float for JSON responses."""
    out = {}
    for k, v in item.items():
        if isinstance(v, Decimal):
            v = int(v) if v == v.to_integral_value() else float(v)
        out[k] = v
    return out


def _av(item: dict) -> dict:
    """Drop None values. The resource-bound client serialises Python types itself."""
    return {k: v for k, v in item.items() if v is not None}


@dataclass
class NewMember:
    name: str
    age: int | None = None
    marks: str = ""
    status: str = MISSING
    with_band: bool = False
    district: str = ""
    village: str = ""
    gender: str = ""
    last_seen_zone: str = ""          # zone id from data/zones.json, "" = unknown
    last_seen_at: int | None = None   # epoch seconds
    share_photo: bool = False         # family agreed: searching volunteers may see the photo


# ---------------------------------------------------------------- repository


class Repo:
    def __init__(self, table_name: str | None = None, dynamodb=None):
        self.ddb = dynamodb or boto3.resource("dynamodb")
        self.table = self.ddb.Table(table_name or os.environ["TABLE_NAME"])
        self.client = self.table.meta.client

    # -------------------------------------------------------- ids

    def _next_cluster_id(self) -> str:
        r = self.table.update_item(
            Key={"PK": "COUNTER#cluster", "SK": "META"},
            UpdateExpression="ADD n :one",
            ExpressionAttributeValues={":one": 1},
            ReturnValues="UPDATED_NEW",
        )
        return f"CLUSTER-{int(r['Attributes']['n']) + 100}"

    # -------------------------------------------------------- clusters

    def create_cluster(
        self,
        desk_id: str,
        mode: str,
        anchor_contact: str,
        members: list[NewMember],
        created_by: str,
        _retry: bool = False,
    ) -> dict:
        """Create a preventive or reactive cluster in one transaction.

        If this anchor contact already has a cluster that is not RESOLVED, no new
        ticket is made: the members are added to the existing cluster instead.
        """
        if mode not in {"preventive", "reactive"}:
            raise ValueError("mode must be preventive or reactive")
        ahash = anchor_hash(anchor_contact)
        existing = self.table.get_item(Key={"PK": f"ANCHOR#{ahash}", "SK": "META"}).get("Item")
        if existing:
            cid = existing["cluster_id"]
            meta = self.get_cluster_meta(cid)
            if meta and meta.get("status") != CLUSTER_RESOLVED:
                nodes = [self.add_node(cid, m) for m in members]
                return {"cluster_id": cid, "deduplicated": True, "nodes": nodes,
                        "status_link_token": meta.get("status_link_token")}

        cid = self._next_cluster_id()
        ts = now()
        exp = expiry(ts)
        link_token = uuid.uuid4().hex
        node_items = [self._node_item(cid, m, ts, exp) for m in members]
        status = derive_cluster_status(n["status"] for n in node_items)
        meta = {
            "PK": f"CLUSTER#{cid}", "SK": "META", "type": "CLUSTER",
            "cluster_id": cid, "desk_id": desk_id, "mode": mode,
            "anchor_hash": ahash, "anchor_contact": anchor_contact, "anchor_chat_id": None,
            "status": status, "status_link_token": link_token,
            "alerts_subscribed": True,
            "created_by": created_by, "created_at": ts, "expires_at": exp,
        }
        anchor = {"PK": f"ANCHOR#{ahash}", "SK": "META", "cluster_id": cid, "expires_at": exp}
        link = {"PK": f"STATUSLINK#{link_token}", "SK": "META", "cluster_id": cid, "expires_at": exp}
        tn = self.table.name
        # The anchor row is the lock against two desks opening the same family at once:
        # it must be absent, or still point at the RESOLVED cluster we just looked at.
        if existing:
            anchor_put = {"TableName": tn, "Item": _av(anchor),
                          "ConditionExpression": "cluster_id = :old",
                          "ExpressionAttributeValues": {":old": existing["cluster_id"]}}
        else:
            anchor_put = {"TableName": tn, "Item": _av(anchor),
                          "ConditionExpression": "attribute_not_exists(PK)"}
        items = [
            {"Put": {"TableName": tn, "Item": _av(meta), "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Put": anchor_put},
            {"Put": {"TableName": tn, "Item": _av(link)}},
        ] + [{"Put": {"TableName": tn, "Item": _av(n)}} for n in node_items]
        if len(items) > 100:
            raise ValueError("too many members for one cluster")
        try:
            self.client.transact_write_items(TransactItems=items)
        except ClientError as e:
            if e.response["Error"]["Code"] == "TransactionCanceledException" and not _retry:
                # Lost the race: someone else just opened this family. Join theirs.
                return self.create_cluster(desk_id, mode, anchor_contact, members, created_by, _retry=True)
            raise
        self._bump_counts(reported=sum(1 for n in node_items if n["status"] == MISSING))
        return {"cluster_id": cid, "deduplicated": False,
                "nodes": [_clean(n) for n in node_items], "status_link_token": link_token}

    def _node_item(self, cid: str, m: NewMember, ts: int, exp: int) -> dict:
        if m.status not in NODE_STATUSES:
            raise ValueError(f"bad status {m.status}")
        pid = f"P-{uuid.uuid4().hex[:10]}"
        item: dict[str, Any] = {
            "PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}", "type": "NODE",
            "cluster_id": cid, "person_id": pid, "name": m.name, "age": m.age,
            "marks": m.marks, "gender": m.gender, "district": m.district, "village": m.village,
            "status": m.status, "consent_recorded": False,
            "last_seen_zone": m.last_seen_zone or None, "last_seen_at": m.last_seen_at,
            "share_photo": m.share_photo,
            "created_at": ts, "updated_at": ts, "expires_at": exp,
        }
        if m.with_band:
            item["qr_token"] = new_qr_token()
        if m.status == MISSING:
            item["gsi1pk"] = "STATUS#missing"
            item["gsi1sk"] = f"{cid}#{pid}"
        return {k: v for k, v in item.items() if v is not None}

    def add_node(self, cid: str, m: NewMember) -> dict:
        item = self._node_item(cid, m, now(), expiry())
        self.table.put_item(Item=item)
        if m.status == MISSING:
            self._bump_counts(reported=1)
        self.refresh_cluster_status(cid)
        return _clean(item)

    def get_cluster_meta(self, cid: str) -> dict | None:
        it = self.table.get_item(Key={"PK": f"CLUSTER#{cid}", "SK": "META"}).get("Item")
        return _clean(it) if it else None

    def get_cluster(self, cid: str) -> dict:
        items = self.table.query(KeyConditionExpression=Key("PK").eq(f"CLUSTER#{cid}"))["Items"]
        meta = next((i for i in items if i["SK"] == "META"), None)
        if not meta:
            raise NotFound(cid)
        nodes = [_clean(i) for i in items if i["SK"].startswith("NODE#")]
        return {**_clean(meta), "nodes": nodes}

    def get_node(self, cid: str, pid: str) -> dict:
        it = self.table.get_item(Key={"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}"}).get("Item")
        if not it:
            raise NotFound(pid)
        return _clean(it)

    def refresh_cluster_status(self, cid: str) -> str:
        c = self.get_cluster(cid)
        status = derive_cluster_status(n["status"] for n in c["nodes"])
        # Alerts stay on until every lost member is back.
        self.table.update_item(
            Key={"PK": f"CLUSTER#{cid}", "SK": "META"},
            UpdateExpression="SET #s = :s, alerts_subscribed = :a",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": status, ":a": status != CLUSTER_RESOLVED},
        )
        return status

    def bind_anchor_chat(self, cid: str, chat_id: str) -> None:
        self.table.update_item(
            Key={"PK": f"CLUSTER#{cid}", "SK": "META"},
            UpdateExpression="SET anchor_chat_id = :c",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":c": str(chat_id)},
        )

    def cluster_for_status_link(self, token: str) -> str | None:
        it = self.table.get_item(Key={"PK": f"STATUSLINK#{token}", "SK": "META"}).get("Item")
        return it["cluster_id"] if it else None

    # -------------------------------------------------------- node status

    def set_node_status(self, cid: str, pid: str, new: str, **extra: Any) -> dict:
        """Conditional transition; refuses jumps not in TRANSITIONS and lost races."""
        cur = self.get_node(cid, pid)["status"]
        if new not in TRANSITIONS.get(cur, set()):
            raise TransitionError(f"{pid}: {cur} -> {new} not allowed")
        names = {"#s": "status"}
        values: dict[str, Any] = {":new": new, ":cur": cur, ":t": now()}
        sets = ["#s = :new", "updated_at = :t"]
        for i, (k, v) in enumerate(extra.items()):
            names[f"#e{i}"] = k
            values[f":e{i}"] = v
            sets.append(f"#e{i} = :e{i}")
        if new == MISSING:
            sets += ["gsi1pk = :g", "gsi1sk = :gs"]
            values[":g"] = "STATUS#missing"
            values[":gs"] = f"{cid}#{pid}"
            expr = "SET " + ", ".join(sets)
        else:
            expr = "SET " + ", ".join(sets) + " REMOVE gsi1pk, gsi1sk"
        try:
            r = self.table.update_item(
                Key={"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}"},
                UpdateExpression=expr,
                ConditionExpression="#s = :cur",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise TransitionError(f"{pid}: status changed concurrently") from e
            raise
        if new == REUNITED:
            self._bump_counts(reunited=1)
        if new == FOUND_UNVERIFIED:
            self._bump_counts(matched=1)
        self.refresh_cluster_status(cid)
        return _clean(r["Attributes"])

    def record_consent(self, cid: str, pid: str, clip_key: str, volunteer_id: str) -> None:
        self.table.update_item(
            Key={"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}"},
            UpdateExpression="SET consent_recorded = :t, consent_clip = :k, consent_by = :v, consent_at = :ts",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":t": True, ":k": clip_key, ":v": volunteer_id, ":ts": now()},
        )

    # -------------------------------------------------------- QR fast path

    def resolve_qr(self, qr_token: str) -> dict | None:
        r = self.table.query(
            IndexName="QrTokenIndex",
            KeyConditionExpression=Key("qr_token").eq(qr_token),
            Limit=2,
        )
        items = r["Items"]
        if len(items) != 1:  # unknown or (impossible) duplicate token: fail closed
            return None
        return _clean(items[0])

    def list_missing(self, limit: int = 500) -> list[dict]:
        out, kwargs = [], {"IndexName": "StatusIndex",
                           "KeyConditionExpression": Key("gsi1pk").eq("STATUS#missing")}
        while True:
            r = self.table.query(**kwargs)
            out += [_clean(i) for i in r["Items"]]
            if "LastEvaluatedKey" not in r or len(out) >= limit:
                return out[:limit]
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def control_room_records(self) -> list[dict]:
        """All reported/missing-person records across desks for Control Room / admin."""
        clusters: dict[str, dict] = {}
        nodes: list[dict] = []
        kw: dict[str, Any] = {
            "FilterExpression": Attr("type").is_in(["CLUSTER", "NODE"]),
        }
        while True:
            r = self.table.scan(**kw)
            for item in r.get("Items", []):
                cid = item.get("cluster_id", "")
                if not cid.startswith("CLUSTER-"):
                    continue
                if item.get("type") == "CLUSTER":
                    clusters[cid] = item
                elif item.get("type") == "NODE":
                    nodes.append(item)
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

        records = []
        for n in nodes:
            if n.get("status") == SAFE:
                continue
            c = clusters.get(n["cluster_id"], {})
            records.append({
                "cluster_id": n["cluster_id"],
                "person_id": n["person_id"],
                "name": n.get("name", ""),
                "age": int(n["age"]) if n.get("age") is not None else None,
                "gender": n.get("gender", ""),
                "district": n.get("district", ""),
                "marks": n.get("marks", ""),
                "status": n.get("status", MISSING),
                "desk_id": c.get("desk_id", ""),
                "anchor_contact": c.get("anchor_contact", ""),
                "anchor_linked": bool(c.get("anchor_chat_id")),
                "created_by": c.get("created_by", ""),
                "found_at_desk": n.get("found_at_desk", ""),
                "found_by": n.get("found_by", ""),
                "created_at": int(n.get("created_at") or c.get("created_at") or 0),
                "updated_at": int(n.get("updated_at") or n.get("created_at") or 0),
            })
        records.sort(key=lambda x: x["created_at"], reverse=True)
        return records

    # -------------------------------------------------------- candidate pairs

    def create_pair(self, desk_id: str, missing: tuple[str, str], found: tuple[str, str],
                    source: str, score: float | None) -> dict:
        pid = f"PAIR-{uuid.uuid4().hex[:10]}"
        ts = now()
        item = {
            "PK": f"PAIR#{pid}", "SK": "META", "type": "PAIR", "pair_id": pid, "desk_id": desk_id,
            "missing_cluster": missing[0], "missing_node": missing[1],
            "found_cluster": found[0], "found_node": found[1],
            "source": source, "score": Decimal(str(round(score, 2))) if score is not None else None,
            "status": "pending_review", "approvers": [],
            "gsi1pk": f"QUEUE#{desk_id}", "gsi1sk": f"{ts:012d}#{pid}",
            "created_at": ts, "expires_at": expiry(ts),
        }
        self.table.put_item(Item={k: v for k, v in item.items() if v is not None})
        return _clean(item)

    def get_pair(self, pair_id: str) -> dict:
        it = self.table.get_item(Key={"PK": f"PAIR#{pair_id}", "SK": "META"}).get("Item")
        if not it:
            raise NotFound(pair_id)
        return _clean(it)

    def desk_queue(self, desk_id: str) -> list[dict]:
        r = self.table.query(IndexName="StatusIndex",
                             KeyConditionExpression=Key("gsi1pk").eq(f"QUEUE#{desk_id}"))
        return [_clean(i) for i in r["Items"]]

    def add_approval(self, pair_id: str, volunteer_id: str) -> dict:
        """Append an approver; the condition stops the same volunteer twice and races."""
        r = self.table.update_item(
            Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
            UpdateExpression="SET approvers = list_append(approvers, :v)",
            ConditionExpression="#s = :p AND NOT contains(approvers, :vid)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":v": [volunteer_id], ":vid": volunteer_id, ":p": "pending_review"},
            ReturnValues="ALL_NEW",
        )
        return _clean(r["Attributes"])

    def add_restart_approval(self, pair_id: str, volunteer_id: str) -> dict:
        """Like add_approval, for restarting an escalated handover."""
        r = self.table.update_item(
            Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
            UpdateExpression="SET restarters = list_append(if_not_exists(restarters, :empty), :v)",
            ConditionExpression="#s = :e AND (attribute_not_exists(restarters) OR NOT contains(restarters, :vid))",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":v": [volunteer_id], ":vid": volunteer_id, ":e": "escalated",
                                       ":empty": []},
            ReturnValues="ALL_NEW",
        )
        return _clean(r["Attributes"])

    def restart_pair(self, pair_id: str) -> dict:
        """escalated -> handover_pending with a clean slate; bumps the restart counter."""
        r = self.table.update_item(
            Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
            UpdateExpression="SET #s = :h, code_attempts = :z, restarts = if_not_exists(restarts, :z) + :one"
                             " REMOVE restarters, task_token, pickup_hash",
            ConditionExpression="#s = :e",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":h": "handover_pending", ":e": "escalated", ":z": 0, ":one": 1},
            ReturnValues="ALL_NEW",
        )
        return _clean(r["Attributes"])

    def set_pair_status(self, pair_id: str, expected: str, new: str, **extra: Any) -> dict:
        names = {"#s": "status"}
        values: dict[str, Any] = {":new": new, ":exp": expected}
        sets = ["#s = :new"]
        for i, (k, v) in enumerate(extra.items()):
            names[f"#e{i}"] = k
            values[f":e{i}"] = v
            sets.append(f"#e{i} = :e{i}")
        # Pairs stay in the desk queue while the desk still has work: review, pickup code,
        # or restarting a handover that escalated.
        remove = " REMOVE gsi1pk, gsi1sk" if new not in ("pending_review", "handover_pending", "escalated") else ""
        r = self.table.update_item(
            Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
            UpdateExpression="SET " + ", ".join(sets) + remove,
            ConditionExpression="#s = :exp",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ReturnValues="ALL_NEW",
        )
        return _clean(r["Attributes"])

    # -------------------------------------------------------- websockets

    def add_ws(self, cid: str, conn_id: str) -> None:
        self.table.put_item(Item={"PK": f"WS#{cid}", "SK": f"CONN#{conn_id}",
                                  "connection_id": conn_id, "expires_at": now() + 86400})

    def remove_ws(self, cid: str, conn_id: str) -> None:
        self.table.delete_item(Key={"PK": f"WS#{cid}", "SK": f"CONN#{conn_id}"})

    def ws_connections(self, cid: str) -> list[str]:
        r = self.table.query(KeyConditionExpression=Key("PK").eq(f"WS#{cid}"))
        return [i["connection_id"] for i in r["Items"]]

    # -------------------------------------------------------- counts (public board)

    def _bump_counts(self, reported: int = 0, matched: int = 0, reunited: int = 0) -> None:
        if not (reported or matched or reunited):
            return
        self.table.update_item(
            Key={"PK": "COUNTS", "SK": "GLOBAL"},
            UpdateExpression="ADD reported :r, matched :m, reunited :u",
            ExpressionAttributeValues={":r": reported, ":m": matched, ":u": reunited},
        )

    def counts(self) -> dict:
        it = self.table.get_item(Key={"PK": "COUNTS", "SK": "GLOBAL"}).get("Item") or {}
        c = {k: int(it.get(k, 0)) for k in ("reported", "matched", "reunited")}
        c["waiting"] = max(c["reported"] - c["reunited"], 0)
        return c


# ---------------------------------------------------------------- table definition
# Mirrors template.yaml; used by tests (moto) and LocalStack.

TABLE_DEFINITION = {
    "KeySchema": [{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
    "AttributeDefinitions": [
        {"AttributeName": "PK", "AttributeType": "S"},
        {"AttributeName": "SK", "AttributeType": "S"},
        {"AttributeName": "qr_token", "AttributeType": "S"},
        {"AttributeName": "gsi1pk", "AttributeType": "S"},
        {"AttributeName": "gsi1sk", "AttributeType": "S"},
    ],
    "GlobalSecondaryIndexes": [
        {"IndexName": "QrTokenIndex",
         "KeySchema": [{"AttributeName": "qr_token", "KeyType": "HASH"}],
         "Projection": {"ProjectionType": "ALL"}},
        {"IndexName": "StatusIndex",
         "KeySchema": [{"AttributeName": "gsi1pk", "KeyType": "HASH"},
                       {"AttributeName": "gsi1sk", "KeyType": "RANGE"}],
         "Projection": {"ProjectionType": "ALL"}},
    ],
    "BillingMode": "PAY_PER_REQUEST",
}


def create_table(name: str, dynamodb=None):
    ddb = dynamodb or boto3.resource("dynamodb")
    return ddb.create_table(TableName=name, **TABLE_DEFINITION)
