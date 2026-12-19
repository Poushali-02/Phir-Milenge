"""Exit gates and the staff map."""
import importlib
import json

from shared import authz, exits, search
from test_search import ADMIN, ALICE, FIONA, call, env, report_bablu  # noqa: F401  (env is a fixture)


def test_layout_has_gates_desks_and_an_exit_for_every_zone():
    lay = search.layout()
    assert lay["gates"] and lay["desks"]
    for z in lay["zones"].values():
        assert z["exit"] in lay["gates"] and z["lat"] and z["lng"]


def test_assigned_gate_when_open():
    r = exits.recommend("T4", {})
    assert r["gate"] == "G2" and r["assigned"] and r["walk_min"] == 11 and "bus stand" in r["hint"]


def test_crowded_gate_keeps_assignment_but_offers_alternative():
    r = exits.recommend("T4", {"G2": "crowded"})
    assert r["gate"] == "G2" and r["status"] == "crowded"
    assert r["alternative"]["gate"] in ("G1", "G3") and r["alternative"]["estimated"]


def test_closed_gate_sends_people_to_nearest_open_one():
    r = exits.recommend("T3", {"G2": "closed"})
    assert r["gate"] == "G1" and not r["assigned"] and "closed" in r["hint"]
    r = exits.recommend("T4", {"G2": "closed"})
    assert r["gate"] == "G3"                       # T4 is nearer Gate 3 than Gate 1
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
    assert t.startswith("Tower 4 → Gate 2 (bus road), 11 min walk.")
    assert "about" in exits.exit_text("T4", {"G2": "closed"}) and "Gate 3" in exits.exit_text("T4", {"G2": "closed"})
    assert "crowded" in exits.exit_text("T4", {"G2": "crowded"})


def test_telegram_map_command_tower_button_and_location(env, monkeypatch):  # noqa: F811
    m, fake, sent, clock = env
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
    monkeypatch.setenv("FRONTEND_URL", "https://phir-milenge.amplify.app")
    tg = importlib.reload(importlib.import_module("handlers.telegram_webhook"))
    from shared import notify
    buttons = []
    monkeypatch.setattr(notify, "send_text", lambda chat, text, b=None: (sent.append((chat, text)), buttons.append(b)))
    monkeypatch.setattr(notify, "telegram", lambda method, payload: None)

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
