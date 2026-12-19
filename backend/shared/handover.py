"""Pickup-code confirmation, shared by the desk PWA and the Telegram desk button."""
from __future__ import annotations

import json

import boto3

from . import db, pickup
from .audit import AuditLog

sfn = boto3.client("stepfunctions")


def pair_entities(repo: db.Repo, pair: dict) -> list[dict]:
    """Cedar entities for a pair: its two nodes, their clusters, and the pair itself."""
    from . import authz
    ents = []
    for side in ("missing", "found"):
        cid, pid = pair[f"{side}_cluster"], pair[f"{side}_node"]
        node = repo.get_node(cid, pid)
        meta = repo.get_cluster_meta(cid) or {"desk_id": "unknown"}
        ents.append(authz.cluster(cid, meta["desk_id"]))
        ents.append(authz.node(pid, cid, node.get("age"), node.get("consent_recorded", False)))
    ents.append(authz.candidate_pair(pair["pair_id"], pair["desk_id"], pair["missing_node"],
                                     pair["found_node"], pair["status"], pair.get("approvers", []),
                                     pair.get("restarters", [])))
    # same node on both sides (QR band) would duplicate entities
    seen, out = set(), []
    for e in ents:
        k = (e["uid"]["type"], e["uid"]["id"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def confirm_with_code(repo: db.Repo, pair_id: str, code: str, actor: str) -> dict:
    """Check the family's code; on success release the Step Functions task token.

    Returns {"ok": bool, "reason": str}. After MAX_ATTEMPTS wrong codes the pair
    locks and the state machine is told to escalate.
    """
    audit = AuditLog(repo.table)
    pair = repo.get_pair(pair_id)
    if pair["status"] != "handover_pending" or not pair.get("task_token"):
        return {"ok": False, "reason": "no handover waiting for this pair"}
    if int(pair.get("code_attempts", 0)) >= pickup.MAX_ATTEMPTS:
        return {"ok": False, "reason": "locked after wrong codes; control room informed"}

    if not pickup.check_code(pair_id, code, pair.get("pickup_hash", "")):
        r = repo.table.update_item(Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
                                   UpdateExpression="ADD code_attempts :one",
                                   ExpressionAttributeValues={":one": 1}, ReturnValues="UPDATED_NEW")
        n = int(r["Attributes"]["code_attempts"])
        audit.append(actor, "PickupCodeWrong", pair_id, {"attempt": n})
        if n >= pickup.MAX_ATTEMPTS:
            sfn.send_task_failure(taskToken=pair["task_token"], error="CodeLocked",
                                  cause="too many wrong pickup codes")
            return {"ok": False, "reason": "wrong code; locked and escalated"}
        return {"ok": False, "reason": f"wrong code ({pickup.MAX_ATTEMPTS - n} tries left)"}

    sfn.send_task_success(taskToken=pair["task_token"],
                          output=json.dumps({"pair_id": pair_id, "confirmed_by": actor}))
    audit.append(actor, "ConfirmHandover", pair_id)
    return {"ok": True, "reason": "confirmed"}
