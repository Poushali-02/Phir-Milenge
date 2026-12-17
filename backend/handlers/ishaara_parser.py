"""Ishaara tower listener backend.

The field volunteer's phone streams 16 kHz PCM straight to Amazon Transcribe
Streaming (hi-IN / en-IN) with short-lived Identity Pool credentials, and posts
each *final* segment here:

  POST /ishaara/segments {"tower_id": "T4", "text": "...", "ts": 1736840000.5}
  GET  /notices          desk-wide "possible announcement" notices (no names)

Repeat voting (shared/ishaara.py) decides; this handler only stores state and
fans out. Confirmed: a LEAD in the owning desk's queue + the family's status
page buzzes. Weak: a generic notice for desks, nobody's family is alerted.
"""
from __future__ import annotations

import time
import uuid

from boto3.dynamodb.conditions import Key

from shared import db, http, notify
from shared.audit import AuditLog
from shared.ishaara import VoteWindow

repo = db.Repo()
audit = AuditLog(repo.table)


def segment(event: dict):
    vol = http.volunteer(event)
    if vol.role not in ("field", "desk"):
        raise http.HttpError(403, "volunteers only")
    b = http.body(event)
    tower = str(b.get("tower_id", "")).strip()[:20]
    text = str(b.get("text", "")).strip()[:1000]
    if not tower or not text:
        raise ValueError("tower_id and text required")
    ts = float(b.get("ts") or time.time())

    key = {"PK": f"ISHAARA#{tower}", "SK": "WINDOW"}
    item = repo.table.get_item(Key=key).get("Item") or {}
    window = VoteWindow.from_state(item.get("state"))
    decisions = window.add(tower, ts, text, repo.list_missing())
    repo.table.put_item(Item={**key, "state": _ddb_safe(window.to_state()), "expires_at": db.now() + 3600})

    out = []
    for d in decisions:
        if d.kind == "confirmed":
            meta = repo.get_cluster_meta(d.cluster_id) or {}
            node = repo.get_node(d.cluster_id, d.person_id)
            lead_id = f"LEAD-{uuid.uuid4().hex[:8]}"
            repo.table.put_item(Item={
                "PK": f"LEAD#{lead_id}", "SK": "META", "type": "LEAD", "lead_id": lead_id,
                "tower_id": tower, "camp": d.camp, "cluster_id": d.cluster_id, "person_id": d.person_id,
                "person_name": node.get("name"), "created_at": db.now(),
                "gsi1pk": f"QUEUE#{meta.get('desk_id', 'unassigned')}",
                "gsi1sk": f"{db.now():012d}#{lead_id}", "expires_at": db.expiry()})
            notify.family_update(repo, d.cluster_id, d.message, kind="announcement",
                                 extra={"tower_id": tower, "camp": d.camp})
            audit.append(vol.id, "IshaaraConfirmed", d.cluster_id, {"tower": tower, "votes": d.votes})
        else:
            repo.table.put_item(Item={"PK": "NOTICES", "SK": f"{db.now():012d}#{uuid.uuid4().hex[:6]}",
                                      "text": d.message, "tower_id": tower, "camp": d.camp,
                                      "expires_at": db.now() + 3600})
        out.append({"kind": d.kind, "message": d.message})
    return 200, {"decisions": out}


def notices(event: dict):
    http.volunteer(event)
    r = repo.table.query(KeyConditionExpression=Key("PK").eq("NOTICES"), ScanIndexForward=False, Limit=20)
    return 200, {"notices": [{k: i.get(k) for k in ("text", "tower_id", "camp")} for i in r["Items"]]}


def _ddb_safe(v):
    """DynamoDB has no float type: store floats as strings (from_state converts back)."""
    if isinstance(v, dict):
        return {k: _ddb_safe(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_ddb_safe(x) for x in v]
    if isinstance(v, float):
        return str(v)
    return v


ROUTES = {"POST /ishaara/segments": segment, "GET /notices": notices}


@http.api
def _dispatch(event: dict):
    fn = ROUTES.get(event.get("routeKey", ""))
    if not fn:
        raise http.HttpError(404, "no such route")
    return fn(event)


def handler(event, context):
    return _dispatch(event, context)
