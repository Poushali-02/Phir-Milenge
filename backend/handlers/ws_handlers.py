"""WebSocket API for the family status page (no login).

$connect     wss://.../prod?token=<status-link-token>  -> subscribe to that family only
$disconnect  clean up
$default     ignored (the page only listens)

Fan-out happens in shared/notify.py (ws_push) from whichever Lambda has news.
"""
from __future__ import annotations

from shared import db

repo = db.Repo()


def handler(event, context):
    rc = event.get("requestContext", {})
    route, conn = rc.get("routeKey"), rc.get("connectionId")

    if route == "$connect":
        token = (event.get("queryStringParameters") or {}).get("token", "")
        cid = repo.cluster_for_status_link(token) if token else None
        if not cid:
            return {"statusCode": 403}
        repo.add_ws(cid, conn)
        repo.table.put_item(Item={"PK": f"CONN#{conn}", "SK": "META", "cluster_id": cid,
                                  "expires_at": db.now() + 86400})
        return {"statusCode": 200}

    if route == "$disconnect":
        it = repo.table.get_item(Key={"PK": f"CONN#{conn}", "SK": "META"}).get("Item")
        if it:
            repo.remove_ws(it["cluster_id"], conn)
            repo.table.delete_item(Key={"PK": f"CONN#{conn}", "SK": "META"})
        return {"statusCode": 200}

    return {"statusCode": 200}
