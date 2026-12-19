"""Exit gates and the staff map."""
import importlib
import json

import math
import os

from shared import authz, exits, routes, search
from test_search import ADMIN, ALICE, FIONA, call, env, report_bablu  # noqa: F401  (env is a fixture)


def test_layout_has_gates_desks_and_an_exit_for_every_zone():
    lay = search.layout()
    assert lay["gates"] and lay["desks"]
    for z in lay["zones"].values():
        assert z["exit"] in lay["gates"] and z["lat"] and z["lng"]


def test_assigned_gate_when_open():
    r = exits.recommend("T4", {})
    assert r["gate"] == "G2" and r["assigned"] and r["walk_min"] == 19 and "bus stand" in r["hint"]
    assert r["via"] == ["Bus road crossing"] and "detour" not in r
    lay = search.layout()
    assert r["route"][0] == [lay["zones"]["T4"]["lng"], lay["zones"]["T4"]["lat"]]     # starts at the tower
    assert r["route"][-1] == [lay["gates"]["G2"]["lng"], lay["gates"]["G2"]["lat"]]    # ends at the gate


def test_crowded_gate_keeps_assignment_but_offers_alternative():
    r = exits.recommend("T4", {"G2": "crowded"})
    assert r["gate"] == "G2" and r["status"] == "crowded"
    assert r["alternative"]["gate"] == "G3" and r["alternative"]["walk_min"] == 39 and r["alternative"]["route"]


def test_closed_gate_sends_people_to_nearest_open_one():
    r = exits.recommend("T3", {"G2": "closed"})
    assert r["gate"] == "G1" and not r["assigned"] and "closed" in r["hint"]
    r = exits.recommend("T4", {"G2": "closed"})
    assert r["gate"] == "G3" and r["walk_min"] == 39   # by walking route: Gate 3 is 39 min, Gate 1 is 44
    r = exits.recommend("T4", {"G1": "closed", "G2": "closed", "G3": "closed"})
    assert r["gate"] is None and "Stay where you are" in r["hint"]


def test_distance():
    assert 1000 < exits.distance_m({"lat": 21.638, "lng": 88.07}, {"lat": 21.638, "lng": 88.08}) < 1100


def test_cedar_only_control_room_sets_gates():
    board = authz.singleton("GateBoard")
    def can(role, action, res):
        p = [authz.camp("c"), authz.desk("d", "c"), authz.volunteer("v", "d", role)]
        return authz.authorize(p[-1]["uid"], action, res["uid"], p + [res]).allowed
    assert can("admin", "SetGateStatus", board)
    assert not can("desk", "SetGateStatus", board) and not can("field", "SetGateStatus", board)
    roster = authz.singleton("DutyRoster")
    assert can("field", "ViewMap", roster) and can("desk", "ViewMap", roster) and can("admin", "ViewMap", roster)


def test_gate_switch_changes_public_exit_page(env):  # noqa: F811
    m, fake, sent, clock = env
    s = m["search_alerts"]
    pub = importlib.reload(importlib.import_module("handlers.public_api"))

    def public():
        r = pub.handler({"routeKey": "GET /public/exits", "pathParameters": {}}, None)
        return r["statusCode"], json.loads(r["body"])

    code, before = public()
    assert code == 200 and before["zones"]["T4"]["exit"]["gate"] == "G2"
    body = json.dumps(before)
    assert "fiona" not in body and "on_duty" not in body          # no people on the public page

    g2 = {"gate_id": "G2"}
    assert call(s, "POST /gates/{gate_id}", ALICE, {"status": "closed"}, g2)[0] == 403
    assert call(s, "POST /gates/{gate_id}", ADMIN, {"status": "shut"}, g2)[0] == 400
    assert call(s, "POST /gates/{gate_id}", ADMIN, {"status": "closed"}, {"gate_id": "G9"})[0] == 404
    code, r = call(s, "POST /gates/{gate_id}", ADMIN, {"status": "closed", "note": "crush at bus road"}, g2)
    assert code == 200 and r["status"] == "closed"
    after = public()[1]
    assert after["gates"]["G2"]["status"] == "closed" and after["gates"]["G2"]["note"] == "crush at bus road"
    assert after["zones"]["T4"]["exit"]["gate"] == "G3"


def test_staff_map_counts_and_searching_zones(env):  # noqa: F811
    m, fake, sent, clock = env
    s = m["search_alerts"]
    call(s, "POST /duty", FIONA, {"location": "H-bus"})
    report_bablu(m)                                    # last seen T4
    code, mp = call(s, "GET /map", FIONA)
    assert code == 200 and mp["my_location"] == "H-bus"
    assert {p["id"]: p["on_duty"] for p in mp["places"]}["H-bus"] == 1
    assert mp["searching_zones"] == {"T4": 1}
    assert set(mp["gates"]) == {"G1", "G2", "G3"}
    assert "Bablu" not in json.dumps(mp)               # counts only, no names on the map


def test_exit_text_and_nearest_zone():
    assert exits.nearest_zone(21.6379, 88.0851)[0] == "T4"
    t = exits.exit_text("T4", {})
    assert t.startswith("Tower 4 → Gate 2 (bus road), 19 min walk.") and "Via: Bus road crossing." in t
    closed = exits.exit_text("T4", {"G2": "closed"})
    assert "is closed" in closed and closed.startswith("Tower 4 → Gate 3 (east), 39 min walk.")
    assert "crowded" in exits.exit_text("T4", {"G2": "crowded"})


def test_telegram_map_command_tower_button_and_location(env, monkeypatch):  # noqa: F811
    m, fake, sent, clock = env
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
    monkeypatch.setenv("FRONTEND_URL", "https://phir-milenge.amplify.app")
    tg = importlib.reload(importlib.import_module("handlers.telegram_webhook"))
    from shared import notify
    buttons = []
    monkeypatch.setattr(notify, "send_text", lambda chat, text, b=None: (sent.append((chat, text)), buttons.append(b)))
    calls = []
    monkeypatch.setattr(notify, "telegram", lambda method, payload: calls.append((method, payload)))

    def update(u):
        r = tg.handler({"headers": {"X-Telegram-Bot-Api-Secret-Token": "s3cret"}, "body": json.dumps(u)}, None)
        assert r["statusCode"] == 200

    update({"message": {"chat": {"id": 77, "type": "private"}, "text": "/start"}})
    assert "/map" in sent[-2][1] and buttons[-1][0][0]["text"] == "🗺 Open the exit map"
    update({"message": {"chat": {"id": 77, "type": "private"}, "text": "/map"}})
    assert buttons[-1][0][0]["url"] == "https://phir-milenge.amplify.app/exit"
    assert {"text": "Tower 4", "callback_data": "exit:T4"} in [b for row in buttons[-1] for b in row]

    update({"callback_query": {"id": "q", "data": "exit:T4", "message": {"chat": {"id": 77}}}})
    assert sent[-1] == (77, exits.exit_text("T4", {}))
    venue = [p for meth, p in calls if meth == "sendVenue"][-1]
    g2 = search.layout()["gates"]["G2"]
    assert venue["chat_id"] == 77 and (venue["latitude"], venue["longitude"]) == (g2["lat"], g2["lng"])
    assert venue["title"] == "Gate 2 (bus road)" and "19 min" in venue["address"]

    update({"message": {"chat": {"id": 77, "type": "private"}, "location": {"latitude": 21.6383, "longitude": 88.0948}}})
    assert sent[-1][1].startswith("Tower 6 → Gate 3")
    update({"message": {"chat": {"id": 77, "type": "private"}, "location": {"latitude": 22.57, "longitude": 88.36}}})
    assert "outside the mela area" in sent[-1][1]
    items = m["search_alerts"].repo.table.scan()["Items"]
    assert not any("22.57" in json.dumps(i, default=str) or "21.6383" in json.dumps(i, default=str) for i in items)  # never stored


def test_gate_change_posts_to_public_channel_once(env, monkeypatch):  # noqa: F811
    m, fake, sent, clock = env
    s = m["search_alerts"]
    g2 = {"gate_id": "G2"}
    code, r = call(s, "POST /gates/{gate_id}", ADMIN, {"status": "closed"}, g2)
    assert code == 200 and r["posted"] is False and not [c for c, _ in sent if c == "@PhirGates"]  # no channel set

    monkeypatch.setenv("GATE_CHANNEL_ID", "@PhirGates")
    code, r = call(s, "POST /gates/{gate_id}", ADMIN, {"status": "closed"}, g2)
    assert r["changed"] is False and r["posted"] is False          # same status again: no repeat post
    call(s, "POST /gates/{gate_id}", ADMIN, {"status": "open"}, g2)
    call(s, "POST /gates/{gate_id}", ADMIN, {"status": "closed", "note": "bus road jammed"}, g2)
    posts = [t for c, t in sent if c == "@PhirGates"]
    assert len(posts) == 2
    assert posts[0].startswith("✅ Gate 2 (bus road) is OPEN again.")
    assert posts[1].startswith("⛔ Gate 2 (bus road) is CLOSED.\nControl room: bus road jammed")
    assert "Tower 3 → use Gate 1" in posts[1] and "Tower 4 → use Gate 3" in posts[1]
    assert "fiona" not in "".join(posts).lower()

    call(s, "POST /gates/{gate_id}", ADMIN, {"status": "crowded"}, {"gate_id": "G3"})
    assert sent[-1][1].startswith("⚠️ Gate 3 (east) is CROWDED.") and "Tower 5: or Gate" in sent[-1][1]
    pub = importlib.reload(importlib.import_module("handlers.public_api"))
    body = json.loads(pub.handler({"routeKey": "GET /public/exits", "pathParameters": {}}, None)["body"])
    assert body["updates_channel"] == "@PhirGates"


# ---------------------------------------------------------------- walking routes (Dijkstra)


def test_route_minutes_match_metres_and_every_zone_reaches_its_gate():
    speed = routes.graph()["speed"]
    for zid, z in search.layout()["zones"].items():
        r = routes.route(zid, z["exit"])
        assert r and r["minutes"] == max(1, math.ceil(r["metres"] / speed)) and len(r["line"]) >= 2


def test_dijkstra_finds_the_shortest_path():
    """Compare with an exhaustive Bellman-Ford over the same graph."""
    g = routes.graph()
    src, dst = g["attach"]["T4"], g["attach"]["G3"]
    dist = {n: math.inf for n in g["nodes"]}
    dist[src] = 0.0
    for _ in range(len(g["nodes"])):
        changed = False
        for u, edges in g["adj"].items():
            for v, m in edges:
                if dist[u] + m < dist[v] - 1e-9:
                    dist[v], changed = dist[u] + m, True
        if not changed:
            break
    metres, path = routes.shortest(src, dst)
    assert abs(metres - dist[dst]) < 1e-6 and path[0] == src and path[-1] == dst


def test_blocked_checkpoint_means_detour_or_another_gate():
    cp = routes.checkpoints()["C2"]
    r = exits.recommend("T4", {}, frozenset({"C2"}))
    assert r["gate"] == "G2" and r["walk_min"] == 31 and "Bus road crossing is blocked" in r["detour"]
    assert [cp["lng"], cp["lat"]] not in r["route"]                    # never passes the blocked crossing
    assert exits.recommend("T1", {}, frozenset({"C2"}))["walk_min"] == 22   # other routes unchanged
    # gate open but every way to it blocked: the quickest other gate, with the reason
    r = exits.recommend("T4", {"G3": "closed"}, frozenset(routes.checkpoints()))
    assert r["gate"] in ("G1", "G2")


def test_one_way_paths(tmp_path, monkeypatch):
    lay = search.layout()
    t4, g2 = lay["zones"]["T4"], lay["gates"]["G2"]
    nodes = {"a": [t4["lat"], t4["lng"]], "m": [(t4["lat"] + g2["lat"]) / 2, (t4["lng"] + g2["lng"]) / 2], "b": [g2["lat"], g2["lng"]]}
    f = tmp_path / "w.json"
    f.write_text(json.dumps({"nodes": nodes, "edges": [["a", "m"], ["b", "m", 1]], "checkpoints": {}}))
    monkeypatch.setenv("WALKWAYS_FILE", str(f))
    assert routes.route("T4", "G2") is None                 # m -> b is against the one-way lane
    f.write_text(json.dumps({"nodes": nodes, "edges": [["a", "m"], ["m", "b", 1]], "checkpoints": {}}))
    os.utime(f, (1, 2))                                     # new mtime: reload
    assert routes.route("T4", "G2")["metres"] > 0
    assert routes.route("G2", "T4") is None                 # and not back the other way


def test_checkpoint_switch_endpoint_and_channel(env, monkeypatch):  # noqa: F811
    m, fake, sent, clock = env
    s = m["search_alerts"]
    c2 = {"checkpoint_id": "C2"}
    assert call(s, "POST /checkpoints/{checkpoint_id}", ALICE, {"status": "blocked"}, c2)[0] == 403
    assert call(s, "POST /checkpoints/{checkpoint_id}", ADMIN, {"status": "shut"}, c2)[0] == 400
    assert call(s, "POST /checkpoints/{checkpoint_id}", ADMIN, {"status": "blocked"}, {"checkpoint_id": "C9"})[0] == 404
    monkeypatch.setenv("GATE_CHANNEL_ID", "@PhirGates")
    code, r = call(s, "POST /checkpoints/{checkpoint_id}", ADMIN, {"status": "blocked", "note": "crowd crush"}, c2)
    assert code == 200 and r["posted"]
    post = [t for c, t in sent if c == "@PhirGates"][-1]
    assert post.startswith("🚧 Bus road crossing is BLOCKED.\nControl room: crowd crush")
    assert "Tower 4 → Gate 2 (bus road), 31 min." in post and "Tower 3" in post and "Tower 1" not in post

    pub = importlib.reload(importlib.import_module("handlers.public_api"))
    body = json.loads(pub.handler({"routeKey": "GET /public/exits", "pathParameters": {}}, None)["body"])
    assert body["checkpoints"]["C2"]["status"] == "blocked"
    assert body["zones"]["T4"]["exit"]["walk_min"] == 31 and body["zones"]["T4"]["exit"]["detour"]
    assert call(s, "GET /map", FIONA)[1]["checkpoints"]["C2"]["status"] == "blocked"
