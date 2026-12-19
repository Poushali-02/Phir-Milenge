"""Cedar evaluator. Every protected handler builds entities and calls `authorize`.

Deterministic code + Cedar decide; nothing here asks a model anything.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import cedarpy

_HERE = Path(__file__).resolve().parent


def _policy_dir() -> Path:
    """Lambda bundles a copy in backend/policies (scripts/sync_policies.py);
    locally the canonical files live in <repo>/policies."""
    env = os.environ.get("CEDAR_POLICY_DIR")
    candidates = [Path(env)] if env else []
    candidates += [_HERE.parent / "policies", _HERE.parent.parent / "policies"]
    for c in candidates:
        if (c / "rules.cedar").exists():
            return c
    raise FileNotFoundError("Cedar policies not found; run scripts/sync_policies.py")


@lru_cache(maxsize=1)
def _load() -> tuple[cedarpy.PolicySet, cedarpy.Schema, str, str]:
    d = _policy_dir()
    rules = (d / "rules.cedar").read_text(encoding="utf-8")
    schema = (d / "schema.cedarschema").read_text(encoding="utf-8")
    return cedarpy.PolicySet.from_str(rules), cedarpy.Schema.from_str(schema), rules, schema


def ref(etype: str, eid: str) -> dict:
    return {"__entity": {"type": etype, "id": eid}}


def uid(etype: str, eid: str) -> dict:
    return {"type": etype, "id": eid}


# ---------------------------------------------------------------- entity builders
# Handlers load items from DynamoDB and turn them into Cedar entities with these.


def camp(camp_id: str) -> dict:
    return {"uid": uid("Camp", camp_id), "attrs": {}, "parents": []}


def desk(desk_id: str, camp_id: str) -> dict:
    return {"uid": uid("Desk", desk_id), "attrs": {"camp": ref("Camp", camp_id)}, "parents": []}


def volunteer(vol_id: str, desk_id: str, role: str, duty_zone: str | None = None) -> dict:
    attrs: dict[str, Any] = {"desk": ref("Desk", desk_id), "role": role}
    if duty_zone:
        attrs["duty_zone"] = duty_zone
    return {"uid": uid("Volunteer", vol_id), "attrs": attrs, "parents": [uid("Desk", desk_id)]}


def cluster(cluster_id: str, desk_id: str) -> dict:
    return {"uid": uid("Cluster", cluster_id), "attrs": {"desk": ref("Desk", desk_id)}, "parents": []}


def node(person_id: str, cluster_id: str, age: int | None, consent_recorded: bool) -> dict:
    # Unknown age -> 0 -> treated as a minor (fail closed).
    return {
        "uid": uid("Node", person_id),
        "attrs": {"age": int(age) if age is not None else 0, "consent_recorded": bool(consent_recorded)},
        "parents": [uid("Cluster", cluster_id)],
    }


def candidate_pair(
    pair_id: str,
    desk_id: str,
    missing_node_id: str,
    found_node_id: str,
    status: str,
    approvers: list[str] | None = None,
    restarters: list[str] | None = None,
) -> dict:
    attrs: dict[str, Any] = {
        "desk": ref("Desk", desk_id),
        "missing_node": ref("Node", missing_node_id),
        "found_node": ref("Node", found_node_id),
        "status": status,
    }
    approvers = approvers or []
    if len(approvers) >= 1:
        attrs["first_approver"] = ref("Volunteer", approvers[0])
    if len(approvers) >= 2:
        attrs["second_approver"] = ref("Volunteer", approvers[1])
    restarters = restarters or []
    if len(restarters) >= 1:
        attrs["first_restarter"] = ref("Volunteer", restarters[0])
    if len(restarters) >= 2:
        attrs["second_restarter"] = ref("Volunteer", restarters[1])
    return {"uid": uid("CandidatePair", pair_id), "attrs": attrs, "parents": []}


def search_alert(alert_id: str, desk_id: str, zones: list[str], open_: bool, photo_shared: bool) -> dict:
    return {"uid": uid("SearchAlert", alert_id),
            "attrs": {"desk": ref("Desk", desk_id), "zones": list(zones), "open": bool(open_),
                      "photo_shared": bool(photo_shared)},
            "parents": []}


def search_job(job_id: str, alert_id: str, status: str, offered_to: str | None) -> dict:
    attrs: dict[str, Any] = {"alert": ref("SearchAlert", alert_id), "status": status}
    if offered_to:
        attrs["offered_to"] = ref("Volunteer", offered_to)
    return {"uid": uid("SearchJob", job_id), "attrs": attrs, "parents": []}


def singleton(etype: str, eid: str = "global") -> dict:
    return {"uid": uid(etype, eid), "attrs": {}, "parents": []}


# ---------------------------------------------------------------- decision


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reasons: list[str]
    errors: list[str]


def authorize(
    principal: dict,
    action: str,
    resource: dict,
    entities: list[dict],
    context: dict | None = None,
) -> Decision:
    policies, schema, _, _ = _load()
    request = {
        "principal": principal,
        "action": uid("Action", action),
        "resource": resource,
        "context": context or {},
    }
    result = cedarpy.is_authorized(request, policies, entities, schema=schema)
    diag = result.diagnostics
    return Decision(
        allowed=result.allowed,
        reasons=list(getattr(diag, "reasons", []) or []),
        errors=[str(e) for e in (getattr(diag, "errors", []) or [])],
    )


def validate() -> cedarpy.ValidationResult:
    _, _, rules, schema = _load()
    return cedarpy.validate_policies(rules, schema)
