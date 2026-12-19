"""Exit gates: which gate a pilgrim near a tower should use, and gate status.

The organisers assign each zone its exit (zones.json "exit"), because the river,
one-way routes and crowd control decide the right gate, not straight-line
distance. The control room can mark a gate "crowded" or "closed"; a closed gate
is skipped and the nearest open gate is suggested instead. Code decides; no
location ever reaches the server (the public page works out the nearest tower
on the phone).

Items: GATE#<id> / META   status (open | crowded | closed), note, updated_at, by
"""
from __future__ import annotations

import math
import os

from boto3.dynamodb.conditions import Key

from . import db
from .search import layout

STATUSES = ("open", "crowded", "closed")
WALK_M_PER_MIN = 50          # slow crowd pace, for estimated detours only


def distance_m(a: dict, b: dict) -> float:
    """Haversine distance between two {lat, lng} points, metres."""
    r = 6_371_000
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lng"] - a["lng"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def recommend(zone_id: str, statuses: dict[str, str]) -> dict | None:
    """The gate for someone near zone_id. Pure: statuses maps gate id -> status."""
    lay = layout()
    z = lay["zones"].get(zone_id)
    if not z or not lay.get("gates"):
        return None
    gates = lay["gates"]
    assigned = z.get("exit")
    st = lambda g: statuses.get(g, "open")  # noqa: E731
    if assigned in gates and st(assigned) != "closed":
        out = {"gate": assigned, "walk_min": z.get("exit_walk_min"), "hint": z.get("exit_hint", ""),
               "status": st(assigned), "assigned": True}
        if st(assigned) == "crowded":
            alt = _nearest_open(z, exclude={assigned}, statuses=statuses, avoid_crowded=True)
            if alt:
                out["alternative"] = alt
        return out
    alt = _nearest_open(z, exclude={assigned}, statuses=statuses, avoid_crowded=False)
    if not alt:
        return {"gate": None, "status": "closed", "assigned": False,
                "hint": "All exits are closed right now. Stay where you are and follow the loudspeaker announcements."}
    return {**alt, "assigned": False,
            "hint": f"{gates[assigned]['name'] if assigned in gates else 'Your usual gate'} is closed. "
                    f"Walk to {gates[alt['gate']]['name']} instead."}


def _nearest_open(z: dict, exclude: set, statuses: dict, avoid_crowded: bool) -> dict | None:
    gates = layout()["gates"]
    ok = [(distance_m(z, g), gid) for gid, g in gates.items()
          if gid not in exclude and statuses.get(gid, "open") != "closed"
          and not (avoid_crowded and statuses.get(gid, "open") == "crowded")]
    if not ok:
        return None
    d, gid = min(ok)
    return {"gate": gid, "walk_min": max(1, round(d * 1.3 / WALK_M_PER_MIN)), "status": statuses.get(gid, "open"),
            "estimated": True}


def nearest_zone(lat: float, lng: float) -> tuple[str, float]:
    """Nearest tower to a point: (zone id, metres)."""
    p = {"lat": lat, "lng": lng}
    return min(((zid, distance_m(p, z)) for zid, z in layout()["zones"].items() if "lat" in z), key=lambda t: t[1])


def exit_text(zone_id: str, statuses: dict[str, str]) -> str:
    """The answer as one plain message (Telegram, loudspeaker scripts)."""
    lay = layout()
    r = recommend(zone_id, statuses)
    zname = lay["zones"].get(zone_id, {}).get("name", zone_id)
    if not r or not r.get("gate"):
        return f"{zname}: {r['hint'] if r else 'no exit information.'}"
    g = lambda gid: lay["gates"][gid]["name"]  # noqa: E731
    about = "about " if r.get("estimated") else ""
    lines = [f"{zname} → {g(r['gate'])}, {about}{r['walk_min']} min walk.", r["hint"]]
    if r.get("status") == "crowded":
        lines.append("This gate is crowded."
                     + (f" {g(r['alternative']['gate'])} is about {r['alternative']['walk_min']} min away."
                        if r.get("alternative") else ""))
    return "\n".join(x for x in lines if x)


def updates_channel() -> str | None:
    """Public channel name ("@Name") pilgrims can join, if one is configured."""
    c = os.environ.get("GATE_CHANNEL_ID", "").strip()
    return c if c.startswith("@") else None


def gate_change_text(gate_id: str, statuses: dict[str, str], note: str = "") -> str:
    """Post for the public gate-updates channel. Gates and towers only: no people."""
    lay = layout()
    g = lambda gid: lay["gates"][gid]["name"]  # noqa: E731
    st = statuses.get(gate_id, "open")
    head = {"open": f"✅ {g(gate_id)} is OPEN again.", "crowded": f"⚠️ {g(gate_id)} is CROWDED.",
            "closed": f"⛔ {g(gate_id)} is CLOSED."}[st]
    lines = [head] + ([f"Control room: {note}"] if note else [])
    for zid, z in lay["zones"].items():
        if z.get("exit") != gate_id:
            continue
        r = recommend(zid, statuses)
        if st == "open":
            lines.append(f"{z['name']} → {g(gate_id)}, {r['walk_min']} min.")
        elif not r or not r.get("gate"):
            lines.append(f"{z['name']}: all exits closed. Stay where you are and follow the announcements.")
        elif st == "closed":
            lines.append(f"{z['name']} → use {g(r['gate'])} (about {r['walk_min']} min).")
        elif r.get("alternative"):
            lines.append(f"{z['name']}: or {g(r['alternative']['gate'])}, about {r['alternative']['walk_min']} min.")
    lines.append("Send /map to the bot for your tower.")
    return "\n".join(lines)


class Gates:
    def __init__(self, repo: db.Repo):
        self.t = repo.table

    def statuses(self) -> dict[str, dict]:
        out = {gid: {"status": "open", "note": "", "updated_at": None} for gid in layout().get("gates", {})}
        r = self.t.query(IndexName="StatusIndex", KeyConditionExpression=Key("gsi1pk").eq("GATES"))
        for i in r["Items"]:
            if i["gate_id"] in out:
                out[i["gate_id"]] = {"status": i["status"], "note": i.get("note", ""), "updated_at": int(i["updated_at"])}
        return out

    def set(self, gate_id: str, status: str, note: str, by: str) -> dict:
        if gate_id not in layout().get("gates", {}):
            raise db.NotFound(gate_id)
        if status not in STATUSES:
            raise ValueError("status must be open, crowded or closed")
        item = {"PK": f"GATE#{gate_id}", "SK": "META", "type": "GATE", "gate_id": gate_id, "status": status,
                "note": str(note or "")[:120], "updated_at": db.now(), "by": by,
                "gsi1pk": "GATES", "gsi1sk": gate_id}
        old = self.t.put_item(Item=item, ReturnValues="ALL_OLD").get("Attributes") or {}
        return {"gate_id": gate_id, "status": status, "note": item["note"], "updated_at": item["updated_at"],
                "changed": old.get("status", "open") != status}

    def flat(self) -> dict[str, str]:
        return {g: v["status"] for g, v in self.statuses().items()}

    def public_view(self) -> dict:
        """Everything the no-login exit page needs. No people, no volunteers."""
        lay = layout()
        st = self.statuses()
        flat = {g: v["status"] for g, v in st.items()}
        return {
            "gates": {gid: {**g, **st[gid]} for gid, g in lay.get("gates", {}).items()},
            "desks": lay.get("desks", {}),
            "updates_channel": updates_channel(),
            "zones": {zid: {"name": z["name"], "lat": z.get("lat"), "lng": z.get("lng"), "exit": recommend(zid, flat)}
                      for zid, z in lay["zones"].items()},
        }
