"""No-login and privacy endpoints.

  GET  /public/counts            anonymised totals only (zero photos, zero names)
  GET  /public/status/{token}    family status card for the holder of the status link
  GET  /public/exits             exit gates, their status and the gate for each tower (no people)
  GET  /privacy/audit            hash-chain entries + verification + retention settings (desk/admin)
  POST /privacy/deny-test        live Cedar proof: browsing faces / reading another desk -> DENY
"""
from __future__ import annotations

import os

import boto3

from shared import authz, db, exits, http
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)
s3 = boto3.client("s3")
ddb = boto3.client("dynamodb")

BUCKET = os.environ.get("MEDIA_BUCKET", "")
LABELS = {db.SAFE: "With family", db.MISSING: "Searching", db.FOUND_UNVERIFIED: "Possible match — being checked",
          db.HANDOVER_PENDING: "FOUND — go to the desk", db.REUNITED: "Reunited"}


@http.api
def counts(event: dict):
    return 200, {**repo.counts(), "retention_days": db.RETENTION_DAYS}


@http.api
def public_exits(event: dict):
    return 200, exits.Gates(repo).public_view()


@http.api
def status(event: dict):
    cid = repo.cluster_for_status_link(http.path(event, "token"))
    if not cid:
        raise http.HttpError(404, "link expired")
    c = repo.get_cluster(cid)
    # First names only, no ages, marks, photos or places: the link may be shown around.
    return 200, {"cluster_id": cid, "status": c["status"],
                 "members": [{"name": (n.get("name") or "").split(" ")[0], "status": n["status"],
                              "label": LABELS.get(n["status"], n["status"])} for n in c["nodes"]],
                 "expires_at": c["expires_at"]}


@http.api
def audit_view(event: dict):
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "ViewAudit", authz.uid("AuditLog", "main"),
                                 vol.entities() + [authz.singleton("AuditLog", "main")]), "view audit")
    entries = sorted(audit.entries(), key=lambda e: int(e["seq"]))
    report = audit.verify()
    try:
        rules = s3.get_bucket_lifecycle_configuration(Bucket=BUCKET)["Rules"]
        lifecycle = [{"id": r.get("ID"), "days": r.get("Expiration", {}).get("Days"), "status": r["Status"]}
                     for r in rules]
    except Exception:
        lifecycle = "unreadable"
    ttl = ddb.describe_time_to_live(TableName=repo.table.name)["TimeToLiveDescription"]
    return 200, {
        "chain": {"ok": report.ok, "length": report.length, "first_bad_seq": report.first_bad_seq,
                  "reason": report.reason},
        "entries": [{k: e.get(k) for k in ("seq", "ts", "actor", "action", "target", "hash", "prev_hash")}
                    for e in entries[-100:]],
        "s3_lifecycle": lifecycle,
        "dynamodb_ttl": {"status": ttl.get("TimeToLiveStatus"), "attribute": ttl.get("AttributeName")},
    }


@http.api
def deny_test(event: dict):
    vol = http.volunteer(event)
    other = "desk-B" if vol.desk_id != "desk-B" else "desk-A"
    ents = vol.entities() + [authz.cluster("CLUSTER-DENYTEST", other),
                             authz.singleton("FaceCollection", "missing")]
    tests = [
        ("Browse all faces in the missing collection", "BrowseFaces", authz.uid("FaceCollection", "missing")),
        (f"Read a cluster owned by {other}", "ReadCluster", authz.uid("Cluster", "CLUSTER-DENYTEST")),
        ("Open family context with no active pair", "ViewClusterContext", authz.uid("Cluster", "CLUSTER-DENYTEST")),
    ]
    results = []
    for label, action, res in tests:
        d = authz.authorize(vol.principal, action, res, ents)
        results.append({"test": label, "action": action, "decision": "ALLOW" if d.allowed else "DENY",
                        "policy": d.reasons})
    audit.append(vol.id, "CedarDenyTest", vol.desk_id, {"all_denied": not any(r["decision"] == "ALLOW" for r in results)})
    return 200, {"principal": vol.id, "desk": vol.desk_id, "results": results}


@http.api
def control_room_records(event: dict):
    vol = http.volunteer(event)
    http.require(
        authz.authorize(
            vol.principal, "ReadControlRoom", authz.uid("ControlRoom", "main"),
            vol.entities() + [authz.singleton("ControlRoom", "main")],
        ),
        "view control room records",
    )
    audit.append(vol.id, "ReadControlRoom", "main")
    return 200, {"records": repo.control_room_records()}


ROUTES = {"GET /public/counts": counts, "GET /public/status/{token}": status, "GET /public/exits": public_exits,
          "GET /privacy/audit": audit_view, "POST /privacy/deny-test": deny_test,
          "GET /control-room/records": control_room_records}


def handler(event, context):
    fn = ROUTES.get(event.get("routeKey", ""))
    if not fn:
        return http.reply(404, {"error": "no such route"})
    return fn(event, context)
