"""Active search: zones, widening, hotspot jobs, Cedar rules, and handover restart."""
import importlib
import json
import os

import boto3
import pytest
from moto import mock_aws

from shared import authz, db, search

# ---------------------------------------------------------------- pure decisions

T = search.PROD


def alert(level=1, created=0, since=0, urgent=False):
    return {"level": level, "created_at": created, "level_since": since, "urgent": urgent}


def test_layout_is_consistent():
    lay = search.layout()
    assert search.zone_of("H-bus") == "T4" and search.zone_of("T4") == "T4" and search.zone_of("nope") is None
    assert set(search.hotspots_in(["T4"])) == {"H-bus", "H-police-4"}
    for z in lay["zones"].values():
        assert all(n in lay["zones"] for n in z["neighbours"])


def test_widening_by_time():
    assert search.next_level(alert(), 599, active_searchers=3, t=T) == 1
    assert search.next_level(alert(), 600, active_searchers=3, t=T) == 2
    assert search.next_level(alert(level=2), 1799, active_searchers=3, t=T) == 2
    assert search.next_level(alert(level=2), 1800, active_searchers=3, t=T) == 3
    assert search.next_level(alert(level=3), 99999, 0, T) == 3


def test_urgent_widens_twice_as_fast():
    assert search.next_level(alert(urgent=True), 300, active_searchers=3, t=T) == 2
    assert search.next_level(alert(urgent=False), 300, active_searchers=3, t=T) == 1


def test_escalate_early_when_nobody_searches():
    # 5 min with nobody tapping "I'm searching": widen before the 10 min timer
    assert search.next_level(alert(), 300, active_searchers=0, t=T) == 2
    assert search.next_level(alert(), 300, active_searchers=1, t=T) == 1
    # idle time counts from when the level started, not from creation
    assert search.next_level(alert(level=2, created=0, since=500), 700, 0, T) == 2
    assert search.next_level(alert(level=2, created=0, since=500), 800, 0, T) == 3


def test_zones_for_level():
    assert search.zones_for_level("T4", 1) == ["T4"]
    assert search.zones_for_level("T4", 2) == ["T4", "T3", "T5"]
    assert search.zones_for_level("T4", 3) == ["ALL"]
    assert search.zones_for_level(None, 1) == ["ALL"]          # last seen unknown: everyone


def duty(v, loc):
    return {"volunteer_id": v, "location": loc, "zone": search.zone_of(loc)}


def test_pick_nearest_free_volunteer():
    duties = [duty("far", "T1"), duty("next-zone", "T5"), duty("same-zone", "T4"), duty("at-spot", "H-bus")]
    assert search.pick_volunteer("H-bus", duties, set(), set())["volunteer_id"] == "at-spot"
    assert search.pick_volunteer("H-bus", duties, {"at-spot"}, set())["volunteer_id"] == "same-zone"
    assert search.pick_volunteer("H-bus", duties, {"at-spot"}, {"same-zone"})["volunteer_id"] == "next-zone"
    assert search.pick_volunteer("H-bus", [duty("far", "T1")], set(), set()) is None


def test_description_has_no_name():
    d = search.describe({"name": "Bablu Das", "age": 6, "gender": "m", "marks": "red jumper", "district": "Bankura"})
    assert d == "Boy, 6, red jumper, from Bankura" and "Bablu" not in d
    assert search.describe({"age": None}).startswith("Person, age unknown")
    assert search.is_urgent(6) and search.is_urgent(70) and search.is_urgent(None) and not search.is_urgent(30)


# ---------------------------------------------------------------- Cedar


def vol(vid, role="field", desk="desk-A", zone=None):
    return [authz.camp("c"), authz.desk(desk, "c"), authz.volunteer(vid, desk, role, zone)]


def can(principal_ents, action, resource_ent, extra=(), context=None):
    p = principal_ents[-1]["uid"]
    return authz.authorize(p, action, resource_ent["uid"], list(principal_ents) + [resource_ent, *extra], context).allowed


A_T4 = authz.search_alert("A-1", "desk-A", ["T4"], True, True)


def test_cedar_alert_visible_only_on_duty_in_reached_zone():
    assert can(vol("f", zone="T4"), "ViewSearchAlert", A_T4)
    assert can(vol("f", zone="T4", desk="desk-B"), "JoinSearch", A_T4)          # any desk's volunteer helps
    assert not can(vol("f", zone="T1"), "ViewSearchAlert", A_T4)
    assert not can(vol("f"), "ViewSearchAlert", A_T4)                           # not checked in
    assert not can(vol("a", role="admin", zone="T4"), "ViewSearchAlert", A_T4)
    closed = authz.search_alert("A-1", "desk-A", ["T4"], False, True)
    assert not can(vol("f", zone="T4"), "ViewSearchAlert", closed)              # found: gone at once
    everywhere = authz.search_alert("A-1", "desk-A", ["ALL"], True, True)
    assert can(vol("f", zone="T1"), "ViewSearchAlert", everywhere)


def test_cedar_photo_needs_searching_and_family_consent():
    me = vol("f", zone="T4")
    assert not can(me, "ViewSearchPhoto", A_T4, context={"searching": False})
    assert can(me, "ViewSearchPhoto", A_T4, context={"searching": True})
    no_share = authz.search_alert("A-1", "desk-A", ["T4"], True, False)
    assert not can(me, "ViewSearchPhoto", no_share, context={"searching": True})


def test_cedar_job_only_for_the_volunteer_offered():
    job = authz.search_job("A-1#H-bus", "A-1", "offered", "fiona")
    assert can(vol("fiona", zone="T4"), "RespondSearchJob", job, [A_T4])
    assert not can(vol("someone", zone="T4"), "RespondSearchJob", job, [A_T4])
    closed = authz.search_alert("A-1", "desk-A", ["T4"], False, True)
    assert not can(vol("fiona", zone="T4"), "RespondSearchJob", job, [closed])


def test_cedar_status_and_coverage():
    assert can(vol("d", role="desk"), "ViewSearchStatus", A_T4)
    assert not can(vol("d", role="desk", desk="desk-B"), "ViewSearchStatus", A_T4)
    assert can(vol("a", role="admin", desk="cr"), "ViewSearchStatus", A_T4)
    roster = authz.singleton("DutyRoster")
    assert can(vol("f"), "CheckIn", roster) and not can(vol("a", role="admin"), "CheckIn", roster)
    assert can(vol("a", role="admin"), "ViewCoverage", roster) and not can(vol("f"), "ViewCoverage", roster)


def restart_ents(age, restarters, status="escalated"):
    return [authz.cluster("C", "desk-A"), authz.node("P", "C", age, True),
            authz.candidate_pair("PAIR-1", "desk-A", "P", "P", status, ["x", "y"], restarters)]


def test_cedar_restart_minor_needs_two_volunteers():
    pair = restart_ents(9, ["alice"])
    desk = vol("alice", role="desk")
    assert not can(desk, "RestartHandover", pair[-1], pair[:-1])
    assert not can(desk, "ApproveRestart", pair[-1], pair[:-1])               # alice can't count twice
    two = restart_ents(9, ["alice", "arjun"])
    assert can(vol("arjun", role="desk"), "RestartHandover", two[-1], two[:-1])
    adult = restart_ents(40, ["alice"])
    assert can(desk, "RestartHandover", adult[-1], adult[:-1])
    live = restart_ents(40, ["alice"], status="handover_pending")
    assert not can(desk, "RestartHandover", live[-1], live[:-1])              # only escalated ones
    other = restart_ents(40, ["bina"])
    assert not can(vol("bina", role="desk", desk="desk-B"), "RestartHandover", other[-1], other[:-1])


# ---------------------------------------------------------------- end to end through the handlers


def claims(sub, desk, role, camp="camp-1"):
    return {"requestContext": {"authorizer": {"jwt": {"claims": {
        "sub": sub, "custom:desk_id": desk, "custom:camp_id": camp, "cognito:groups": f"[{role}]"}}}}}


def call(mod, route, who, body=None, path=None):
    ev = {**claims(*who), "routeKey": route, "body": json.dumps(body or {}), "pathParameters": path or {}}
    r = mod.handler(ev, None)
    return r["statusCode"], json.loads(r["body"])


ALICE = ("alice", "desk-A", "desk")
ARJUN = ("arjun", "desk-A", "desk")
BINA = ("bina", "desk-B", "desk")
FIONA = ("fiona", "desk-A", "field")
FARHAN = ("farhan", "desk-B", "field")
FAR = ("faraway", "desk-B", "field")
ADMIN = ("ravi", "control", "admin")


class FakeSfn:
    def __init__(self):
        self.started = []

    def start_execution(self, **kw):
        self.started.append({"name": kw["name"], **json.loads(kw["input"])})

    def send_task_success(self, **kw):
        pass

    def send_task_failure(self, **kw):
        pass


class Clock:
    def __init__(self, t=1_800_000_000):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("MEDIA_BUCKET", "media-test")
    monkeypatch.setenv("SEARCH_STATE_MACHINE_ARN", "arn:aws:states:ap-south-1:123456789012:stateMachine:s")
    monkeypatch.setenv("CONTROL_ROOM_CHAT_ID", "-100cr")
    monkeypatch.setenv("ZONE_CHAT_IDS", json.dumps({"T4": "-100t4", "T1": "-100t1"}))
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="ap-south-1")
        db.create_table(os.environ["TABLE_NAME"], ddb)
        mods = {n: importlib.reload(importlib.import_module(f"handlers.{n}"))
                for n in ("cluster_intake", "search_alerts", "qr_scan", "verify_pair", "sfn_handover")}
        fake = FakeSfn()
        mods["cluster_intake"].sfn = fake
        mods["verify_pair"].sfn = fake
        sent = []
        from shared import notify
        monkeypatch.setattr(notify, "send_text", lambda chat, text, buttons=None: sent.append((chat, text)))
        clock = Clock()
        mods["search_alerts"].svc.now = clock
        monkeypatch.setattr(db, "now", clock)
        yield mods, fake, sent, clock


def report_bablu(m, last_seen="T4", share=True):
    code, r = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "reactive", "anchor_contact": "9000000017",
        "members": [{"name": "Sunita Das", "age": 34, "status": "safe"},
                    {"name": "Bablu Das", "age": 6, "gender": "m", "marks": "red jumper", "status": "missing",
                     "last_seen_zone": last_seen, "last_seen_minutes_ago": 15, "share_photo": share}]})
    assert code == 201, r
    return r


def test_alert_reaches_zone_offers_hotspots_and_widens(env):
    m, fake, sent, clock = env
    s = m["search_alerts"]
    assert call(s, "POST /duty", FIONA, {"location": "H-bus"})[0] == 200
    assert call(s, "POST /duty", FAR, {"location": "T1"})[0] == 200
    assert call(s, "POST /duty", ("ravi", "control", "admin"), {"location": "T4"})[0] == 403
    assert call(s, "POST /duty", FIONA, {"location": "Atlantis"})[0] == 400

    r = report_bablu(m)
    [aid] = r["search_alerts"]
    assert fake.started[-1]["alert_id"] == aid
    zone_msgs = [t for c, t in sent if c == "-100t4"]
    assert len(zone_msgs) == 1 and "Bablu" not in zone_msgs[0]                  # zone group, no name

    code, mine = call(s, "GET /search", FIONA)
    assert code == 200 and [a["alert_id"] for a in mine["alerts"]] == [aid]
    assert mine["alerts"][0]["name"] == "Bablu Das" and mine["alerts"][0]["urgent"]
    assert call(s, "GET /search", FAR)[1]["alerts"] == []                       # T1 not reached yet

    # first tick: H-bus goes to Fiona (she is there); the police booth has nobody free nearby
    s.tick_handler({"alert_id": aid}, None)
    jobs = call(s, "GET /search", FIONA)[1]["jobs"]
    assert [(j["hotspot"], j["status"]) for j in jobs] == [("H-bus", "offered")]
    assert any(c == "-100cr" and "Police booth near T4" in t for c, t in sent)
    assert call(s, "POST /alerts/{alert_id}/jobs/{hotspot}", FAR, {"action": "accept"},
                {"alert_id": aid, "hotspot": "H-bus"})[0] == 403                # not offered to him
    code, r2 = call(s, "POST /alerts/{alert_id}/jobs/{hotspot}", FIONA, {"action": "accept"},
                    {"alert_id": aid, "hotspot": "H-bus"})
    assert code == 200 and r2["status"] == "accepted"

    # nobody tapped "I'm searching" for 2.5 min (child: half of 5 min) -> neighbours now
    clock.t += 151
    s.tick_handler({"alert_id": aid}, None)
    code, desk = call(s, "GET /alerts/desk", ALICE)
    assert desk["alerts"][0]["level"] == 2 and "Tower 3" in desk["alerts"][0]["zones"]
    assert call(s, "GET /alerts/desk", BINA)[1]["alerts"] == []                 # other desk: no
    assert len(call(s, "GET /alerts/desk", ADMIN)[1]["alerts"]) == 1            # control room: all

    # 15 min (child: half of 30) -> every zone + control room
    clock.t += 750
    s.tick_handler({"alert_id": aid}, None)
    assert [a["alert_id"] for a in call(s, "GET /search", FAR)[1]["alerts"]] == [aid]
    assert any(c == "-100cr" and "every zone" in t for c, t in sent)
    assert any(c == "-100t1" for c, _ in sent)


def test_photo_only_while_searching_and_gone_when_found(env):
    m, fake, sent, clock = env
    s = m["search_alerts"]
    call(s, "POST /duty", FIONA, {"location": "T4"})
    call(s, "POST /duty", FAR, {"location": "T1"})
    r = report_bablu(m)
    [aid] = r["search_alerts"]
    cid = r["cluster_id"]
    pid = next(n["person_id"] for n in r["nodes"] if n["name"] == "Bablu Das")
    s.repo.table.update_item(Key={"PK": f"CLUSTER#{cid}", "SK": f"NODE#{pid}"},
                             UpdateExpression="SET photo_key = :k", ExpressionAttributeValues={":k": "missing/x.jpg"})
    p = {"alert_id": aid}
    assert call(s, "GET /alerts/{alert_id}/photo", FIONA, path=p)[0] == 403     # not searching yet
    assert call(s, "POST /alerts/{alert_id}/join", FAR, path=p)[0] == 403       # wrong zone
    assert call(s, "POST /alerts/{alert_id}/join", FIONA, path=p)[0] == 200
    code, ph = call(s, "GET /alerts/{alert_id}/photo", FIONA, path=p)
    assert code == 200 and "missing/x.jpg" in ph["photo_url"]
    assert call(s, "GET /search", FIONA)[1]["alerts"][0]["me_searching"]

    # "Found them" -> prefill, then the found-person form proposes exactly this person
    code, f = call(s, "POST /alerts/{alert_id}/found", FIONA, path=p)
    assert code == 200 and f["prefill"]["name"] == "Bablu Das"
    s.repo.table.put_item(Item={"PK": "CLUSTER#FOUND-1", "SK": "META", "type": "CLUSTER", "cluster_id": "FOUND-1",
                                "desk_id": "desk-A", "status": "REGISTERED"})
    s.repo.table.put_item(Item={"PK": "CLUSTER#FOUND-1", "SK": "NODE#F-1", "type": "NODE", "cluster_id": "FOUND-1",
                                "person_id": "F-1", "name": "Bablu", "age": 6, "status": "safe",
                                "consent_recorded": True})
    found_mod = importlib.reload(importlib.import_module("handlers.intake_found"))
    from shared import http as h
    pair_id = found_mod._from_search_alert(h.Volunteer("fiona", "desk-A", "camp-1", "field"), aid, ("FOUND-1", "F-1"))
    assert pair_id
    q = call(m["verify_pair"], "GET /queue", ALICE)[1]["items"]
    assert [i["source"] for i in q if i["type"] == "PAIR"] == ["search_alert"]

    # the person is no longer missing: alert and photo disappear immediately
    assert call(s, "GET /search", FIONA)[1]["alerts"] == []
    assert call(s, "GET /alerts/{alert_id}/photo", FIONA, path=p)[0] == 403
    assert s.tick_handler({"alert_id": aid}, None) == {"done": False, "paused": "found_unverified"}

    # desk says "Not the same" -> missing again -> alert is back
    call(m["verify_pair"], "POST /pairs/{pair_id}/decision", ALICE, {"decision": "not_same"}, {"pair_id": pair_id})
    assert [a["alert_id"] for a in call(s, "GET /search", FIONA)[1]["alerts"]] == [aid]


def test_photo_hidden_without_family_consent(env):
    m, fake, sent, clock = env
    s = m["search_alerts"]
    call(s, "POST /duty", FIONA, {"location": "T4"})
    r = report_bablu(m, share=False)
    [aid] = r["search_alerts"]
    call(s, "POST /alerts/{alert_id}/join", FIONA, path={"alert_id": aid})
    assert call(s, "GET /alerts/{alert_id}/photo", FIONA, path={"alert_id": aid})[0] == 403


def test_declined_job_passes_to_next_volunteer_and_unknown_place_alerts_everyone(env):
    m, fake, sent, clock = env
    s = m["search_alerts"]
    call(s, "POST /duty", FIONA, {"location": "H-bus"})
    call(s, "POST /duty", FARHAN, {"location": "T5"})          # neighbouring zone
    [aid] = report_bablu(m)["search_alerts"]
    s.tick_handler({"alert_id": aid}, None)
    # Fiona is at the bus stand; nobody else in T4, so the police booth goes to Farhan next door
    assert {j["hotspot"]: j["status"] for j in call(s, "GET /search", FARHAN)[1]["jobs"]} == {"H-police-4": "offered"}
    # he could not have seen who to look for in T5, so the alert now reaches T5
    assert [a["alert_id"] for a in call(s, "GET /search", FARHAN)[1]["alerts"]] == [aid]

    # Fiona declines: Farhan already has a job, so the bus stand is uncovered -> control room
    hb = {"alert_id": aid, "hotspot": "H-bus"}
    assert call(s, "POST /alerts/{alert_id}/jobs/{hotspot}", FIONA, {"action": "decline"}, hb)[0] == 200
    assert any(c == "-100cr" and "Bus stand" in t for c, t in sent)
    assert call(s, "GET /search", FIONA)[1]["jobs"] == []

    # Farhan declines the police booth: it passes straight to Fiona, who is free now
    pb = {"alert_id": aid, "hotspot": "H-police-4"}
    assert call(s, "POST /alerts/{alert_id}/jobs/{hotspot}", FARHAN, {"action": "decline"}, pb)[0] == 200
    assert {j["hotspot"]: j["status"] for j in call(s, "GET /search", FIONA)[1]["jobs"]} == {"H-police-4": "offered"}

    # an offer nobody answers expires and moves on at the next tick
    clock.t += search.PROD.offer
    s.tick_handler({"alert_id": aid}, None)
    assert call(s, "GET /search", FIONA)[1]["jobs"] == []

    call(s, "POST /duty", FAR, {"location": "T1"})
    code, r = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "reactive", "anchor_contact": "9000000099",
        "members": [{"name": "Kamala", "age": 68, "status": "missing"}]})
    [unknown] = r["search_alerts"]
    assert unknown in [a["alert_id"] for a in call(s, "GET /search", FAR)[1]["alerts"]]


def test_alert_ends_when_reunited_and_times_out(env):
    m, fake, sent, clock = env
    s = m["search_alerts"]
    call(s, "POST /duty", FIONA, {"location": "T4"})
    r = report_bablu(m)
    [aid] = r["search_alerts"]
    cid = r["cluster_id"]
    pid = next(n["person_id"] for n in r["nodes"] if n["name"] == "Bablu Das")
    for st in (db.FOUND_UNVERIFIED, db.HANDOVER_PENDING, db.REUNITED):
        s.repo.set_node_status(cid, pid, st)
    assert s.tick_handler({"alert_id": aid}, None) == {"done": True}
    assert call(s, "GET /alerts/desk", ALICE)[1]["alerts"] == []

    code, r = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "reactive", "anchor_contact": "9000000055",
        "members": [{"name": "Ramu", "age": 40, "status": "missing", "last_seen_zone": "T2"}]})
    [aid2] = r["search_alerts"]
    clock.t += search.PROD.max_age
    assert s.tick_handler({"alert_id": aid2}, None) == {"done": True}
    assert any("follow up with police" in t for _, t in sent)


def test_coverage_counts_volunteers_per_hotspot(env):
    m, fake, sent, clock = env
    s = m["search_alerts"]
    call(s, "POST /duty", FIONA, {"location": "H-bus"})
    call(s, "POST /duty", FAR, {"location": "T1"})
    assert call(s, "GET /coverage", FIONA)[0] == 403
    places = {p["id"]: p["on_duty"] for p in call(s, "GET /coverage", ADMIN)[1]["places"]}
    assert places["H-bus"] == 1 and places["T1"] == 1 and places["H-ghat"] == 0
    call(s, "POST /duty", FIONA, {"location": None})
    places = {p["id"]: p["on_duty"] for p in call(s, "GET /coverage", ALICE)[1]["places"]}
    assert places["H-bus"] == 0


def test_restart_escalated_handover_minor_needs_two(env):
    m, fake, sent, clock = env
    code, r = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "preventive", "anchor_contact": "9000000077",
        "members": [{"name": "Munni", "age": 9, "status": "safe", "with_band": True}]})
    token = r["nodes"][0]["qr_token"]
    code, scan = call(m["qr_scan"], "POST /scan", FIONA, {"qr_token": token})
    pair = scan["pair_id"]
    pp = {"pair_id": pair}
    call(m["verify_pair"], "POST /pairs/{pair_id}/decision", ALICE, {"decision": "same"}, pp)
    call(m["verify_pair"], "POST /pairs/{pair_id}/decision", ARJUN, {"decision": "same"}, pp)
    m["sfn_handover"].handler({"action": "escalate", "pair_id": pair}, None)

    q = call(m["verify_pair"], "GET /queue", ALICE)[1]["items"]
    assert [i["status"] for i in q if i["type"] == "PAIR"] == ["escalated"]     # stays on the desk
    started = len(fake.started)
    code, r1 = call(m["verify_pair"], "POST /pairs/{pair_id}/restart", ALICE, path=pp)
    assert code == 200 and r1["status"] == "escalated" and "second volunteer" in r1["needs"]
    assert call(m["verify_pair"], "POST /pairs/{pair_id}/restart", ALICE, path=pp)[0] in (403, 409)
    assert call(m["verify_pair"], "POST /pairs/{pair_id}/restart", BINA, path=pp)[0] == 403
    code, r2 = call(m["verify_pair"], "POST /pairs/{pair_id}/restart", ARJUN, path=pp)
    assert code == 200 and r2 == {"status": "handover_pending", "restarts": 1}
    assert len(fake.started) == started + 1 and fake.started[-1]["name"] == f"{pair}-r1"


def test_search_state_machine_definition():
    from pathlib import Path
    raw = (Path(__file__).resolve().parent.parent / "backend/statemachines/search_alert.asl.json").read_text()
    d = json.loads(raw.replace("${SearchTickFunctionArn}", "arn:aws:lambda:ap-south-1:123456789012:function:t")
                      .replace("${AlertTickSeconds}", "15"))
    assert d["States"]["Wait"]["Seconds"] == 15
    assert d["States"]["Tick"]["Retry"][0]["MaxAttempts"] <= 2
    assert d["States"]["Done?"]["Choices"][0]["Next"] == "Finished"


def test_frontend_zones_copy_matches():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert (root / "frontend/src/data/zones.json").read_text() == (root / "backend/data/zones.json").read_text(), \
        "run scripts/sync_policies.py"
    assert (root / "frontend/src/data/walkways.json").read_text() == (root / "backend/data/walkways.json").read_text(), \
        "run scripts/sync_policies.py"
