"""End-to-end through the real Lambda handlers (moto for AWS, Step Functions stubbed)."""
import importlib
import json
import os
import re
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from shared import db

ROOT = Path(__file__).resolve().parent.parent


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


class FakeSfn:
    def __init__(self):
        self.started, self.success, self.failure = [], [], []

    def start_execution(self, **kw):
        self.started.append(json.loads(kw["input"]))

    def send_task_success(self, **kw):
        self.success.append(kw)

    def send_task_failure(self, **kw):
        self.failure.append(kw)


@pytest.fixture
def env():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="ap-south-1")
        db.create_table(os.environ["TABLE_NAME"], ddb)
        mods = {n: importlib.reload(importlib.import_module(f"handlers.{n}"))
                for n in ("cluster_intake", "qr_scan", "verify_pair", "sfn_handover", "public_api")}
        fake = FakeSfn()
        mods["verify_pair"].sfn = fake
        import shared.handover as ho
        ho.sfn = fake
        yield mods, fake


def test_full_flow_minor_with_qr_band(env):
    m, sfn = env
    # Desk A registers a family preventively; Munni (9) gets a band.
    s, c = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "preventive", "anchor_contact": "+91 98300 11111",
        "members": [{"name": "Rajesh", "age": 40, "status": "safe"},
                    {"name": "Munni", "age": 9, "status": "safe", "with_band": True}]})
    assert s == 201, c
    cid = c["cluster_id"]
    token = next(n["qr_token"] for n in c["nodes"] if n["name"] == "Munni")
    assert cid not in token

    # Desk isolation through the handler.
    assert call(m["cluster_intake"], "GET /clusters/{cluster_id}", BINA, path={"cluster_id": cid})[0] == 403
    assert call(m["cluster_intake"], "GET /clusters/{cluster_id}", ALICE, path={"cluster_id": cid})[0] == 200

    # Field volunteer scans Munni's band.
    s, scan = call(m["qr_scan"], "POST /qr/scan", FIONA, {"qr_token": token})
    assert s == 200, scan
    pair_id = scan["pair_id"]
    assert call(m["qr_scan"], "POST /qr/scan", FIONA, {"qr_token": "CLUSTER-101"})[0] == 400

    # Queue shows the pair to desk A only.
    _, q = call(m["verify_pair"], "GET /queue", ALICE)
    assert [i["pair_id"] for i in q["items"]] == [pair_id]
    _, qb = call(m["verify_pair"], "GET /queue", BINA)
    assert qb["items"] == []

    # Minor: one approval is not enough, same volunteer twice is refused.
    route = "POST /pairs/{pair_id}/decision"
    s, d = call(m["verify_pair"], route, ALICE, {"decision": "same"}, {"pair_id": pair_id})
    assert s == 200 and d["status"] == "pending_review" and sfn.started == []
    assert call(m["verify_pair"], route, ALICE, {"decision": "same"}, {"pair_id": pair_id})[0] == 403
    s, d = call(m["verify_pair"], route, ARJUN, {"decision": "same"}, {"pair_id": pair_id})
    assert d["status"] == "handover_pending" and sfn.started == [{"pair_id": pair_id}]

    # Step Functions "notify" step: store token + code hash. Capture the code from the message.
    sent = []
    m["sfn_handover"].notify.family_update = lambda repo, c, text, **k: sent.append(text)
    m["sfn_handover"].handler({"action": "notify", "pair_id": pair_id, "task_token": "tok-1"}, None)
    code = re.search(r"(\d{4})$", sent[-1]).group(1)

    confirm = "POST /pairs/{pair_id}/confirm"
    wrong = f"{(int(code) + 1) % 10000:04d}"
    s, r = call(m["verify_pair"], confirm, ALICE, {"code": wrong}, {"pair_id": pair_id})
    assert s == 409 and "2 tries left" in r["reason"]
    assert call(m["verify_pair"], confirm, BINA, {"code": code}, {"pair_id": pair_id})[0] == 403
    s, r = call(m["verify_pair"], confirm, ALICE, {"code": code}, {"pair_id": pair_id})
    assert s == 200 and sfn.success[0]["taskToken"] == "tok-1"

    # State machine "reunite" step.
    out = m["sfn_handover"].handler({"action": "reunite", "pair_id": pair_id}, None)
    assert out["cluster_status"] == "RESOLVED"

    r = m["public_api"].handler({"routeKey": "GET /public/counts"}, None)
    counts = json.loads(r["body"])
    assert r["statusCode"] == 200 and counts["reunited"] == 1 and "name" not in json.dumps(counts)


def test_wrong_codes_lock_and_escalate(env):
    m, sfn = env
    _, c = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "reactive", "anchor_contact": "9000000001",
        "members": [{"name": "Kaka", "age": 50, "with_band": True}]})
    _, scan = call(m["qr_scan"], "POST /qr/scan", FIONA, {"qr_token": c["nodes"][0]["qr_token"]})
    pid = scan["pair_id"]
    call(m["verify_pair"], "POST /pairs/{pair_id}/decision", ALICE, {"decision": "same"}, {"pair_id": pid})
    assert sfn.started  # adult: one approval
    m["sfn_handover"].notify.family_update = lambda *a, **k: None
    m["sfn_handover"].handler({"action": "notify", "pair_id": pid, "task_token": "tok-2"}, None)
    for _ in range(3):
        call(m["verify_pair"], "POST /pairs/{pair_id}/confirm", ALICE, {"code": "abcd"}, {"pair_id": pid})
    # "abcd" is not 4 digits: still counted as wrong
    assert sfn.failure and sfn.failure[0]["error"] == "CodeLocked"
    assert sfn.success == []


def test_context_requires_active_pair_via_handler(env):
    m, _ = env
    _, c = call(m["cluster_intake"], "POST /clusters", ALICE, {
        "mode": "reactive", "anchor_contact": "9000000002",
        "members": [{"name": "Dadu", "age": 74, "with_band": True}, {"name": "Dida", "age": 69}]})
    tok = next(n["qr_token"] for n in c["nodes"] if n["name"] == "Dadu")
    # Desk B scans Dadu: pair lands at desk B, which may now see Dadu's family (owned by A).
    _, scan = call(m["qr_scan"], "POST /qr/scan", ("bob", "desk-B", "field"), {"qr_token": tok})
    route = "GET /pairs/{pair_id}/context"
    s, ctx = call(m["verify_pair"], route, BINA, path={"pair_id": scan["pair_id"]})
    assert s == 200 and sorted(x["name"] for x in ctx["members"]) == ["Dadu", "Dida"]
    assert call(m["verify_pair"], route, ALICE, path={"pair_id": scan["pair_id"]})[0] == 403
    assert call(m["cluster_intake"], "GET /clusters/{cluster_id}", BINA,
                path={"cluster_id": c["cluster_id"]})[0] == 403


def test_state_machine_definition_after_substitution():
    raw = (ROOT / "backend/statemachines/handover.asl.json").read_text(encoding="utf-8")
    for demo, secs in (("true", 30), ("false", 1800)):
        txt = raw.replace("${HandoverFunctionArn}", "arn:aws:lambda:ap-south-1:123456789012:function:x")
        txt = txt.replace("${HandoverTimeoutSeconds}", str(secs))
        asl = json.loads(txt)
        assert asl["States"]["NotifyFamily"]["TimeoutSeconds"] == secs
        for st in asl["States"].values():
            for r in st.get("Retry", []):
                assert r["MaxAttempts"] <= 2
