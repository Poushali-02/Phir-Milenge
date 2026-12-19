"""Active search API (Cedar-protected) and the search-alert workflow tick.

Routes
  GET  /zones                                  the zone + hotspot layout (data/zones.json)
  GET  /duty                                   where I am checked in
  POST /duty                                   {"location": "T4" | "H-bus" | null}  check in / out
  GET  /search                                 open alerts reaching my zone + hotspot jobs offered to me
  POST /alerts/{alert_id}/join                 "I'm searching" (repeat to keep it alive)
  POST /alerts/{alert_id}/leave                stop searching
  GET  /alerts/{alert_id}/photo                photo as a 2-minute link: only while searching, only if shared
  POST /alerts/{alert_id}/jobs/{hotspot}       {"action": "accept" | "decline" | "checked"}
  POST /alerts/{alert_id}/found                "Found them": details to prefill the found-person form
  GET  /alerts/desk                            this desk's alerts (admin: every desk) with progress
  GET  /coverage                               volunteers on duty per zone and hotspot (desk, admin)
  GET  /map                                    staff map: on-duty counts, zones with open searches, gates
  POST /gates/{gate_id}                        {"status": "open" | "crowded" | "closed", "note"}  control room

Step Functions
  tick_handler({"alert_id": ...}) -> {"done": bool}
"""
from __future__ import annotations

import os

import boto3

from shared import authz, db, exits, http, notify, search
from shared.audit import AuditLog

repo = db.Repo()
audit = AuditLog(repo.table)
svc = search.Search(repo)
s3 = boto3.client("s3")

BUCKET = os.environ.get("MEDIA_BUCKET", "")


def _duty_zone(vol: http.Volunteer) -> str | None:
    d = svc.get_duty(vol.id)
    return d["zone"] if d else None


def _alert_entity(alert: dict) -> dict:
    return authz.search_alert(alert["alert_id"], alert["desk_id"], alert["zones"], svc.is_open(alert),
                              alert.get("photo_shared", False))


def _allowed(vol: http.Volunteer, action: str, alert: dict, zone: str | None,
             context: dict | None = None) -> bool:
    return authz.authorize(vol.principal, action, authz.uid("SearchAlert", alert["alert_id"]),
                           vol.entities(zone) + [_alert_entity(alert)], context).allowed


def _load(alert_id: str) -> dict:
    a = svc.get_alert(alert_id)
    if not a:
        raise db.NotFound(alert_id)
    return a


def _minutes(ts) -> int:
    return max(0, (db.now() - int(ts)) // 60)


# ---------------------------------------------------------------- duty


def zones(event: dict):
    http.volunteer(event)
    lay = search.layout()
    return 200, {"zones": lay["zones"], "hotspots": lay["hotspots"]}


def get_duty(event: dict):
    vol = http.volunteer(event)
    d = svc.get_duty(vol.id)
    return 200, {"duty": svc._duty_view(d) if d else None}


def set_duty(event: dict):
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "CheckIn", authz.uid("DutyRoster", "global"),
                                 vol.entities() + [authz.singleton("DutyRoster")]), "check in")
    loc = http.body(event).get("location") or None
    d = svc.check_in(vol.id, vol.desk_id, vol.role, loc)
    audit.append(vol.id, "CheckIn" if d else "CheckOut", loc or "-")
    return 200, {"duty": d}


# ---------------------------------------------------------------- volunteer view


def _alert_view(vol: http.Volunteer, a: dict) -> dict:
    node = repo.get_node(a["cluster_id"], a["person_id"])
    return {
        "alert_id": a["alert_id"], "description": a["description"], "name": node.get("name"),
        "age": node.get("age"), "marks": node.get("marks"), "district": node.get("district"),
        "last_seen": search.place_name(a.get("zone")), "minutes_ago": _minutes(a.get("last_seen_at") or a["created_at"]),
        "urgent": bool(a.get("urgent")), "level": a["level"], "searching": len(a["searchers"]),
        "me_searching": vol.id in a["searchers"],
        "has_photo": bool(a.get("photo_shared") and node.get("photo_key")),
        "zone": a.get("zone"), "zones": a["zones"],
    }


def my_search(event: dict):
    vol = http.volunteer(event)
    d = svc.get_duty(vol.id)
    if not d:
        return 200, {"duty": None, "alerts": [], "jobs": []}
    zone = d["zone"]
    alerts = [_alert_view(vol, a) for a in svc.alerts_for_zone(zone)
              if _allowed(vol, "ViewSearchAlert", a, zone)]
    jobs = []
    for j in svc.jobs_for(vol.id):
        a = svc.get_alert(j["alert_id"])
        if not a or not _allowed(vol, "ViewSearchAlert", a, zone):
            continue
        left = max(0, search.timings().offer - (db.now() - int(j.get("offered_at", 0))))
        jobs.append({"alert_id": a["alert_id"], "hotspot": j["hotspot"], "place": search.place_name(j["hotspot"]),
                     "status": j["status"], "description": a["description"], "urgent": bool(a.get("urgent")),
                     "seconds_left": left if j["status"] == "offered" else None})
    return 200, {"duty": svc._duty_view(d), "alerts": alerts, "jobs": jobs}


def join(event: dict):
    vol = http.volunteer(event)
    a = _load(http.path(event, "alert_id"))
    if not _allowed(vol, "JoinSearch", a, _duty_zone(vol)):
        raise http.HttpError(403, "not allowed: this alert has not reached your zone, or the person is no longer missing")
    svc.join(a["alert_id"], vol.id)
    audit.append(vol.id, "JoinSearch", a["alert_id"])
    return 200, {"searching": True}


def leave(event: dict):
    vol = http.volunteer(event)
    svc.leave(http.path(event, "alert_id"), vol.id)
    return 200, {"searching": False}


def photo(event: dict):
    vol = http.volunteer(event)
    a = _load(http.path(event, "alert_id"))
    searching = vol.id in a["searchers"]
    if not _allowed(vol, "ViewSearchPhoto", a, _duty_zone(vol), {"searching": searching}):
        raise http.HttpError(403, "not allowed: tap I'm searching first (photo only if the family agreed)")
    node = repo.get_node(a["cluster_id"], a["person_id"])
    if not node.get("photo_key"):
        raise http.HttpError(404, "no photo for this person")
    audit.append(vol.id, "ViewSearchPhoto", a["alert_id"])
    url = s3.generate_presigned_url("get_object", Params={"Bucket": BUCKET, "Key": node["photo_key"]}, ExpiresIn=120)
    return 200, {"photo_url": url}


def respond_job(event: dict):
    vol = http.volunteer(event)
    a = _load(http.path(event, "alert_id"))
    hotspot = http.path(event, "hotspot")
    job = next((j for j in a["jobs"] if j["hotspot"] == hotspot), None)
    if not job:
        raise db.NotFound(f"{a['alert_id']}/{hotspot}")
    ent = authz.search_job(f"{a['alert_id']}#{hotspot}", a["alert_id"], job["status"], job.get("offered_to"))
    http.require(authz.authorize(vol.principal, "RespondSearchJob", authz.uid("SearchJob", ent["uid"]["id"]),
                                 vol.entities(_duty_zone(vol)) + [_alert_entity(a), ent]),
                 "this job is not offered to you, or the person is no longer missing")
    action = str(http.body(event).get("action", ""))
    r = svc.respond_job(a, hotspot, vol.id, action)
    audit.append(vol.id, f"SearchJob:{action}", f"{a['alert_id']}/{hotspot}")
    return 200, r


def found(event: dict):
    vol = http.volunteer(event)
    a = _load(http.path(event, "alert_id"))
    if not _allowed(vol, "ViewSearchAlert", a, _duty_zone(vol)):
        raise http.HttpError(403, "not allowed: alert not in your zone, or the person is no longer missing")
    node = repo.get_node(a["cluster_id"], a["person_id"])
    audit.append(vol.id, "SearchFound", a["alert_id"])
    return 200, {"alert_id": a["alert_id"], "prefill": {
        "name": node.get("name") or "", "age": node.get("age"), "marks": node.get("marks") or "",
        "district": node.get("district") or ""}}


# ---------------------------------------------------------------- desk / control room


def desk_alerts(event: dict):
    vol = http.volunteer(event)
    out = []
    for a in svc.desk_alerts(None if vol.role == "admin" else vol.desk_id):
        if not _allowed(vol, "ViewSearchStatus", a, None):
            continue
        node = repo.get_node(a["cluster_id"], a["person_id"])
        out.append({
            "alert_id": a["alert_id"], "cluster_id": a["cluster_id"], "desk_id": a["desk_id"],
            "description": a["description"], "name": node.get("name"), "person_status": node["status"],
            "urgent": bool(a.get("urgent")), "level": a["level"], "minutes_open": _minutes(a["created_at"]),
            "zones": [search.place_name(z) if z != search.ALL else "All zones" for z in a["zones"]],
            "searching": len(a["searchers"]),
            "jobs": [{"place": search.place_name(j["hotspot"]), "status": j["status"]} for j in a["jobs"]],
        })
    return 200, {"alerts": out}


def coverage(event: dict):
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "ViewCoverage", authz.uid("DutyRoster", "global"),
                                 vol.entities() + [authz.singleton("DutyRoster")]), "view coverage")
    return 200, {"places": svc.coverage()}


def staff_map(event: dict):
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "ViewMap", authz.uid("DutyRoster", "global"),
                                 vol.entities() + [authz.singleton("DutyRoster")]), "view the map")
    searching: dict[str, int] = {}
    for a in svc.desk_alerts(None):          # counts per zone only: no names on the map
        if svc.is_open(a):
            for z in a["zones"]:
                searching[z] = searching.get(z, 0) + 1
    d = svc.get_duty(vol.id)
    gates = exits.Gates(repo)
    return 200, {"places": svc.coverage(), "searching_zones": searching,
                 "gates": gates.statuses(), "checkpoints": gates.checkpoint_statuses(),
                 "my_location": d["location"] if d else None}


def set_gate(event: dict):
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "SetGateStatus", authz.uid("GateBoard", "global"),
                                 vol.entities() + [authz.singleton("GateBoard")]), "change gate status")
    b = http.body(event)
    r = exits.Gates(repo).set(http.path(event, "gate_id"), str(b.get("status", "")), b.get("note", ""), vol.id)
    audit.append(vol.id, "SetGateStatus", r["gate_id"], {"status": r["status"]})
    channel = os.environ.get("GATE_CHANNEL_ID", "")
    r["posted"] = bool(channel and r["changed"])
    if r["posted"]:
        g = exits.Gates(repo)
        notify.send_text(channel, exits.gate_change_text(r["gate_id"], g.flat(), r["note"], g.blocked()))
    return 200, r


def set_checkpoint(event: dict):
    """Control room blocks or reopens a crossing; routes go round it. Same Cedar right as gates."""
    vol = http.volunteer(event)
    http.require(authz.authorize(vol.principal, "SetGateStatus", authz.uid("GateBoard", "global"),
                                 vol.entities() + [authz.singleton("GateBoard")]), "change checkpoint status")
    b = http.body(event)
    g = exits.Gates(repo)
    r = g.set_checkpoint(http.path(event, "checkpoint_id"), str(b.get("status", "")), b.get("note", ""), vol.id)
    audit.append(vol.id, "SetCheckpointStatus", r["checkpoint_id"], {"status": r["status"]})
    channel = os.environ.get("GATE_CHANNEL_ID", "")
    r["posted"] = bool(channel and r["changed"])
    if r["posted"]:
        notify.send_text(channel, exits.checkpoint_change_text(r["checkpoint_id"], g.flat(), g.blocked(), r["note"]))
    return 200, r


ROUTES = {
    "GET /zones": zones,
    "GET /duty": get_duty,
    "POST /duty": set_duty,
    "GET /search": my_search,
    "POST /alerts/{alert_id}/join": join,
    "POST /alerts/{alert_id}/leave": leave,
    "GET /alerts/{alert_id}/photo": photo,
    "POST /alerts/{alert_id}/jobs/{hotspot}": respond_job,
    "POST /alerts/{alert_id}/found": found,
    "GET /alerts/desk": desk_alerts,
    "GET /coverage": coverage,
    "GET /map": staff_map,
    "POST /checkpoints/{checkpoint_id}": set_checkpoint,
    "POST /gates/{gate_id}": set_gate,
}


@http.api
def _dispatch(event: dict):
    fn = ROUTES.get(event.get("routeKey", ""))
    if not fn:
        raise http.HttpError(404, "no such route")
    return fn(event)


def handler(event, context):
    return _dispatch(event, context)


def tick_handler(event, context):
    """Step Functions: one tick of one alert. Never raises for a missing alert."""
    return svc.tick(event["alert_id"])
