"""Active search: who is on duty where, search alerts that widen, and hotspot jobs.

A missing report starts a search alert. Volunteers on duty in the zone where the
person was last seen get the description; the alert widens to neighbouring zones,
then to every zone and the control room. Every hotspot in the alerted zones (ghat,
bus stand, a big shop) becomes a job offered to one volunteer at a time, nearest
first, until someone accepts it. Volunteers only search: matching, verification
and handover stay exactly as before.

Items (same table as everything else)
  DUTY#<vol>        META            location (zone or hotspot), zone, until
                                    gsi1pk DUTYZONE#<zone>      gsi1sk <location>#<vol>
  ALERT#<alert_id>  META            person, description, level, desk; while open:
                                    gsi1pk ALERTS#open          gsi1sk <desk>#<created>
  ALERT#<alert_id>  ZONE#<zone>     one per zone reached ("ALL" = every zone); while open:
                                    gsi1pk ALERTZONE#<zone>     gsi1sk <0 urgent|1>#<created>
  ALERT#<alert_id>  SEARCHER#<vol>  "I'm searching", until
  ALERT#<alert_id>  JOB#<hotspot>   open | offered | accepted | checked | found | uncovered
                                    while offered/accepted: gsi1pk JOBFOR#<vol>

Whether an alert is open is always re-read from the person's live status, so a
found person's photo stops being visible at once, not at the next tick.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from . import db

DUTY_HOURS = 12
ALL = "ALL"
JOB_LIVE = {"open", "offered", "uncovered"}          # still needs someone
JOB_HELD = {"offered", "accepted"}                    # shows on one volunteer's phone


# ---------------------------------------------------------------- layout


@lru_cache(maxsize=1)
def layout() -> dict:
    p = Path(os.environ.get("ZONES_FILE") or Path(__file__).resolve().parent.parent / "data" / "zones.json")
    data = json.loads(p.read_text(encoding="utf-8"))
    for zid, z in data["zones"].items():
        for n in z.get("neighbours", []):
            if n not in data["zones"]:
                raise ValueError(f"zone {zid}: unknown neighbour {n}")
    for hid, h in data["hotspots"].items():
        if h["zone"] not in data["zones"]:
            raise ValueError(f"hotspot {hid}: unknown zone {h['zone']}")
    for zid, z in data["zones"].items():
        if z.get("exit") and z["exit"] not in data.get("gates", {}):
            raise ValueError(f"zone {zid}: unknown exit gate {z['exit']}")
    for did, d in data.get("desks", {}).items():
        if d.get("zone") and d["zone"] not in data["zones"]:
            raise ValueError(f"desk {did}: unknown zone {d['zone']}")
    return data


def zone_of(location: str) -> str | None:
    """A check-in location is a zone id or a hotspot id; returns its zone."""
    lay = layout()
    if location in lay["zones"]:
        return location
    h = lay["hotspots"].get(location)
    return h["zone"] if h else None


def neighbours(zone: str) -> list[str]:
    return list(layout()["zones"].get(zone, {}).get("neighbours", []))


def hotspots_in(zones: list[str]) -> list[str]:
    return [hid for hid, h in layout()["hotspots"].items() if h["zone"] in zones]


def place_name(location: str | None) -> str:
    if not location:
        return "unknown place"
    lay = layout()
    if location in lay["zones"]:
        return lay["zones"][location]["name"]
    if location in lay["hotspots"]:
        return lay["hotspots"][location]["name"]
    return location


# ---------------------------------------------------------------- timings


@dataclass(frozen=True)
class Timings:
    tick: int               # seconds between workflow ticks (also in the state machine)
    widen_neighbours: int   # level 1 -> 2 after this long
    widen_all: int          # level 2 -> 3 after this long
    no_searcher: int        # nobody tapped "I'm searching" this long after a level started -> widen now
    offer: int              # a hotspot job offer expires after this long
    searcher_ttl: int       # "I'm searching" lasts this long unless tapped again
    max_age: int            # stop the alert workflow; control room follows up


PROD = Timings(tick=60, widen_neighbours=600, widen_all=1800, no_searcher=300, offer=120,
               searcher_ttl=1800, max_age=6 * 3600)
DEMO = Timings(tick=15, widen_neighbours=120, widen_all=300, no_searcher=60, offer=45,
               searcher_ttl=900, max_age=1800)


def timings() -> Timings:
    return DEMO if os.environ.get("DEMO_MODE", "false").lower() == "true" else PROD


def is_urgent(age: Any) -> bool:
    """Children, elderly people and unknown ages get the shorter timers."""
    if age in (None, ""):
        return True
    a = int(age)
    return a < 14 or a >= 60


def describe(node: dict) -> str:
    """Words volunteers can search with. No name: Telegram groups get this text."""
    age = node.get("age")
    young = age is not None and int(age) < 18
    who = {"m": "Boy" if young else "Man", "f": "Girl" if young else "Woman"}.get(
        node.get("gender") or "", "Child" if young else "Person")
    parts = [f"{who}, {age}" if age is not None else f"{who}, age unknown"]
    if node.get("marks"):
        parts.append(str(node["marks"]))
    if node.get("district"):
        parts.append(f"from {node['district']}")
    return ", ".join(parts)


# ---------------------------------------------------------------- pure decisions (unit-tested)


def zones_for_level(zone: str | None, level: int) -> list[str]:
    if not zone or level >= 3:
        return [ALL]
    if level == 2:
        return [zone] + neighbours(zone)
    return [zone]


def next_level(alert: dict, now: int, active_searchers: int, t: Timings) -> int:
    """One step at a time: by elapsed time, or early when nobody is searching."""
    level = int(alert["level"])
    if level >= 3:
        return 3
    f = 0.5 if alert.get("urgent") else 1.0
    age = now - int(alert["created_at"])
    idle = now - int(alert["level_since"])
    nobody = active_searchers == 0 and idle >= t.no_searcher * f
    if level == 1 and (age >= t.widen_neighbours * f or nobody):
        return 2
    if level == 2 and (age >= t.widen_all * f or nobody):
        return 3
    return level


def pick_volunteer(hotspot: str, duties: list[dict], tried: set[str], busy: set[str]) -> dict | None:
    """Nearest free volunteer: at the hotspot, then in its zone, then a neighbouring zone."""
    hz = layout()["hotspots"][hotspot]["zone"]
    near = set(neighbours(hz))

    def rank(d: dict) -> int | None:
        if d["location"] == hotspot:
            return 0
        if d["zone"] == hz:
            return 1
        if d["zone"] in near:
            return 2
        return None

    ranked = [(r, d["volunteer_id"], d) for d in duties
              if d["volunteer_id"] not in tried and d["volunteer_id"] not in busy
              and (r := rank(d)) is not None]
    return min(ranked)[2] if ranked else None


# ---------------------------------------------------------------- repository side


class Search:
    def __init__(self, repo: db.Repo, notify_mod=None, now: Callable[[], int] | None = None):
        self.repo = repo
        self.t = repo.table
        self.now = now or (lambda: db.now())
        if notify_mod is None:
            from . import notify as notify_mod  # noqa: PLC0415
        self.notify = notify_mod

    # -------------------------------------------------------- duty

    def check_in(self, vol_id: str, desk_id: str, role: str, location: str | None) -> dict | None:
        old = self.get_duty(vol_id, include_expired=True)
        if not location:
            if old:
                self.t.delete_item(Key={"PK": f"DUTY#{vol_id}", "SK": "META"})
            return None
        zone = zone_of(location)
        if not zone:
            raise ValueError(f"unknown zone or hotspot: {location}")
        ts = self.now()
        item = {"PK": f"DUTY#{vol_id}", "SK": "META", "type": "DUTY", "volunteer_id": vol_id,
                "desk_id": desk_id, "role": role, "location": location, "zone": zone,
                "since": ts, "until": ts + DUTY_HOURS * 3600, "expires_at": ts + DUTY_HOURS * 3600 + 3600,
                "gsi1pk": f"DUTYZONE#{zone}", "gsi1sk": f"{location}#{vol_id}"}
        self.t.put_item(Item=item)
        return self._duty_view(item)

    def get_duty(self, vol_id: str, include_expired: bool = False) -> dict | None:
        it = self.t.get_item(Key={"PK": f"DUTY#{vol_id}", "SK": "META"}).get("Item")
        if not it or (not include_expired and int(it["until"]) <= self.now()):
            return None
        return db._clean(it)

    @staticmethod
    def _duty_view(d: dict) -> dict:
        return {"location": d["location"], "zone": d["zone"], "place": place_name(d["location"]),
                "until": int(d["until"])}

    def duties_in(self, zones: list[str]) -> list[dict]:
        out, now = [], self.now()
        for z in zones:
            r = self.t.query(IndexName="StatusIndex", KeyConditionExpression=Key("gsi1pk").eq(f"DUTYZONE#{z}"))
            out += [db._clean(i) for i in r["Items"] if int(i["until"]) > now]
        return out

    def coverage(self) -> list[dict]:
        lay = layout()
        duties = self.duties_in(list(lay["zones"]))
        rows = []
        for zid, z in lay["zones"].items():
            rows.append({"id": zid, "kind": "zone", "name": z["name"], "zone": zid,
                         "on_duty": sum(1 for d in duties if d["location"] == zid)})
            for hid in hotspots_in([zid]):
                rows.append({"id": hid, "kind": "hotspot", "name": lay["hotspots"][hid]["name"], "zone": zid,
                             "on_duty": sum(1 for d in duties if d["location"] == hid)})
        return rows

    # -------------------------------------------------------- alerts

    def create_alert(self, cluster_id: str, node: dict, desk_id: str,
                     start: Callable[[str, str], None] | None = None) -> dict | None:
        """One alert per missing person. A person reported missing again reopens theirs."""
        pid = node["person_id"]
        alert_id = f"A-{pid}"
        ts = self.now()
        old = self.t.query(KeyConditionExpression=Key("PK").eq(f"ALERT#{alert_id}"))["Items"]
        old_meta = next((i for i in old if i["SK"] == "META"), None)
        if old_meta and old_meta.get("status") != "ended":
            return None  # already searching for this person
        for i in old:  # reported missing again: start clean
            if i["SK"] != "META":
                self.t.delete_item(Key={"PK": i["PK"], "SK": i["SK"]})
        zone = node.get("last_seen_zone") if zone_of(node.get("last_seen_zone") or "") else None
        urgent = is_urgent(node.get("age"))
        level = 1 if zone else 3
        meta = {"PK": f"ALERT#{alert_id}", "SK": "META", "type": "ALERT", "alert_id": alert_id,
                "cluster_id": cluster_id, "person_id": pid, "desk_id": desk_id,
                "zone": zone, "last_seen_at": node.get("last_seen_at") or ts, "urgent": urgent,
                "description": describe(node), "level": 0, "level_since": ts, "created_at": ts,
                "status": "open", "photo_shared": bool(node.get("share_photo")),
                "expires_at": db.expiry(ts),
                "gsi1pk": "ALERTS#open", "gsi1sk": f"{desk_id}#{ts:012d}"}
        try:
            self.t.put_item(Item={k: v for k, v in meta.items() if v is not None},
                            ConditionExpression="attribute_not_exists(PK) OR #s = :ended",
                            ExpressionAttributeNames={"#s": "status"},
                            ExpressionAttributeValues={":ended": "ended"})
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None  # already searching for this person
            raise
        self._reach_level(meta, level)
        if start:
            start(alert_id, f"alert-{pid}-{ts}")
        return self.get_alert(alert_id)

    def get_alert(self, alert_id: str) -> dict | None:
        items = self.t.query(KeyConditionExpression=Key("PK").eq(f"ALERT#{alert_id}"))["Items"]
        meta = next((i for i in items if i["SK"] == "META"), None)
        if not meta:
            return None
        a = db._clean(meta)
        a["zones"] = sorted(i["SK"][5:] for i in items if i["SK"].startswith("ZONE#"))
        now = self.now()
        a["searchers"] = [i["SK"][9:] for i in items
                          if i["SK"].startswith("SEARCHER#") and int(i["until"]) > now]
        a["jobs"] = [db._clean(i) for i in items if i["SK"].startswith("JOB#")]
        return a

    def person_status(self, alert: dict) -> str | None:
        try:
            return self.repo.get_node(alert["cluster_id"], alert["person_id"])["status"]
        except db.NotFound:
            return None

    def is_open(self, alert: dict) -> bool:
        return alert.get("status") == "open" and self.person_status(alert) == db.MISSING

    def _reach_level(self, alert: dict, level: int) -> list[str]:
        """Add zone rows and hotspot jobs for a level; tell newly reached zones. Returns new zones."""
        aid, created, urgent = alert["alert_id"], int(alert["created_at"]), alert.get("urgent")
        new = []
        for z in zones_for_level(alert.get("zone"), level):
            if self._add_zone(aid, z, created, urgent):
                new.append(z)
        if level < 3 and alert.get("zone"):
            for h in hotspots_in(zones_for_level(alert["zone"], level)):
                self._add_job(aid, h)
        self.t.update_item(Key={"PK": f"ALERT#{aid}", "SK": "META"},
                           UpdateExpression="SET #l = :l, level_since = :t",
                           ExpressionAttributeNames={"#l": "level"},
                           ExpressionAttributeValues={":l": level, ":t": self.now()})
        alert["level"], alert["level_since"] = level, self.now()
        self._announce(alert, new)
        return new

    def _add_zone(self, aid: str, zone: str, created: int, urgent: bool) -> bool:
        try:
            self.t.put_item(Item={"PK": f"ALERT#{aid}", "SK": f"ZONE#{zone}", "type": "ALERTZONE",
                                  "alert_id": aid, "zone": zone, "expires_at": db.expiry(created),
                                  "gsi1pk": f"ALERTZONE#{zone}",
                                  "gsi1sk": f"{0 if urgent else 1}#{created:012d}#{aid}"},
                            ConditionExpression="attribute_not_exists(PK)")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def _add_job(self, aid: str, hotspot: str) -> None:
        try:
            self.t.put_item(Item={"PK": f"ALERT#{aid}", "SK": f"JOB#{hotspot}", "type": "JOB",
                                  "alert_id": aid, "hotspot": hotspot, "status": "open", "tried": [],
                                  "expires_at": db.expiry()},
                            ConditionExpression="attribute_not_exists(PK)")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def _zone_chats(self) -> dict[str, str]:
        try:
            return json.loads(os.environ.get("ZONE_CHAT_IDS", "{}") or "{}")
        except json.JSONDecodeError:
            return {}

    def _control_room(self, text: str) -> None:
        chat = os.environ.get("CONTROL_ROOM_CHAT_ID", "")
        if chat:
            self.notify.send_text(chat, text)

    def _announce(self, alert: dict, new_zones: list[str]) -> None:
        if not new_zones:
            return
        mins = max(0, (self.now() - int(alert.get("last_seen_at") or alert["created_at"])) // 60)
        text = (f"{'URGENT ' if alert.get('urgent') else ''}MISSING: {alert['description']}. "
                f"Last seen {place_name(alert.get('zone'))}, about {mins} min ago. "
                "Open Phir Milenge > Active searches.")
        chats = self._zone_chats()
        targets = list(chats) if ALL in new_zones else new_zones
        for z in targets:
            if chats.get(z):
                self.notify.send_text(chats[z], text)
        if ALL in new_zones:
            self._control_room(f"Search widened to every zone. {text}")

    # -------------------------------------------------------- workflow tick

    def tick(self, alert_id: str) -> dict:
        """Called by the search-alert state machine every Timings.tick seconds."""
        t = timings()
        alert = self.get_alert(alert_id)
        if not alert or alert["status"] != "open":
            return {"done": True}
        status = self.person_status(alert)
        if status in (None, db.SAFE, db.REUNITED):
            self.end(alert, "reunited" if status == db.REUNITED else "closed")
            return {"done": True}
        now = self.now()
        if now - int(alert["created_at"]) >= t.max_age:
            self.end(alert, "timed_out")
            self._control_room(f"Still missing after {t.max_age // 3600 or t.max_age // 60} "
                               f"{'h' if t.max_age >= 3600 else 'min'}: {alert['description']} "
                               f"(family {alert['cluster_id']}, desk {alert['desk_id']}). "
                               "The automatic search stopped; please follow up with police.")
            return {"done": True}
        if status != db.MISSING:
            return {"done": False, "paused": status}   # a match is being checked; wait

        active = len(alert["searchers"])
        level = next_level(alert, now, active, t)
        if level != alert["level"]:
            self._reach_level(alert, level)
            alert = self.get_alert(alert_id)
        f = 0.5 if alert.get("urgent") else 1.0
        if (alert["level"] >= 3 and active == 0 and not alert.get("cr_idle_sent")
                and now - int(alert["level_since"]) >= t.no_searcher * f):
            self._control_room(f"No volunteer has started searching for: {alert['description']} "
                               f"(last seen {place_name(alert.get('zone'))}, desk {alert['desk_id']}).")
            self._set_meta(alert_id, cr_idle_sent=True)
        self._dispatch_jobs(alert)
        return {"done": False, "level": alert["level"]}

    def _set_meta(self, alert_id: str, **fields: Any) -> None:
        names = {f"#k{i}": k for i, k in enumerate(fields)}
        values = {f":v{i}": v for i, v in enumerate(fields.values())}
        self.t.update_item(Key={"PK": f"ALERT#{alert_id}", "SK": "META"},
                           UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(fields))),
                           ExpressionAttributeNames=names, ExpressionAttributeValues=values)

    def end(self, alert: dict, reason: str) -> None:
        aid = alert["alert_id"]
        self.t.update_item(Key={"PK": f"ALERT#{aid}", "SK": "META"},
                           UpdateExpression="SET #s = :e, ended_reason = :r, ended_at = :t REMOVE gsi1pk, gsi1sk",
                           ExpressionAttributeNames={"#s": "status"},
                           ExpressionAttributeValues={":e": "ended", ":r": reason, ":t": self.now()})
        for z in alert.get("zones", []):
            self.t.update_item(Key={"PK": f"ALERT#{aid}", "SK": f"ZONE#{z}"},
                               UpdateExpression="REMOVE gsi1pk, gsi1sk")
        for j in alert.get("jobs", []):
            self.t.update_item(Key={"PK": f"ALERT#{aid}", "SK": j["SK"]},
                               UpdateExpression="REMOVE gsi1pk, gsi1sk")

    # -------------------------------------------------------- hotspot jobs

    def _dispatch_jobs(self, alert: dict) -> None:
        t, now = timings(), self.now()
        jobs = alert["jobs"]
        busy = {j["offered_to"] for j in jobs if j["status"] in JOB_HELD and j.get("offered_to")}
        for j in jobs:
            expired = j["status"] == "offered" and now - int(j.get("offered_at", 0)) >= t.offer
            if j["status"] in ("open", "uncovered") or expired:
                if expired:
                    busy.discard(j.get("offered_to"))
                chosen = self._offer(alert, j, busy)
                if chosen:
                    busy.add(chosen)

    def _offer(self, alert: dict, job: dict, busy: set[str]) -> str | None:
        h = job["hotspot"]
        hz = layout()["hotspots"][h]["zone"]
        duties = self.duties_in([hz] + neighbours(hz))
        tried = set(job.get("tried", []))
        d = pick_volunteer(h, duties, tried, busy)
        aid = alert["alert_id"]
        key = {"PK": f"ALERT#{aid}", "SK": f"JOB#{h}"}
        if not d:
            first = job["status"] != "uncovered"
            self.t.update_item(Key=key, UpdateExpression="SET #s = :u REMOVE offered_to, gsi1pk, gsi1sk",
                               ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":u": "uncovered"})
            if first:
                self._control_room(f"No free volunteer near {place_name(h)} to check for: "
                                   f"{alert['description']}. Please send someone or call the post there.")
            return None
        vid = d["volunteer_id"]
        # The alert must reach the volunteer's zone, or they could not see who to look for.
        if vid and d["zone"] not in alert["zones"] and ALL not in alert["zones"]:
            if self._add_zone(aid, d["zone"], int(alert["created_at"]), alert.get("urgent")):
                alert["zones"].append(d["zone"])
        self.t.update_item(
            Key=key,
            UpdateExpression="SET #s = :o, offered_to = :v, offered_at = :t, tried = list_append(tried, :vl), "
                             "gsi1pk = :g, gsi1sk = :gs",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":o": "offered", ":v": vid, ":t": self.now(), ":vl": [vid],
                                       ":g": f"JOBFOR#{vid}", ":gs": f"{aid}#{h}"})
        return vid

    def respond_job(self, alert: dict, hotspot: str, vol_id: str, action: str) -> dict:
        aid = alert["alert_id"]
        key = {"PK": f"ALERT#{aid}", "SK": f"JOB#{hotspot}"}
        allowed = {"accept": ("offered", "accepted"), "decline": ("offered", "open"),
                   "checked": ("accepted", "checked"), "found": ("accepted", "found")}
        if action not in allowed:
            raise ValueError("action must be accept, decline, checked or found")
        before, after = allowed[action]
        upd = "SET #s = :a, responded_at = :t"
        if after in ("open", "checked", "found"):
            upd += " REMOVE gsi1pk, gsi1sk"
        if after == "open":
            upd = upd.replace(" REMOVE", " REMOVE offered_to,")
        try:
            self.t.update_item(Key=key, UpdateExpression=upd,
                               ConditionExpression="#s = :b AND offered_to = :v",
                               ExpressionAttributeNames={"#s": "status"},
                               ExpressionAttributeValues={":a": after, ":t": self.now(), ":b": before, ":v": vol_id})
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise db.TransitionError(f"job is no longer {before} for you") from e
            raise
        if after == "open":   # pass it on straight away, don't wait for the next tick
            fresh = self.get_alert(aid)
            job = next(j for j in fresh["jobs"] if j["hotspot"] == hotspot)
            busy = {j["offered_to"] for j in fresh["jobs"] if j["status"] in JOB_HELD and j.get("offered_to")}
            self._offer(fresh, job, busy)
        return {"hotspot": hotspot, "status": after}

    def jobs_for(self, vol_id: str) -> list[dict]:
        r = self.t.query(IndexName="StatusIndex", KeyConditionExpression=Key("gsi1pk").eq(f"JOBFOR#{vol_id}"))
        return [db._clean(i) for i in r["Items"]]

    # -------------------------------------------------------- volunteers' list

    def alerts_for_zone(self, zone: str) -> list[dict]:
        ids: list[str] = []
        for z in (zone, ALL):
            r = self.t.query(IndexName="StatusIndex", KeyConditionExpression=Key("gsi1pk").eq(f"ALERTZONE#{z}"))
            for i in sorted(r["Items"], key=lambda i: i["gsi1sk"]):
                if i["alert_id"] not in ids:
                    ids.append(i["alert_id"])
        return [a for a in (self.get_alert(i) for i in ids) if a]

    def desk_alerts(self, desk_id: str | None) -> list[dict]:
        cond = Key("gsi1pk").eq("ALERTS#open")
        if desk_id:
            cond = cond & Key("gsi1sk").begins_with(f"{desk_id}#")
        r = self.t.query(IndexName="StatusIndex", KeyConditionExpression=cond)
        return [a for a in (self.get_alert(i["alert_id"]) for i in r["Items"]) if a]

    def join(self, alert_id: str, vol_id: str) -> None:
        ts = self.now()
        self.t.put_item(Item={"PK": f"ALERT#{alert_id}", "SK": f"SEARCHER#{vol_id}", "type": "SEARCHER",
                              "volunteer_id": vol_id, "since": ts, "until": ts + timings().searcher_ttl,
                              "expires_at": db.expiry(ts)})

    def leave(self, alert_id: str, vol_id: str) -> None:
        self.t.delete_item(Key={"PK": f"ALERT#{alert_id}", "SK": f"SEARCHER#{vol_id}"})
