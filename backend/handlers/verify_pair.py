"""Side-by-side verification queue (Cedar-protected).

Routes
  GET  /queue                          this desk's pairs (review / waiting for pickup code) + leads (photos as 2-minute signed URLs)
  POST /pairs/{pair_id}/decision       {"decision": "same" | "not_same"}
  GET  /pairs/{pair_id}/context        ViewClusterContext: the rest of the family, audit-logged
  POST /pairs/{pair_id}/confirm        {"code": "1234"}  desk types the family's pickup code
  POST /pairs/{pair_id}/restart        escalated handover (family late / 3 wrong codes): send a fresh code;
                                       a minor needs two different volunteers
  POST /leads/{lead_id}/ack            clear an Ishaara lead from the queue
"""
from __future__ import annotations

import json
import os

import boto3
from botocore.exceptions import ClientError

from shared import authz, db, handover, http
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)
s3 = boto3.client("s3")
sfn = boto3.client("stepfunctions")

BUCKET = os.environ.get("MEDIA_BUCKET", "")
STATE_MACHINE_ARN = os.environ.get("HANDOVER_STATE_MACHINE_ARN", "")


def _photo_url(cid: str, node: dict) -> str | None:
    key = node.get("photo_key")
    if not key and cid.startswith("FOUND-"):
        key = f"found/FND-{cid[6:]}/photo.jpg"
    if not key:
        return None
    return s3.generate_presigned_url("get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=120)


def _side(cid: str, pid: str) -> dict:
    n = repo.get_node(cid, pid)
    return {"cluster_id": cid, "person_id": pid, "name": n.get("name"), "age": n.get("age"),
            "marks": n.get("marks"), "district": n.get("district") or n.get("district_heard"),
            "photo_url": _photo_url(cid, n)}


def _authorize_pair(vol: http.Volunteer, pair: dict, action: str, what: str) -> None:
    ents = vol.entities() + handover.pair_entities(repo, pair)
    http.require(authz.authorize(vol.principal, action, authz.uid("CandidatePair", pair["pair_id"]), ents), what)


def queue(event: dict):
    vol = http.volunteer(event)
    out = []
    for item in repo.desk_queue(vol.desk_id):
        if item.get("type") == "LEAD":
            out.append({k: item.get(k) for k in ("lead_id", "type", "tower_id", "camp", "cluster_id",
                                                  "person_name", "created_at")})
            continue
        try:
            _authorize_pair(vol, item, "ViewCandidatePair", "view pair")
        except http.HttpError:
            continue
        out.append({"pair_id": item["pair_id"], "type": "PAIR", "status": item["status"],
                    "source": item["source"],
                    "score": item.get("score"), "approvers": len(item.get("approvers", [])),
                    "restart_approvals": len(item.get("restarters", [])),
                    "locked": int(item.get("code_attempts", 0)) >= 3,
                    "missing": _side(item["missing_cluster"], item["missing_node"]),
                    "found": _side(item["found_cluster"], item["found_node"]),
                    "created_at": item["created_at"]})
    return 200, {"desk_id": vol.desk_id, "items": out}


def decision(event: dict):
    vol = http.volunteer(event)
    pair = repo.get_pair(http.path(event, "pair_id"))
    choice = http.body(event).get("decision")
    mc, mp = pair["missing_cluster"], pair["missing_node"]

    if choice == "not_same":
        _authorize_pair(vol, pair, "RejectPair", "reject pair")
        repo.set_pair_status(pair["pair_id"], "pending_review", "rejected", decided_by=vol.id)
        if repo.get_node(mc, mp)["status"] == db.FOUND_UNVERIFIED:
            repo.set_node_status(mc, mp, db.MISSING)
        audit.append(vol.id, "RejectPair", pair["pair_id"])
        return 200, {"status": "rejected"}

    if choice != "same":
        raise ValueError("decision must be same or not_same")
    _authorize_pair(vol, pair, "ApprovePair", "approve (already approved by you, or not your desk)")
    pair = repo.add_approval(pair["pair_id"], vol.id)
    audit.append(vol.id, "ApprovePair", pair["pair_id"], {"approvals": len(pair["approvers"])})

    ents = vol.entities() + handover.pair_entities(repo, pair)
    can_start = authz.authorize(vol.principal, "StartHandover",
                                authz.uid("CandidatePair", pair["pair_id"]), ents)
    if not can_start.allowed:
        return 200, {"status": "pending_review", "approvals": len(pair["approvers"]),
                     "needs": "a second volunteer must also approve (minor or age unknown)"}

    try:
        repo.set_pair_status(pair["pair_id"], "pending_review", "handover_pending")
    except ClientError:
        return 409, {"status": "handover already started by another volunteer"}
    node = repo.get_node(mc, mp)
    if node["status"] in (db.MISSING, db.FOUND_UNVERIFIED, db.SAFE):
        repo.set_node_status(mc, mp, db.HANDOVER_PENDING)
    sfn.start_execution(stateMachineArn=STATE_MACHINE_ARN, name=f"{pair['pair_id']}",
                        input=json.dumps({"pair_id": pair["pair_id"]}))
    audit.append(vol.id, "StartHandover", pair["pair_id"])
    return 200, {"status": "handover_pending", "approvals": len(pair["approvers"])}


def context(event: dict):
    vol = http.volunteer(event)
    pair = repo.get_pair(http.path(event, "pair_id"))
    cid = pair["missing_cluster"]
    ents = vol.entities() + handover.pair_entities(repo, pair)
    d = authz.authorize(vol.principal, "ViewClusterContext", authz.uid("Cluster", cid), ents,
                        context={"active_pair": authz.ref("CandidatePair", pair["pair_id"])})
    http.require(d, "family context without an active pair")
    c = repo.get_cluster(cid)
    audit.append(vol.id, "ViewClusterContext", cid, {"pair": pair["pair_id"]})
    return 200, {"cluster_id": cid, "status": c["status"],
                 "members": [{k: n.get(k) for k in ("person_id", "name", "age", "marks", "status")}
                             for n in c["nodes"]]}


def confirm(event: dict):
    vol = http.volunteer(event)
    pair = repo.get_pair(http.path(event, "pair_id"))
    _authorize_pair(vol, pair, "ConfirmHandover", "confirm handover")
    r = handover.confirm_with_code(repo, pair["pair_id"], str(http.body(event).get("code", "")), vol.id)
    return (200 if r["ok"] else 409), r


def restart(event: dict):
    vol = http.volunteer(event)
    pair = repo.get_pair(http.path(event, "pair_id"))
    _authorize_pair(vol, pair, "ApproveRestart", "restart (not escalated, not your desk, or you already agreed)")
    try:
        pair = repo.add_restart_approval(pair["pair_id"], vol.id)
    except ClientError:
        raise http.HttpError(409, "this handover is not escalated, or you already agreed")
    audit.append(vol.id, "ApproveRestart", pair["pair_id"], {"approvals": len(pair["restarters"])})
    ents = vol.entities() + handover.pair_entities(repo, pair)
    if not authz.authorize(vol.principal, "RestartHandover", authz.uid("CandidatePair", pair["pair_id"]), ents).allowed:
        return 200, {"status": "escalated", "restart_approvals": len(pair["restarters"]),
                     "needs": "a second volunteer must also agree (minor or age unknown)"}
    try:
        pair = repo.restart_pair(pair["pair_id"])
    except ClientError:
        return 409, {"status": "already restarted by another volunteer"}
    sfn.start_execution(stateMachineArn=STATE_MACHINE_ARN, name=f"{pair['pair_id']}-r{pair['restarts']}",
                        input=json.dumps({"pair_id": pair["pair_id"]}))
    audit.append(vol.id, "RestartHandover", pair["pair_id"], {"restart": pair["restarts"]})
    return 200, {"status": "handover_pending", "restarts": pair["restarts"]}


def ack_lead(event: dict):
    """Desk has acted on an Ishaara lead: take it off the queue (kept for audit until TTL)."""
    vol = http.volunteer(event)
    lead_id = http.path(event, "lead_id")
    try:
        repo.table.update_item(Key={"PK": f"LEAD#{lead_id}", "SK": "META"},
                               UpdateExpression="SET acked_by = :v REMOVE gsi1pk, gsi1sk",
                               ConditionExpression="gsi1pk = :q",
                               ExpressionAttributeValues={":v": vol.id, ":q": f"QUEUE#{vol.desk_id}"})
    except ClientError:
        raise http.HttpError(404, "no such lead in your queue")
    audit.append(vol.id, "AckLead", lead_id)
    return 200, {"acked": True}


ROUTES = {
    "GET /queue": queue,
    "POST /leads/{lead_id}/ack": ack_lead,
    "POST /pairs/{pair_id}/decision": decision,
    "GET /pairs/{pair_id}/context": context,
    "POST /pairs/{pair_id}/confirm": confirm,
    "POST /pairs/{pair_id}/restart": restart,
}


@http.api
def _dispatch(event: dict):
    fn = ROUTES.get(event.get("routeKey", ""))
    if not fn:
        raise http.HttpError(404, "no such route")
    return fn(event)


def handler(event, context):
    return _dispatch(event, context)
