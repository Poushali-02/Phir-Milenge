"""HTTP API (payload v2) helpers: volunteer identity from Cognito claims, JSON replies."""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

from aws_lambda_powertools import Logger

from . import authz, db

logger = Logger(service="phir-milenge")


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Volunteer:
    id: str
    desk_id: str
    camp_id: str
    role: str

    @property
    def principal(self) -> dict:
        return authz.uid("Volunteer", self.id)

    def entities(self, duty_zone: str | None = None) -> list[dict]:
        return [
            authz.camp(self.camp_id),
            authz.desk(self.desk_id, self.camp_id),
            authz.volunteer(self.id, self.desk_id, self.role, duty_zone),
        ]


def volunteer(event: dict) -> Volunteer:
    """Identity comes only from the JWT the API Gateway authorizer already verified."""
    claims = (event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims")) or {}
    if not claims.get("sub"):
        raise HttpError(401, "sign in required")
    groups = claims.get("cognito:groups", "")
    if isinstance(groups, str):
        groups = groups.strip("[]").replace(",", " ").split()
    role = next((r for r in ("admin", "desk", "field") if r in groups), "none")
    return Volunteer(
        id=claims["sub"],
        desk_id=claims.get("custom:desk_id", "unassigned"),
        camp_id=claims.get("custom:camp_id", "unassigned"),
        role=role,
    )


def body(event: dict) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64
        raw = base64.b64decode(raw).decode()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HttpError(400, "body must be JSON") from e
    if not isinstance(data, dict):
        raise HttpError(400, "body must be a JSON object")
    return data


def path(event: dict, name: str) -> str:
    v = (event.get("pathParameters") or {}).get(name)
    if not v:
        raise HttpError(400, f"missing {name}")
    return v


def _default(o: Any):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, set):
        return sorted(o)
    raise TypeError(type(o))


def reply(status: int, data: Any) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(data, default=_default),
    }


def require(decision: authz.Decision, what: str) -> None:
    if not decision.allowed:
        logger.info("cedar deny", extra={"what": what, "errors": decision.errors})
        raise HttpError(403, f"not allowed: {what}")


def api(fn: Callable[[dict], tuple[int, Any]]) -> Callable[[dict, Any], dict]:
    """Wrap a handler: map errors to status codes, never leak stack traces."""
    def wrapper(event: dict, context: Any) -> dict:
        logger.append_keys(route=event.get("routeKey"),
                           request_id=getattr(context, "aws_request_id", None))
        try:
            status, data = fn(event)
            return reply(status, data)
        except HttpError as e:
            return reply(e.status, {"error": e.message})
        except db.NotFound as e:
            return reply(404, {"error": f"not found: {e}"})
        except db.TransitionError as e:
            return reply(409, {"error": str(e)})
        except ValueError as e:
            return reply(400, {"error": str(e)})
        except Exception:
            logger.exception("unhandled")
            return reply(500, {"error": "internal error"})
    return wrapper
