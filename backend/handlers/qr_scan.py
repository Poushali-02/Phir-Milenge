"""QR fast path: a signed-in volunteer scans an opaque QR-<uuid> band.

POST /qr/scan {"qr_token": "QR-..."}

The band is a deterministic match (no face search), so the family is told at
once. The reunion itself still goes through the desk: a CandidatePair lands in
the scanning desk's queue, and Cedar's approval rules (two people for minors)
apply before any handover starts.
"""
from __future__ import annotations

import re

from shared import authz, db, http, notify
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)

TOKEN = re.compile(r"^QR-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@http.api
def _scan(event: dict):
    vol = http.volunteer(event)
    token = str(http.body(event).get("qr_token", "")).strip()
    http.require(authz.authorize(vol.principal, "ScanQr", authz.uid("QrBand", token or "none"),
                                 vol.entities() + [authz.singleton("QrBand", token or "none")]),
                 "scan bands")
    if not TOKEN.match(token):
        raise http.HttpError(400, "not a Phir Milenge band")
    node = repo.resolve_qr(token)
    if not node:
        audit.append(vol.id, "ScanQrUnknown", token[:12])
        raise http.HttpError(404, "band not registered: use Found Intake instead")

    cid, pid = node["cluster_id"], node["person_id"]
    person = {k: node.get(k) for k in ("name", "age", "marks")}
    if node["status"] in (db.FOUND_UNVERIFIED, db.HANDOVER_PENDING, db.REUNITED):
        return 200, {"already": node["status"], "cluster_id": cid, "person": person}

    repo.set_node_status(cid, pid, db.FOUND_UNVERIFIED, found_at_desk=vol.desk_id, found_by=vol.id)
    pair = repo.create_pair(vol.desk_id, (cid, pid), (cid, pid), "qr_band", 100.0)
    audit.append(vol.id, "ScanQr", f"{cid}/{pid}", {"pair": pair["pair_id"], "desk": vol.desk_id})
    notify.family_update(
        repo, cid,
        f"{node.get('name', 'Your family member')} was found by band at camp {vol.camp_id}. "
        "Stay where you are; you will get a pickup code shortly.",
        kind="found",
    )
    notify.control_room(
        f"FOUND VIA QR ({cid}): {node.get('name', '?')} at {vol.desk_id}\n"
        f"Status: Possible Match (awaiting desk verify) | Field volunteer: {vol.id}"
    )
    return 200, {"cluster_id": cid, "pair_id": pair["pair_id"], "person": person,
                 "next": "Keep the person at the desk. The desk will confirm and start handover."}


def handler(event, context):
    return _scan(event, context)
