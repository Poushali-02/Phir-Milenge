"""Append-only, hash-chained audit log (consent, approvals, context views, handovers).

Each entry stores sha256(prev_hash + canonical_json(body)). Changing, removing or
reordering any entry breaks every hash after it, which verify_chain() reports.
Writes use a conditional put on the sequence number, so two writers cannot fork
the chain. Entries carry ids and actions only: never photos, names or phone numbers.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

GENESIS = "0" * 64


def _plain(v):
    """Make detail values hash the same before and after a DynamoDB round trip:
    Decimal -> int, float -> str (DynamoDB rejects floats), nested dicts/lists walked."""
    from decimal import Decimal
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else str(v)
    if isinstance(v, float):
        return str(v)
    return v


def canonical(body: dict) -> str:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def entry_hash(prev_hash: str, body: dict) -> str:
    return hashlib.sha256((prev_hash + canonical(body)).encode("utf-8")).hexdigest()


def build_entry(seq: int, prev_hash: str, actor: str, action: str, target: str,
                detail: dict | None = None, ts: int | None = None) -> dict:
    body = {"seq": seq, "ts": ts or int(time.time()), "actor": actor,
            "action": action, "target": target, "detail": _plain(detail or {})}
    return {**body, "prev_hash": prev_hash, "hash": entry_hash(prev_hash, body)}


@dataclass
class ChainReport:
    ok: bool
    length: int
    first_bad_seq: int | None = None
    reason: str = ""


def verify_chain(entries: list[dict]) -> ChainReport:
    prev = GENESIS
    for i, e in enumerate(sorted(entries, key=lambda x: int(x["seq"]))):
        if int(e["seq"]) != i:
            return ChainReport(False, len(entries), i, "gap or reorder in sequence")
        if e["prev_hash"] != prev:
            return ChainReport(False, len(entries), i, "prev_hash does not link")
        body = {k: e[k] for k in ("seq", "ts", "actor", "action", "target", "detail")}
        body["seq"], body["ts"] = int(body["seq"]), int(body["ts"])
        body["detail"] = _plain(body["detail"])
        if entry_hash(prev, body) != e["hash"]:
            return ChainReport(False, len(entries), i, "entry content changed")
        prev = e["hash"]
    return ChainReport(True, len(entries))


class AuditLog:
    """DynamoDB-backed chain: PK=AUDIT#<chain>, SK=SEQ#<000000n>. Audit rows have no TTL
    beyond the 7-day window for personal data because they hold no personal data."""

    def __init__(self, table, chain: str = "main"):
        self.table = table
        self.pk = f"AUDIT#{chain}"

    def _head(self) -> tuple[int, str]:
        r = self.table.query(KeyConditionExpression=Key("PK").eq(self.pk),
                             ScanIndexForward=False, Limit=1)
        if not r["Items"]:
            return -1, GENESIS
        last = r["Items"][0]
        return int(last["seq"]), last["hash"]

    def append(self, actor: str, action: str, target: str, detail: dict | None = None,
               retries: int = 5) -> dict:
        for _ in range(retries):
            seq, prev = self._head()
            e = build_entry(seq + 1, prev, actor, action, target, detail)
            try:
                self.table.put_item(
                    Item={"PK": self.pk, "SK": f"SEQ#{e['seq']:09d}", **e},
                    ConditionExpression="attribute_not_exists(SK)",
                )
                return e
            except ClientError as err:
                if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        raise RuntimeError("audit chain busy; retry")

    def entries(self) -> list[dict]:
        out, kw = [], {"KeyConditionExpression": Key("PK").eq(self.pk)}
        while True:
            r = self.table.query(**kw)
            out += r["Items"]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def verify(self) -> ChainReport:
        return verify_chain(self.entries())
