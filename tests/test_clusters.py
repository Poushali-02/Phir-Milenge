"""Clusters: opaque QR GSI, partial vs full resolution, duplicate prevention."""
import os

import boto3
import pytest
from moto import mock_aws

from shared import db
from shared.db import NewMember


@pytest.fixture
def repo():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="ap-south-1")
        db.create_table(os.environ["TABLE_NAME"], ddb)
        yield db.Repo(dynamodb=ddb)


def preventive(repo, phone="+91 98300 12345"):
    return repo.create_cluster(
        desk_id="desk-A", mode="preventive", anchor_contact=phone, created_by="alice",
        members=[
            NewMember("Rajesh", 42, status=db.SAFE),
            NewMember("Dadu", 74, marks="white shawl, cane", status=db.SAFE, with_band=True),
            NewMember("Dida", 69, status=db.SAFE, with_band=True),
        ],
    )


def reactive(repo, phone="+91 70000 00905"):
    return repo.create_cluster(
        desk_id="desk-A", mode="reactive", anchor_contact=phone, created_by="alice",
        members=[NewMember("Rajesh", 42, status=db.SAFE),
                 NewMember("Dadu", 74, district="Paschim Medinipur"),
                 NewMember("Dida", 69, district="Paschim Medinipur")],
    )


def by_name(cluster, name):
    return next(n for n in cluster["nodes"] if n["name"] == name)


# ---------------------------------------------------------------- derivation (pure)


@pytest.mark.parametrize("statuses,expected", [
    (["safe", "safe"], "REGISTERED"),
    (["safe", "missing"], "OPEN"),
    (["safe", "reunited", "missing"], "PARTIALLY_RESOLVED"),
    (["reunited", "handover_pending"], "PARTIALLY_RESOLVED"),
    (["safe", "reunited", "reunited"], "RESOLVED"),
    (["found_unverified"], "OPEN"),
])
def test_derive_cluster_status(statuses, expected):
    assert db.derive_cluster_status(statuses) == expected


# ---------------------------------------------------------------- opaque QR


def test_qr_tokens_are_opaque_and_resolve_via_gsi(repo):
    c = preventive(repo)
    cid = c["cluster_id"]
    banded = [n for n in c["nodes"] if "qr_token" in n]
    assert len(banded) == 2
    for n in banded:
        tok = n["qr_token"]
        assert tok.startswith("QR-")
        assert cid not in tok and "CLUSTER" not in tok
        hit = repo.resolve_qr(tok)
        assert hit["cluster_id"] == cid and hit["person_id"] == n["person_id"]


def test_unknown_qr_fails_closed(repo):
    preventive(repo)
    assert repo.resolve_qr("QR-00000000-0000-0000-0000-000000000000") is None
    assert repo.resolve_qr("CLUSTER-101") is None


def test_qr_fast_path_from_safe_to_handover(repo):
    c = preventive(repo)
    cid = c["cluster_id"]
    dadu = by_name(c, "Dadu")
    hit = repo.resolve_qr(dadu["qr_token"])
    repo.set_node_status(cid, hit["person_id"], db.HANDOVER_PENDING)
    assert repo.get_cluster_meta(cid)["status"] == "OPEN"


# ---------------------------------------------------------------- partial vs full


def test_reuniting_one_member_keeps_cluster_and_alerts_open(repo):
    c = reactive(repo)
    cid = c["cluster_id"]
    dadu, dida = by_name(c, "Dadu"), by_name(c, "Dida")
    assert repo.get_cluster_meta(cid)["status"] == "OPEN"

    repo.set_node_status(cid, dadu["person_id"], db.FOUND_UNVERIFIED)
    repo.set_node_status(cid, dadu["person_id"], db.HANDOVER_PENDING)
    repo.set_node_status(cid, dadu["person_id"], db.REUNITED)

    meta = repo.get_cluster_meta(cid)
    assert meta["status"] == "PARTIALLY_RESOLVED"
    assert meta["alerts_subscribed"] is True
    assert [m["person_id"] for m in repo.list_missing()] == [dida["person_id"]]

    repo.set_node_status(cid, dida["person_id"], db.HANDOVER_PENDING)
    repo.set_node_status(cid, dida["person_id"], db.REUNITED)
    meta = repo.get_cluster_meta(cid)
    assert meta["status"] == "RESOLVED"
    assert meta["alerts_subscribed"] is False
    assert repo.list_missing() == []


def test_rejected_match_returns_node_to_missing_index(repo):
    c = reactive(repo)
    cid, pid = c["cluster_id"], by_name(c, "Dadu")["person_id"]
    repo.set_node_status(cid, pid, db.FOUND_UNVERIFIED)
    assert pid not in [m["person_id"] for m in repo.list_missing()]
    repo.set_node_status(cid, pid, db.MISSING)
    assert pid in [m["person_id"] for m in repo.list_missing()]


@pytest.mark.parametrize("path", [
    [db.REUNITED],                                    # missing -> reunited skips the handover
    [db.HANDOVER_PENDING, db.REUNITED, db.MISSING],   # reunited is terminal
])
def test_illegal_transitions_refused(repo, path):
    c = reactive(repo)
    cid, pid = c["cluster_id"], by_name(c, "Dadu")["person_id"]
    with pytest.raises(db.TransitionError):
        for s in path:
            repo.set_node_status(cid, pid, s)


# ---------------------------------------------------------------- duplicates


def test_same_anchor_twice_joins_existing_cluster(repo):
    first = reactive(repo, phone="+91 70000 00905")
    again = repo.create_cluster(
        desk_id="desk-B", mode="reactive", anchor_contact="7000000905", created_by="bina",
        members=[NewMember("Chhotu", 11)],
    )
    assert again["deduplicated"] is True
    assert again["cluster_id"] == first["cluster_id"]
    names = sorted(n["name"] for n in repo.get_cluster(first["cluster_id"])["nodes"])
    assert names == ["Chhotu", "Dadu", "Dida", "Rajesh"]


def test_resolved_family_gets_a_new_ticket_next_time(repo):
    c = repo.create_cluster("desk-A", "reactive", "9999988888", [NewMember("Kaka", 50)], "alice")
    pid = c["nodes"][0]["person_id"]
    repo.set_node_status(c["cluster_id"], pid, db.HANDOVER_PENDING)
    repo.set_node_status(c["cluster_id"], pid, db.REUNITED)
    again = repo.create_cluster("desk-A", "reactive", "9999988888", [NewMember("Kaka", 50)], "alice")
    assert again["deduplicated"] is False
    assert again["cluster_id"] != c["cluster_id"]


def test_two_found_members_resolve_inside_one_cluster(repo):
    """Dadu found at camp 1, Dida at camp 2: one family thread, no duplicate tickets."""
    c = reactive(repo)
    cid = c["cluster_id"]
    for name in ("Dadu", "Dida"):
        pid = by_name(c, name)["person_id"]
        repo.create_pair("desk-A", (cid, pid), ("CLUSTER-FOUND", f"F-{name}"), "rekognition", 97.1)
    assert len(repo.desk_queue("desk-A")) == 2
    clusters = {item["PK"] for item in repo.table.scan()["Items"] if item.get("type") == "CLUSTER"}
    assert clusters == {f"CLUSTER#{cid}"}


# ---------------------------------------------------------------- pairs & approvals


def test_same_volunteer_cannot_approve_twice_in_db(repo):
    p = repo.create_pair("desk-A", ("C", "a"), ("F", "b"), "qr", None)
    repo.add_approval(p["pair_id"], "alice")
    with pytest.raises(Exception):
        repo.add_approval(p["pair_id"], "alice")
    assert repo.add_approval(p["pair_id"], "arjun")["approvers"] == ["alice", "arjun"]


def test_pair_leaves_queue_when_decided(repo):
    p = repo.create_pair("desk-A", ("C", "a"), ("F", "b"), "qr", None)
    repo.set_pair_status(p["pair_id"], "pending_review", "rejected", decided_by="alice")
    assert repo.desk_queue("desk-A") == []


def test_pair_stays_in_queue_until_pickup_confirmed(repo):
    p = repo.create_pair("desk-A", ("C", "a"), ("F", "b"), "qr", None)
    repo.set_pair_status(p["pair_id"], "pending_review", "handover_pending")
    assert [i["status"] for i in repo.desk_queue("desk-A")] == ["handover_pending"]
    repo.set_pair_status(p["pair_id"], "handover_pending", "reunited")
    assert repo.desk_queue("desk-A") == []


def test_public_counts_have_no_names(repo):
    c = reactive(repo)
    counts = repo.counts()
    assert counts == {"reported": 2, "matched": 0, "reunited": 0, "waiting": 2}
    assert all(isinstance(v, int) for v in counts.values())
    assert c["status_link_token"] and repo.cluster_for_status_link(c["status_link_token"]) == c["cluster_id"]
