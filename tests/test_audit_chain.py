"""Hash-chain tamper detection, in memory and through DynamoDB (moto)."""
import os

import boto3
import pytest
from moto import mock_aws

from shared import audit, db, pickup


def chain(n=5):
    out, prev = [], audit.GENESIS
    for i in range(n):
        e = audit.build_entry(i, prev, f"vol-{i}", "ApprovePair", f"PAIR-{i}", {"score": 97.5, "n": i})
        out.append(e)
        prev = e["hash"]
    return out


def test_clean_chain_verifies():
    assert audit.verify_chain(chain()).ok


def test_edited_entry_detected():
    c = chain()
    c[2]["actor"] = "intruder"
    r = audit.verify_chain(c)
    assert not r.ok and r.first_bad_seq == 2


def test_edited_detail_detected():
    c = chain()
    c[1]["detail"]["n"] = 99
    assert not audit.verify_chain(c).ok


def test_rehashed_entry_breaks_the_next_link():
    """An attacker who recomputes the hash of the entry they edited still breaks the next one."""
    c = chain()
    c[2]["target"] = "PAIR-forged"
    body = {k: c[2][k] for k in ("seq", "ts", "actor", "action", "target", "detail")}
    c[2]["hash"] = audit.entry_hash(c[2]["prev_hash"], body)
    r = audit.verify_chain(c)
    assert not r.ok and r.first_bad_seq == 3


def test_deleted_entry_detected():
    c = chain()
    del c[2]
    assert not audit.verify_chain(c).ok


def test_reordered_entries_detected():
    c = chain()
    c[1]["seq"], c[2]["seq"] = c[2]["seq"], c[1]["seq"]
    assert not audit.verify_chain(c).ok


@pytest.fixture
def table():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="ap-south-1")
        yield db.create_table(os.environ["TABLE_NAME"], ddb)


def test_dynamodb_round_trip_verifies_and_detects(table):
    log = audit.AuditLog(table)
    log.append("alice", "RecordConsent", "P-1", {"clip": "s3://x", "score": 91.25})
    log.append("alice", "ApprovePair", "PAIR-1")
    log.append("arjun", "ApprovePair", "PAIR-1", {"minor": True})
    assert log.verify().ok and log.verify().length == 3

    table.update_item(Key={"PK": "AUDIT#main", "SK": "SEQ#000000001"},
                      UpdateExpression="SET actor = :a", ExpressionAttributeValues={":a": "mallory"})
    r = log.verify()
    assert not r.ok and r.first_bad_seq == 1


# ---------------------------------------------------------------- pickup codes


def test_pickup_code_hash_and_check():
    assert len(pickup.new_code()) == 4 and pickup.new_code().isdigit()
    code = "0690"  # fixed: a random code can show up inside a hex digest by chance
    h = pickup.hash_code("PAIR-1", code)
    assert code not in h
    assert pickup.check_code("PAIR-1", code, h)
    assert not pickup.check_code("PAIR-2", code, h)          # salted by pair
    assert not pickup.check_code("PAIR-1", "12345", h)
    wrong = f"{(int(code) + 1) % 10000:04d}"
    assert not pickup.check_code("PAIR-1", wrong, h)
