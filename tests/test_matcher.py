"""rapidfuzz district matcher, 90 s repeat voting, fail-closed behaviour."""
import json

import pytest

from shared import ishaara, matcher
from shared.ishaara import VoteWindow


# ---------------------------------------------------------------- data


def test_district_counts_match_census():
    data = json.loads(matcher.DATA.read_text(encoding="utf-8"))
    counts = {s: len(d) for s, d in data["states"].items()}
    assert counts == {"West Bengal": 23, "Jharkhand": 24, "Odisha": 30, "Bihar": 38, "Uttar Pradesh": 75}


# ---------------------------------------------------------------- transliteration


@pytest.mark.parametrize("src,expected", [
    ("मेदिनीपुर", "medinipur"),
    ("রমেশ", "ramesh"),
    ("বাঁকুড়া", "bankura"),
    ("कैंप नंबर ३", "kainp nanbar 3"),
    ("Kolkata", "kolkata"),
])
def test_normalise(src, expected):
    assert matcher.normalise(src) == expected


# ---------------------------------------------------------------- districts


@pytest.mark.parametrize("heard,district", [
    ("मेदिनीपुर", "Paschim Medinipur"),
    ("Midnapore", "Paschim Medinipur"),
    ("from bankura district", "Bankura"),
    ("বাঁকুড়া", "Bankura"),
    ("Allahabad se aaye hain", "Prayagraj"),
    ("गया", "Gaya"),
    ("muzzafarpur", "Muzaffarpur"),          # common misspelling
    ("Sagar Island", "South 24 Parganas"),
])
def test_district_found(heard, district):
    hits = matcher.match_district(heard)
    assert hits and hits[0].district == district and hits[0].confident


@pytest.mark.parametrize("noise", [
    "kripya dhyan dein, mela mein bheed hai",
    "please come to the gate now",
    "aap log line mein rahiye",
])
def test_no_district_in_ordinary_speech(noise):
    assert [h for h in matcher.match_district(noise) if h.confident] == []


def test_short_names_need_exact_match():
    assert not any(h.district == "Mau" for h in matcher.match_district("maa ke saath"))
    assert matcher.match_district("mau")[0].district == "Mau"


def test_age_and_camp():
    t = "पश्चिम मेदिनीपुर के रमेश मंडल, उम्र ७० साल, कैंप नंबर ३ पर आएं"
    assert matcher.ages_heard(t) == [70]
    assert matcher.camp_heard(t) == 3


# ---------------------------------------------------------------- voting

MISSING = [
    {"cluster_id": "CLUSTER-905", "person_id": "dadu", "name": "Ramesh Mondal",
     "district": "Paschim Medinipur", "age": 72},
    {"cluster_id": "CLUSTER-905", "person_id": "dida", "name": "Kamala Mondal",
     "district": "Paschim Medinipur", "age": 68},
    {"cluster_id": "CLUSTER-777", "person_id": "kaka", "name": "Suresh Yadav",
     "district": "Gaya", "age": 50},
]
GOOD = "पश्चिम मेदिनीपुर के रमेश मंडल, उम्र ७० साल, कैंप नंबर ३ पर आ जाइए"
GARBLED = "पश्चिम ... के र... मं..., कैंप ... आ जाइए"


def kinds(ds):
    return [d.kind for d in ds]


def test_single_hearing_is_only_possible():
    w = VoteWindow()
    ds = w.add("T4", 0, GOOD, MISSING)
    assert kinds(ds) == ["possible"]
    assert ds[0].person_id is None and ds[0].cluster_id is None  # no name leaks to the notice
    assert ds[0].message == "Possible announcement near Tower T4 — check with desk"


def test_two_repeats_inside_window_confirm():
    w = VoteWindow()
    w.add("T4", 0, GOOD, MISSING)
    ds = w.add("T4", 40, GOOD, MISSING)
    assert kinds(ds) == ["confirmed"]
    assert ds[0].person_id == "dadu" and ds[0].cluster_id == "CLUSTER-905" and ds[0].camp == 3


def test_garbled_repeat_does_not_fire_or_break():
    w = VoteWindow()
    assert kinds(w.add("T4", 0, GOOD, MISSING)) == ["possible"]
    assert w.add("T4", 30, GARBLED, MISSING) == []
    assert kinds(w.add("T4", 60, GOOD, MISSING)) == ["confirmed"]


def test_repeats_outside_90s_do_not_combine():
    w = VoteWindow()
    w.add("T4", 0, GOOD, MISSING)
    ds = w.add("T4", 95, GOOD, MISSING)
    assert "confirmed" not in kinds(ds)


def test_votes_from_different_towers_do_not_combine():
    w = VoteWindow()
    w.add("T4", 0, GOOD, MISSING)
    assert "confirmed" not in kinds(w.add("T7", 10, GOOD, MISSING))


def test_confirmation_fires_once():
    w = VoteWindow()
    w.add("T4", 0, GOOD, MISSING)
    w.add("T4", 30, GOOD, MISSING)
    assert w.add("T4", 60, GOOD, MISSING) == []


def test_wrong_district_blocks_confirmation():
    """Same name but announced from Gaya: contradiction, never confirmed."""
    w = VoteWindow()
    t = "गया के रमेश मंडल, कैंप नंबर ३"
    w.add("T4", 0, t, MISSING)
    assert "confirmed" not in kinds(w.add("T4", 20, t, MISSING))


def test_ambiguous_names_fail_closed():
    twins = [
        {"cluster_id": "C1", "person_id": "a", "name": "Ramesh Mondal"},
        {"cluster_id": "C2", "person_id": "b", "name": "Ramesh Mondal"},
    ]
    w = VoteWindow()
    t = "रमेश मंडल कैंप नंबर ३"
    w.add("T1", 0, t, twins)
    assert "confirmed" not in kinds(w.add("T1", 20, t, twins))


def test_unrelated_announcement_is_silent():
    w = VoteWindow()
    assert w.add("T1", 0, "कृपया लाइन में रहें, घाट पर भीड़ है", MISSING) == []


def test_state_round_trip():
    w = VoteWindow()
    w.add("T4", 0, GOOD, MISSING)
    w2 = VoteWindow.from_state(json.loads(json.dumps(w.to_state())))
    assert kinds(w2.add("T4", 30, GOOD, MISSING)) == ["confirmed"]


def test_score_prefers_right_person():
    c = ishaara.score_segment(GOOD, MISSING)
    assert c[0].person_id == "dadu"


# Bengali streaming (bn-IN) returns Bengali script and Bengali digits.
BN = "পশ্চিম মেদিনীপুরের কমলা মন্ডল, বয়স ৬৮, ক্যাম্প নম্বর ৩ এ আসুন"


def test_bengali_announcement_fields():
    assert matcher.camp_heard(BN) == 3
    assert matcher.ages_heard(BN) == [68]
    assert matcher.match_district(BN)[0].district == "Paschim Medinipur"


def test_bengali_repeat_vote_confirms():
    from shared import ishaara
    missing = [
        {"person_id": "p1", "cluster_id": "C1", "name": "Kamala Mondal", "age": 68, "district": "Paschim Medinipur", "camp_id": "3"},
        {"person_id": "p2", "cluster_id": "C1", "name": "Munni Mondal", "age": 9, "district": "Paschim Medinipur", "camp_id": "3"},
    ]
    w = ishaara.VoteWindow()
    assert [d.kind for d in w.add("T4", 100, BN, missing)] == ["possible"]
    confirmed = w.add("T4", 130, BN, missing)
    assert confirmed[0].kind == "confirmed" and confirmed[0].person_id == "p1" and confirmed[0].camp == 3
