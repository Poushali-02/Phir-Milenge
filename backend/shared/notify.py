"""Outbound messages: Telegram Bot API and the family's WebSocket status page.

No SMS, no WhatsApp. Messages carry statuses, camp numbers and pickup codes,
never photos or other families' names.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

import boto3
from aws_lambda_powertools import Logger

from . import db

logger = Logger(service="phir-milenge")


def telegram(method: str, payload: dict) -> dict | None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        logger.warning("TELEGRAM_BOT_TOKEN not set; skipping", extra={"method": method})
        return None
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except Exception:
        logger.exception("telegram call failed", extra={"method": method})
        return None


def send_text(chat_id: str | int, text: str, buttons: list[list[dict]] | None = None) -> None:
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    telegram("sendMessage", payload)


def ws_push(repo: db.Repo, cluster_id: str, message: dict) -> int:
    """Send to every open status page of this family. Returns how many got it."""
    endpoint = os.environ.get("WS_CALLBACK_URL")
    if not endpoint:
        return 0
    api = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)
    sent = 0
    for conn in repo.ws_connections(cluster_id):
        try:
            api.post_to_connection(ConnectionId=conn, Data=json.dumps(message).encode())
            sent += 1
        except api.exceptions.GoneException:
            repo.remove_ws(cluster_id, conn)
        except Exception:
            logger.exception("ws push failed")
    return sent


def family_update(repo: db.Repo, cluster_id: str, text: str, kind: str = "update",
                  extra: dict | None = None) -> None:
    """Buzz the status page and message the anchor contact on Telegram."""
    ws_push(repo, cluster_id, {"type": kind, "text": text, **(extra or {})})
    meta = repo.get_cluster_meta(cluster_id)
    if meta and meta.get("anchor_chat_id"):
        send_text(meta["anchor_chat_id"], text)


def control_room(text: str) -> None:
    """Send a status record update to the Control Room Telegram group if configured."""
    chat = os.environ.get("CONTROL_ROOM_CHAT_ID", "")
    if chat:
        send_text(chat, text)
