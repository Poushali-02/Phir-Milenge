"""Telegram bot webhook: POST /telegram/webhook (no JWT; Telegram's secret header instead).

Anyone (pilgrims, families, volunteers):
  /map or /exit         which exit gate to use: tower buttons, a link to the public exit map,
                        or send a location (used once to pick the nearest tower, never stored)
Family (anchor contact):
  /start <bind-token>   from the one-time QR deep link: binds this chat to the cluster
  /status               current status of each member (no photos, no other families)
Desk group chat (listed in DESK_CHAT_IDS):
  "Confirm handover" button -> bot asks for the code -> desk types the 4 digits
"""
from __future__ import annotations

import hmac
import json
import os
import re

from shared import db, exits, handover, http, notify
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)

SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
CONTROL_ROOM_CHAT = os.environ.get("CONTROL_ROOM_CHAT_ID", "")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")
FAR_M = 2500
LABELS = {db.SAFE: "with family", db.MISSING: "searching", db.FOUND_UNVERIFIED: "possible match, checking",
          db.HANDOVER_PENDING: "found, go to desk", db.REUNITED: "reunited"}
CR_STATUS = {db.MISSING: "Not Found", db.FOUND_UNVERIFIED: "Possible Match",
             db.HANDOVER_PENDING: "Found (Handover)", db.REUNITED: "Reunited"}


def _desk_for_chat(chat_id: int | str) -> str | None:
    try:
        chats = json.loads(os.environ.get("DESK_CHAT_IDS", "{}"))
    except json.JSONDecodeError:
        return None
    return next((desk for desk, c in chats.items() if str(c) == str(chat_id)), None)


def _status_text(cid: str) -> str:
    c = repo.get_cluster(cid)
    lines = [f"Family ticket {cid}: {c['status'].replace('_', ' ').lower()}"]
    lines += [f"- {n.get('name', '?')}: {LABELS.get(n['status'], n['status'])}" for n in c["nodes"]]
    return "\n".join(lines)


def _send_exit(chat_id: int | str, zone: str) -> None:
    """The gate answer as text, then the gate as a map pin (opens the phone's maps app)."""
    g = exits.Gates(repo)
    flat, blocked = g.flat(), g.blocked()
    notify.send_text(chat_id, exits.exit_text(zone, flat, blocked))
    r = exits.recommend(zone, flat, blocked)
    if r and r.get("gate"):
        gate = exits.layout()["gates"][r["gate"]]
        notify.telegram("sendVenue", {
            "chat_id": chat_id, "latitude": gate["lat"], "longitude": gate["lng"], "title": gate["name"],
            "address": f"{r['walk_min']} min walk. The maps app doesn't know mela barricades: follow the route above."})


def _exit_menu(chat_id: int | str) -> None:
    zones = list(exits.layout()["zones"].items())
    rows = [[{"text": z["name"], "callback_data": f"exit:{zid}"} for zid, z in zones[i:i + 3]] for i in range(0, len(zones), 3)]
    if FRONTEND_URL.startswith("https://"):
        rows.insert(0, [{"text": "🗺 Open the exit map", "url": f"{FRONTEND_URL}/exit"}])
    if exits.updates_channel():
        rows.append([{"text": "🔔 Live gate updates", "url": f"https://t.me/{exits.updates_channel()[1:]}"}])
    notify.send_text(chat_id, "Which tower are you near? (The number is painted on the loudspeaker pole.)\n"
                              "Or send your location (📎 → Location): it is used once to find the nearest tower "
                              "and is not saved.", rows)


def _on_message(msg: dict) -> None:
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    if msg.get("location") and msg["chat"].get("type") == "private":
        # Used for this one answer only: not stored, not logged.
        zone, metres = exits.nearest_zone(msg["location"]["latitude"], msg["location"]["longitude"])
        if metres > FAR_M:
            notify.send_text(chat_id, "You seem to be outside the mela area. Send /map and pick your tower.")
        else:
            _send_exit(chat_id, zone)
        return
    if re.match(r"^/(map|exit)(@\w+)?$", text):
        _exit_menu(chat_id)
        return
    if re.match(r"^/(start|help)(@\w+)?$", text) and msg["chat"].get("type") == "private":
        notify.send_text(chat_id, "Phir Milenge, Gangasagar Mela.\n/map: which exit gate to use\n"
                                  "Lost someone? Go to the nearest help desk or tell any volunteer.")
        _exit_menu(chat_id)
        return

    m = re.match(r"^/start\s+([0-9a-f]{24})$", text)
    if m:
        bind = repo.table.get_item(Key={"PK": f"BIND#{m.group(1)}", "SK": "META"}).get("Item")
        if not bind:
            notify.send_text(chat_id, "This link has expired. Ask the desk for a new one.")
            return
        repo.bind_anchor_chat(bind["cluster_id"], str(chat_id))
        repo.table.put_item(Item={"PK": f"ANCHORCHAT#{chat_id}", "SK": "META",
                                  "cluster_id": bind["cluster_id"], "expires_at": db.expiry()})
        repo.table.delete_item(Key={"PK": f"BIND#{m.group(1)}", "SK": "META"})  # one-time
        audit.append(f"tg:{chat_id}", "BindAnchor", bind["cluster_id"])
        notify.send_text(chat_id, "You will get updates here.\n\n" + _status_text(bind["cluster_id"]))
        return

    if text == "/status":
        link = repo.table.get_item(Key={"PK": f"ANCHORCHAT#{chat_id}", "SK": "META"}).get("Item")
        notify.send_text(chat_id, _status_text(link["cluster_id"]) if link else
                         "This chat is not linked to a family. Scan the QR from the desk.")
        return

    if CONTROL_ROOM_CHAT and str(chat_id) == str(CONTROL_ROOM_CHAT) and text.split("@")[0] in ("/records", "/missing"):
        recs = repo.control_room_records()[:20]
        if not recs:
            notify.send_text(chat_id, "No missing-person records yet.")
            return
        lines = ["Control Room Records (latest 20):"]
        for r in recs:
            st = CR_STATUS.get(r["status"], r["status"])
            who = r.get("found_by") or r.get("created_by") or "-"
            lines.append(
                f"• {r['name']} ({r['cluster_id']}, {r['desk_id']}): {st} | "
                f"Contact: {r.get('anchor_contact') or '-'} | Vol: {who}"
            )
        notify.send_text(chat_id, "\n".join(lines)[:4000])
        return

    desk = _desk_for_chat(chat_id)
    if desk and re.fullmatch(r"\d{4}", text):
        wait = repo.table.get_item(Key={"PK": f"AWAITCODE#{chat_id}", "SK": "META"}).get("Item")
        if not wait:
            notify.send_text(chat_id, "Tap 'Confirm handover' on the right pair first.")
            return
        pair = repo.get_pair(wait["pair_id"])
        if pair["desk_id"] != desk:
            notify.send_text(chat_id, "That handover belongs to another desk.")
            return
        r = handover.confirm_with_code(repo, pair["pair_id"], text, f"tg-desk:{desk}")
        if r["ok"]:
            repo.table.delete_item(Key={"PK": f"AWAITCODE#{chat_id}", "SK": "META"})
        notify.send_text(chat_id, "Handover confirmed." if r["ok"] else r["reason"])


def _on_callback(cb: dict) -> None:
    chat_id = cb["message"]["chat"]["id"]
    data = cb.get("data", "")
    notify.telegram("answerCallbackQuery", {"callback_query_id": cb["id"]})
    if data.startswith("exit:"):
        zone = data.split(":", 1)[1]
        if zone in exits.layout()["zones"]:
            _send_exit(chat_id, zone)
        return
    desk = _desk_for_chat(chat_id)
    if not desk or not data.startswith("confirm:"):
        return
    pair_id = data.split(":", 1)[1]
    repo.table.put_item(Item={"PK": f"AWAITCODE#{chat_id}", "SK": "META", "pair_id": pair_id,
                              "expires_at": db.now() + 3600})
    notify.send_text(chat_id, f"Type the 4-digit code the family says for {pair_id}.")


def handler(event, context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if not SECRET or not hmac.compare_digest(headers.get("x-telegram-bot-api-secret-token", ""), SECRET):
        return http.reply(401, {"error": "bad secret"})
    try:
        update = http.body(event)
        if "callback_query" in update:
            _on_callback(update["callback_query"])
        elif "message" in update:
            _on_message(update["message"])
    except Exception:
        http.logger.exception("telegram update failed")
    return http.reply(200, {"ok": True})  # always 200 so Telegram does not retry forever
