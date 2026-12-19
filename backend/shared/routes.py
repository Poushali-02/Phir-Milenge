"""Walking routes over the mela walkway network (Dijkstra's shortest path).

walkways.json is a graph: nodes (junctions and bends, [lat, lng]) and edges
(walkable paths; [a, b] both ways, [a, b, 1] one way a -> b). Edge cost is
walking time at a crowd pace. Every tower, gate, hotspot and desk in zones.json
is attached to its nearest node.

Checkpoints are crossings the control room can block (crowd crush, police
barricade). A blocked checkpoint node cannot be passed through, so routes go
around it, or the gate counts as unreachable.

The demo network is built from OpenStreetMap streets (ODbL). Organisers replace
it with the real walkways, including temporary barricades and one-way lanes,
which no public map has. Pure functions: no AWS, no location from users.
"""
from __future__ import annotations

import heapq
import json
import math
import os
from functools import lru_cache
from pathlib import Path

from .search import layout


def _file() -> Path:
    return Path(os.environ.get("WALKWAYS_FILE") or Path(__file__).resolve().parent.parent / "data" / "walkways.json")


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    r = 6_371_000
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


@lru_cache(maxsize=4)
def _graph(path: str, mtime: float) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    nodes = {k: (v[0], v[1]) for k, v in data["nodes"].items()}
    adj: dict[str, list[tuple[str, float]]] = {k: [] for k in nodes}
    for e in data["edges"]:
        a, b = e[0], e[1]
        if a not in nodes or b not in nodes:
            raise ValueError(f"walkway edge {a}-{b}: unknown node")
        m = _metres(nodes[a], nodes[b])
        adj[a].append((b, m))
        if not (len(e) > 2 and e[2]):
            adj[b].append((a, m))
    lay = layout()
    places = {pid: p for k in ("zones", "gates", "hotspots", "desks") for pid, p in lay.get(k, {}).items() if "lat" in p}
    attach = {pid: min(nodes, key=lambda n: _metres((p["lat"], p["lng"]), nodes[n])) for pid, p in places.items()}
    cps = data.get("checkpoints", {})
    for cid, c in cps.items():
        if c["node"] not in nodes:
            raise ValueError(f"checkpoint {cid}: unknown node {c['node']}")
    return {"nodes": nodes, "adj": adj, "attach": attach, "checkpoints": cps,
            "speed": float(data.get("speed_m_per_min", 50)), "names": {pid: p["name"] for pid, p in places.items()}}


def graph() -> dict:
    f = _file()
    return _graph(str(f), f.stat().st_mtime)


def checkpoints() -> dict:
    return graph()["checkpoints"]


def shortest(src: str, dst: str, blocked_nodes: frozenset[str] = frozenset()) -> tuple[float, list[str]] | None:
    """Dijkstra from node src to node dst, never passing through a blocked node."""
    g = graph()
    adj = g["adj"]
    dist, prev, heap = {src: 0.0}, {}, [(0.0, src)]
    while heap:
        du, u = heapq.heappop(heap)
        if u == dst:
            break
        if du > dist[u]:
            continue
        for v, m in adj[u]:
            if v in blocked_nodes and v != dst:
                continue
            nd = du + m
            if nd < dist.get(v, math.inf):
                dist[v], prev[v] = nd, u
                heapq.heappush(heap, (nd, v))
    if dst not in dist:
        return None
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    return dist[dst], path[::-1]


def route(from_place: str, to_place: str, blocked: frozenset[str] = frozenset()) -> dict | None:
    """Quickest walk between two places in zones.json, avoiding blocked checkpoints.

    Returns metres, minutes, the line to draw ([lng, lat] pairs, MapLibre order) and the
    landmarks passed on the way, or None when every way is blocked.
    """
    g = graph()
    if from_place not in g["attach"] or to_place not in g["attach"]:
        return None
    cps = g["checkpoints"]
    blocked_nodes = frozenset(cps[c]["node"] for c in blocked if c in cps)
    r = shortest(g["attach"][from_place], g["attach"][to_place], blocked_nodes)
    if not r:
        return None
    metres, path = r
    on_path = set(path[1:-1])
    landmarks = {n: pid for pid, n in g["attach"].items() if pid not in (from_place, to_place)}
    landmarks.update({c["node"]: c["name"] for c in cps.values()})
    via: list[str] = []
    for n in path[1:-1]:
        name = landmarks.get(n)
        name = g["names"].get(name, name) if name else None
        if name and name not in via:
            via.append(name)
    return {
        "metres": round(metres),
        "minutes": max(1, math.ceil(metres / g["speed"])),
        "line": [[g["nodes"][n][1], g["nodes"][n][0]] for n in path],
        "via": via[:4],
        "checkpoints": [cid for cid, c in cps.items() if c["node"] in on_path],
    }
