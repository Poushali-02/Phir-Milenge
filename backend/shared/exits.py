"""Exit gates: which gate a pilgrim near a tower should use, and gate status.

The organisers assign each zone its exit (zones.json "exit"), because the river,
one-way routes and crowd control decide the right gate, not straight-line
distance. The control room can mark a gate "crowded" or "closed", and block a
crossing (checkpoint); the walking route goes round blocked crossings, and a
closed or unreachable gate is replaced by the quickest open gate by walking
route (shared/routes.py, Dijkstra). Code decides; no
location ever reaches the server (the public page works out the nearest tower
on the phone).

Items: GATE#<id> / META        status (open | crowded | closed), note, updated_at, by
       CHECKPOINT#<id> / META  status (open | blocked), note, updated_at, by
"""
from __future__ import annotations

import math
import os

from boto3.dynamodb.conditions import Key

from . import db, routes
from .search import layout

STATUSES = ("open", "crowded", "closed")
CP_STATUSES = ("open", "blocked")


def distance_m(a: dict, b: dict) -> float:
    """Haversine distance between two {lat, lng} points, metres."""
    r = 6_371_000
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lng"] - a["lng"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def recommend(zone_id: str, statuses: dict[str, str], blocked: frozenset[str] = frozenset()) -> dict | None:
    """The gate for someone near zone_id, with the walking route.

    Pure: statuses maps gate id -> open | crowded | closed; blocked is the set of
    checkpoint ids the control room has blocked. The organisers' gate stays the
    answer while it is open and reachable; otherwise the quickest open gate by
    walking route (Dijkstra over walkways.json), never straight-line distance.
    """
    lay = layout()
    z = lay["zones"].get(zone_id)
    if not z or not lay.get("gates"):
        return None
    gates = lay["gates"]
    assigned = z.get("exit")
    st = lambda g: statuses.get(g, "open")  # noqa: E731
    cps = routes.checkpoints()

    if assigned in gates and st(assigned) != "closed":
        r = routes.route(zone_id, assigned, blocked)
        if r:
            out = {**_pack(assigned, r, st(assigned)), "hint": z.get("exit_hint", ""), "assigned": True}
            usual = routes.route(zone_id, assigned) if blocked else r
            if usual and r["metres"] > usual["metres"]:
                names = [cps[c]["name"] for c in usual["checkpoints"] if c in blocked]
                out["detour"] = f"{' and '.join(names) or 'The usual way'} is blocked, so this route goes round it."
            if st(assigned) == "crowded":
                alt = _best_open(zone_id, {assigned}, statuses, blocked, avoid_crowded=True)
                if alt:
                    out["alternative"] = alt
            return out
        reason = f"The way to {gates[assigned]['name']} is blocked."
    else:
        reason = f"{gates[assigned]['name'] if assigned in gates else 'Your usual gate'} is closed."
    alt = _best_open(zone_id, {assigned}, statuses, blocked, avoid_crowded=False)
    if not alt:
        return {"gate": None, "status": "closed", "assigned": False,
                "hint": "No exit can be reached right now. Stay where you are and follow the loudspeaker announcements."}
    return {**alt, "assigned": False, "hint": f"{reason} Walk to {gates[alt['gate']]['name']} instead."}


def _pack(gate_id: str, r: dict, status: str) -> dict:
    return {"gate": gate_id, "walk_min": r["minutes"], "metres": r["metres"], "status": status,
            "route": r["line"], "via": r["via"]}


def _best_open(zone_id: str, exclude: set, statuses: dict, blocked: frozenset[str], avoid_crowded: bool) -> dict | None:
    """Quickest open gate by walking route."""
    best = None
    for gid in layout()["gates"]:
        s = statuses.get(gid, "open")
        if gid in exclude or s == "closed" or (avoid_crowded and s == "crowded"):
            continue
        r = routes.route(zone_id, gid, blocked)
        if r and (best is None or r["metres"] < best[1]["metres"]):
            best = (gid, r)
    return _pack(best[0], best[1], statuses.get(best[0], "open")) if best else None


def nearest_zone(lat: float, lng: float) -> tuple[str, float]:
    """Nearest tower to a point: (zone id, metres)."""
    p = {"lat": lat, "lng": lng}
    return min(((zid, distance_m(p, z)) for zid, z in layout()["zones"].items() if "lat" in z), key=lambda t: t[1])


def exit_text(zone_id: str, statuses: dict[str, str], blocked: frozenset[str] = frozenset()) -> str:
    """The answer as one plain message (Telegram, loudspeaker scripts)."""
    lay = layout()
    r = recommend(zone_id, statuses, blocked)
    zname = lay["zones"].get(zone_id, {}).get("name", zone_id)
    if not r or not r.get("gate"):
        return f"{zname}: {r['hint'] if r else 'no exit information.'}"
    g = lambda gid: lay["gates"][gid]["name"]  # noqa: E731
    lines = [f"{zname} → {g(r['gate'])}, {r['walk_min']} min walk.", r.get("detour", ""), r["hint"]]
    if r.get("via"):
        lines.append("Via: " + " → ".join(r["via"]) + ".")
    if r.get("status") == "crowded":
        lines.append("This gate is crowded."
                     + (f" {g(r['alternative']['gate'])} is {r['alternative']['walk_min']} min away."
                        if r.get("alternative") else ""))
    return "\n".join(x for x in lines if x)


def updates_channel() -> str | None:
    """Public channel name ("@Name") pilgrims can join, if one is configured."""
    c = os.environ.get("GATE_CHANNEL_ID", "").strip()
    return c if c.startswith("@") else None


def gate_change_text(gate_id: str, statuses: dict[str, str], note: str = "",
                     blocked: frozenset[str] = frozenset()) -> str:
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
        r = recommend(zid, statuses, blocked)
        if st == "open":
            lines.append(f"{z['name']} → {g(gate_id)}, {r['walk_min']} min.")
        elif not r or not r.get("gate"):
            lines.append(f"{z['name']}: all exits closed. Stay where you are and follow the announcements.")
        elif st == "closed":
            lines.append(f"{z['name']} → use {g(r['gate'])} ({r['walk_min']} min).")
        elif r.get("alternative"):
            lines.append(f"{z['name']}: or {g(r['alternative']['gate'])}, {r['alternative']['walk_min']} min.")
    lines.append("Send /map to the bot for your tower.")
    return "\n".join(lines)


def checkpoint_change_text(cp_id: str, statuses: dict[str, str], blocked: frozenset[str], note: str = "") -> str:
    """Channel post when a crossing is blocked or reopened: the towers whose usual route uses it."""
    lay = layout()
    cp = routes.checkpoints()[cp_id]
    g = lambda gid: lay["gates"][gid]["name"]  # noqa: E731
    lines = [f"🚧 {cp['name']} is BLOCKED." if cp_id in blocked else f"✅ {cp['name']} is open again."]
    lines += [f"Control room: {note}"] if note else []
    for zid, z in lay["zones"].items():
        usual = routes.route(zid, z["exit"]) if z.get("exit") else None
        if not usual or cp_id not in usual["checkpoints"]:
            continue
        r = recommend(zid, statuses, blocked)
        lines.append(f"{z['name']} → {g(r['gate'])}, {r['walk_min']} min." if r and r.get("gate")
                     else f"{z['name']}: no exit reachable. Stay put and follow the announcements.")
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

    # ---- checkpoints (crossings the control room can block)
    def checkpoint_statuses(self) -> dict[str, dict]:
        out = {cid: {"status": "open", "note": "", "updated_at": None} for cid in routes.checkpoints()}
        r = self.t.query(IndexName="StatusIndex", KeyConditionExpression=Key("gsi1pk").eq("CHECKPOINTS"))
        for i in r["Items"]:
            if i["checkpoint_id"] in out:
                out[i["checkpoint_id"]] = {"status": i["status"], "note": i.get("note", ""), "updated_at": int(i["updated_at"])}
        return out

    def blocked(self) -> frozenset[str]:
        return frozenset(c for c, v in self.checkpoint_statuses().items() if v["status"] == "blocked")

    def set_checkpoint(self, cp_id: str, status: str, note: str, by: str) -> dict:
        if cp_id not in routes.checkpoints():
            raise db.NotFound(cp_id)
        if status not in CP_STATUSES:
            raise ValueError("status must be open or blocked")
        item = {"PK": f"CHECKPOINT#{cp_id}", "SK": "META", "type": "CHECKPOINT", "checkpoint_id": cp_id,
                "status": status, "note": str(note or "")[:120], "updated_at": db.now(), "by": by,
                "gsi1pk": "CHECKPOINTS", "gsi1sk": cp_id}
        old = self.t.put_item(Item=item, ReturnValues="ALL_OLD").get("Attributes") or {}
        return {"checkpoint_id": cp_id, "status": status, "note": item["note"], "updated_at": item["updated_at"],
                "changed": old.get("status", "open") != status}

    def public_view(self) -> dict:
        """Everything the no-login exit page needs. No people, no volunteers."""
        lay = layout()
        st = self.statuses()
        flat = {g: v["status"] for g, v in st.items()}
        cst = self.checkpoint_statuses()
        blocked = frozenset(c for c, v in cst.items() if v["status"] == "blocked")
        return {
            "gates": {gid: {**g, **st[gid]} for gid, g in lay.get("gates", {}).items()},
            "desks": lay.get("desks", {}),
            "checkpoints": {cid: {"name": c["name"], "lat": c["lat"], "lng": c["lng"], **cst[cid]}
                            for cid, c in routes.checkpoints().items()},
            "updates_channel": updates_channel(),
            "zones": {zid: {"name": z["name"], "lat": z.get("lat"), "lng": z.get("lng"), "exit": recommend(zid, flat, blocked)}
                      for zid, z in lay["zones"].items()},
        }
