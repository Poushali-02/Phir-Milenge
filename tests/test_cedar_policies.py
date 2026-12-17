"""ALLOW/DENY matrix for the privacy and safety invariants.

World: two camps / desks.
  Desk A (camp 1): volunteers alice (desk), arjun (desk), fiona (field)
  Desk B (camp 2): volunteer bina (desk)
  admin: ravi (control room, desk A)
  CLUSTER-905 owned by desk A: Dadu (72, consent), Dida (68, no consent yet), Munni (9)
  CLUSTER-777 owned by desk B: Kaka (50)
  Found nodes recorded at camps: F-dadu (est. 70), F-munni (est. 8), F-unknown (age unknown)
"""
import pytest

from shared import authz as az

V = lambda vid: az.uid("Volunteer", vid)  # noqa: E731


def world(pairs=()):
    ents = [
        az.camp("camp-1"),
        az.camp("camp-2"),
        az.desk("desk-A", "camp-1"),
        az.desk("desk-B", "camp-2"),
        az.volunteer("alice", "desk-A", "desk"),
        az.volunteer("arjun", "desk-A", "desk"),
        az.volunteer("fiona", "desk-A", "field"),
        az.volunteer("bina", "desk-B", "desk"),
        az.volunteer("ravi", "desk-A", "admin"),
        az.cluster("CLUSTER-905", "desk-A"),
        az.cluster("CLUSTER-777", "desk-B"),
        az.cluster("CLUSTER-FOUND", "desk-B"),
        az.node("dadu", "CLUSTER-905", 72, True),
        az.node("dida", "CLUSTER-905", 68, False),
        az.node("munni", "CLUSTER-905", 9, True),
        az.node("kaka", "CLUSTER-777", 50, True),
        az.node("F-dadu", "CLUSTER-FOUND", 70, True),
        az.node("F-munni", "CLUSTER-FOUND", 8, True),
        az.node("F-unknown", "CLUSTER-FOUND", None, True),
        az.singleton("FaceCollection", "missing"),
        az.singleton("QrBand", "QR-1f0c"),
        az.singleton("AuditLog", "main"),
    ]
    return ents + list(pairs)


def pair(pid="P1", desk="desk-A", missing="dadu", found="F-dadu", status="pending_review", approvers=()):
    return az.candidate_pair(pid, desk, missing, found, status, list(approvers))


def check(principal, action, resource, pairs=(), context=None):
    d = az.authorize(V(principal), action, resource, world(pairs), context)
    assert not d.errors, d.errors
    return d.allowed


def test_policies_validate_against_schema():
    result = az.validate()
    assert result.validation_passed, result.errors


# ---------------------------------------------------------------- zero browsing


@pytest.mark.parametrize("who", ["alice", "bina", "fiona", "ravi"])
def test_nobody_can_browse_faces(who):
    assert not check(who, "BrowseFaces", az.uid("FaceCollection", "missing"))


# ---------------------------------------------------------------- desk isolation


def test_desk_reads_own_cluster():
    assert check("alice", "ReadCluster", az.uid("Cluster", "CLUSTER-905"))


def test_desk_a_cannot_read_desk_b_cluster():
    """The live 'Cedar Deny Test' button on the Privacy Inspector runs this."""
    assert not check("alice", "ReadCluster", az.uid("Cluster", "CLUSTER-777"))
    assert not check("bina", "ReadCluster", az.uid("Cluster", "CLUSTER-905"))


def test_create_cluster_only_at_own_desk_and_only_desk_role():
    assert check("alice", "CreateCluster", az.uid("Desk", "desk-A"))
    assert not check("alice", "CreateCluster", az.uid("Desk", "desk-B"))
    assert not check("fiona", "CreateCluster", az.uid("Desk", "desk-A"))


# ---------------------------------------------------------------- QR


@pytest.mark.parametrize("who,allowed", [("fiona", True), ("alice", True), ("ravi", False)])
def test_qr_scan_roles(who, allowed):
    assert check(who, "ScanQr", az.uid("QrBand", "QR-1f0c")) is allowed


# ---------------------------------------------------------------- consent


def test_index_face_with_consent():
    assert check("fiona", "IndexFace", az.uid("Node", "dadu"))


def test_index_face_without_consent_is_denied():
    assert not check("fiona", "IndexFace", az.uid("Node", "dida"))
    assert not check("alice", "IndexFace", az.uid("Node", "dida"))


# ---------------------------------------------------------------- candidate pairs


def test_pair_visible_only_to_its_desk():
    p = pair()
    assert check("alice", "ViewCandidatePair", az.uid("CandidatePair", "P1"), [p])
    assert not check("bina", "ViewCandidatePair", az.uid("CandidatePair", "P1"), [p])
    assert not check("fiona", "ViewCandidatePair", az.uid("CandidatePair", "P1"), [p])


def test_same_volunteer_cannot_approve_twice():
    p = pair(approvers=["alice"])
    assert not check("alice", "ApprovePair", az.uid("CandidatePair", "P1"), [p])
    assert check("arjun", "ApprovePair", az.uid("CandidatePair", "P1"), [p])


def test_other_desk_cannot_approve():
    assert not check("bina", "ApprovePair", az.uid("CandidatePair", "P1"), [pair()])


def test_adult_handover_after_one_approval():
    assert not check("alice", "StartHandover", az.uid("CandidatePair", "P1"), [pair()])
    assert check("alice", "StartHandover", az.uid("CandidatePair", "P1"), [pair(approvers=["alice"])])


def test_minor_needs_two_distinct_approvals():
    rid = az.uid("CandidatePair", "P2")
    one = pair("P2", missing="munni", found="F-munni", approvers=["alice"])
    assert not check("alice", "StartHandover", rid, [one])
    same_twice = pair("P2", missing="munni", found="F-munni", approvers=["alice", "alice"])
    assert not check("alice", "StartHandover", rid, [same_twice])
    two = pair("P2", missing="munni", found="F-munni", approvers=["alice", "arjun"])
    assert check("arjun", "StartHandover", rid, [two])


def test_found_side_minor_also_counts():
    """Missing record says adult, but the found person looks 8: still two approvals."""
    rid = az.uid("CandidatePair", "P3")
    assert not check("alice", "StartHandover", rid, [pair("P3", found="F-munni", approvers=["alice"])])


def test_unknown_age_is_treated_as_minor():
    rid = az.uid("CandidatePair", "P4")
    assert not check("alice", "StartHandover", rid, [pair("P4", found="F-unknown", approvers=["alice"])])
    assert check("alice", "StartHandover", rid, [pair("P4", found="F-unknown", approvers=["alice", "arjun"])])


def test_rejected_pair_cannot_start_handover():
    p = pair(status="rejected", approvers=["alice", "arjun"])
    assert not check("alice", "StartHandover", az.uid("CandidatePair", "P1"), [p])


def test_confirm_handover_only_when_pending_handover():
    rid = az.uid("CandidatePair", "P1")
    assert not check("alice", "ConfirmHandover", rid, [pair(approvers=["alice"])])
    assert check("alice", "ConfirmHandover", rid, [pair(status="handover_pending", approvers=["alice"])])
    assert not check("bina", "ConfirmHandover", rid, [pair(status="handover_pending", approvers=["alice"])])


# ---------------------------------------------------------------- ViewClusterContext


def ctx(pid):
    return {"active_pair": az.ref("CandidatePair", pid)}


def test_view_cluster_context_requires_active_pair():
    assert not check("alice", "ViewClusterContext", az.uid("Cluster", "CLUSTER-905"))


def test_view_cluster_context_with_pair_on_that_family():
    p = pair()
    assert check("alice", "ViewClusterContext", az.uid("Cluster", "CLUSTER-905"), [p], ctx("P1"))


def test_cross_desk_family_visible_through_scoped_pair():
    """Kaka's family is owned by desk B, but a pair at desk A involving Kaka lets desk A see it."""
    p = pair("P5", missing="kaka")
    assert not check("alice", "ReadCluster", az.uid("Cluster", "CLUSTER-777"))
    assert check("alice", "ViewClusterContext", az.uid("Cluster", "CLUSTER-777"), [p], ctx("P5"))


def test_pair_does_not_unlock_unrelated_cluster():
    p = pair()  # dadu (905)
    assert not check("alice", "ViewClusterContext", az.uid("Cluster", "CLUSTER-777"), [p], ctx("P1"))


def test_another_desks_pair_does_not_unlock():
    p = pair(desk="desk-B")
    assert not check("alice", "ViewClusterContext", az.uid("Cluster", "CLUSTER-905"), [p], ctx("P1"))


def test_closed_pair_does_not_unlock():
    p = pair(status="reunited", approvers=["alice"])
    assert not check("alice", "ViewClusterContext", az.uid("Cluster", "CLUSTER-905"), [p], ctx("P1"))


# ---------------------------------------------------------------- audit


@pytest.mark.parametrize("who,allowed", [("alice", True), ("ravi", True), ("fiona", False)])
def test_audit_visibility(who, allowed):
    assert check(who, "ViewAudit", az.uid("AuditLog", "main")) is allowed


def test_bundled_policy_copy_matches_canonical():
    """backend/policies is what Lambda runs; run scripts/sync_policies.py if this fails."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for name in ("schema.cedarschema", "rules.cedar"):
        assert (root / "backend/policies" / name).read_bytes() == (root / "policies" / name).read_bytes(), name
