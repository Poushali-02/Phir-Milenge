"""Step Functions handover steps (see statemachines/handover.asl.json).

  notify    (.waitForTaskToken) new pickup code -> family (Telegram + status page), desk button
  remind    (.waitForTaskToken) same, marked as a reminder, fresh code
  escalate  tell the control room / radio club chat; pair marked escalated
  reunite   desk confirmed the code: pair + person -> reunited
"""
from __future__ import annotations

import json
import os

from shared import db, notify, pickup
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)

CONTROL_ROOM_CHAT = os.environ.get("CONTROL_ROOM_CHAT_ID", "")


def _desk_chats() -> dict[str, str]:
    """DESK_CHAT_IDS = {"desk-A": "-100123..."}: the desk's Telegram group."""
    try:
        return json.loads(os.environ.get("DESK_CHAT_IDS", "{}"))
    except json.JSONDecodeError:
        return {}


def _send_code(pair_id: str, token: str, reminder: bool) -> None:
    pair = repo.get_pair(pair_id)
    code = pickup.new_code()
    repo.table.update_item(
        Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
        UpdateExpression="SET task_token = :t, pickup_hash = :h, code_attempts = :z",
        ExpressionAttributeValues={":t": token, ":h": pickup.hash_code(pair_id, code), ":z": 0},
    )
    node = repo.get_node(pair["missing_cluster"], pair["missing_node"])
    who = node.get("name") or "Your family member"
    prefix = "Reminder: " if reminder else ""
    notify.family_update(
        repo, pair["missing_cluster"],
        f"{prefix}{who} is waiting at desk {pair['desk_id']}. "
        f"Go there and say this pickup code to the volunteer: {code}",
        kind="handover", extra={"desk_id": pair["desk_id"]},
    )
    chat = _desk_chats().get(pair["desk_id"])
    if chat:
        notify.send_text(chat, f"{prefix}Handover {pair_id}: family is on the way. "
                               "When they arrive, tap below and type their code.",
                         buttons=[[{"text": "Confirm handover", "callback_data": f"confirm:{pair_id}"}]])
    audit.append("system", "SendPickupCode", pair_id, {"reminder": reminder})


def handler(event, context):
    action = event["action"]
    pair_id = event["pair_id"]
    if action in ("notify", "remind"):
        _send_code(pair_id, event["task_token"], reminder=(action == "remind"))
        return {"sent": True}

    if action == "escalate":
        pair = repo.get_pair(pair_id)
        repo.set_pair_status(pair_id, "handover_pending", "escalated")
        msg = (f"ESCALATION: handover {pair_id} at desk {pair['desk_id']} not confirmed in time "
               f"(family {pair['missing_cluster']}). Please send a volunteer / radio the desk.")
        if CONTROL_ROOM_CHAT:
            notify.send_text(CONTROL_ROOM_CHAT, msg)
        notify.family_update(repo, pair["missing_cluster"],
                             f"Please go to desk {pair['desk_id']} or the nearest help desk.", kind="escalated")
        audit.append("system", "Escalate", pair_id)
        return {"escalated": True}

    if action == "reunite":
        pair = repo.set_pair_status(pair_id, "handover_pending", "reunited")
        repo.table.update_item(Key={"PK": f"PAIR#{pair_id}", "SK": "META"},
                               UpdateExpression="REMOVE task_token, pickup_hash")
        repo.set_node_status(pair["missing_cluster"], pair["missing_node"], db.REUNITED)
        status = repo.get_cluster_meta(pair["missing_cluster"])["status"]
        notify.family_update(repo, pair["missing_cluster"],
                             "Reunited. Phir milenge!" + ("" if status == db.CLUSTER_RESOLVED else
                             " We are still looking for the others in your family."),
                             kind="reunited", extra={"cluster_status": status})
        notify.control_room(
            f"REUNITED ({pair['missing_cluster']}): handover {pair_id} confirmed at {pair['desk_id']}."
        )
        audit.append("system", "Reunited", pair_id, {"cluster_status": status})
        return {"reunited": True, "cluster_status": status}

    raise ValueError(f"unknown action {action}")
