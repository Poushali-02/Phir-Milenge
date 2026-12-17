"""Ishaara: repeat-voting over loudspeaker transcripts.

Towers repeat each announcement 2-3 times. A family is alerted only when the
same missing person is the clear top match in at least VOTES_NEEDED segments
from one tower inside a 90-second window. Anything weaker becomes a generic
"Possible announcement near Tower X — check with desk" notice with no name and
no family alert (fail closed).

Pure logic: the Lambda persists `VoteWindow.to_state()` between invocations.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from . import matcher

WINDOW_S = 90.0
VOTES_NEEDED = 2
CONFIRM_SCORE = 80.0
POSSIBLE_SCORE = 60.0
MIN_NAME_SCORE = 70.0


@dataclass(frozen=True)
class Candidate:
    cluster_id: str
    person_id: str
    score: float


@dataclass(frozen=True)
class Decision:
    kind: str                 # "confirmed" | "possible"
    tower_id: str
    ts: float
    camp: int | None
    votes: int
    cluster_id: str | None = None   # only set when confirmed
    person_id: str | None = None

    @property
    def message(self) -> str:
        where = f" (camp {self.camp})" if self.camp is not None else ""
        if self.kind == "confirmed":
            return f"Announcement about your family member at Tower {self.tower_id}{where}. Go to the desk."
        return f"Possible announcement near Tower {self.tower_id} — check with desk"


def score_segment(text: str, missing: list[dict]) -> list[Candidate]:
    """Score every missing person against one transcript segment. Highest first.

    missing items: {cluster_id, person_id, name, district?, age?}
    """
    places = [p for p in matcher.match_district(text) if p.confident]
    heard_districts = {p.district for p in places}
    ages = matcher.ages_heard(text)
    out = []
    for m in missing:
        ns = matcher.name_score(m.get("name", ""), text)
        if ns < MIN_NAME_SCORE:
            continue
        score = ns
        d = m.get("district")
        if d and heard_districts:
            score += 10 if d in heard_districts else -15   # a different district contradicts
        age = m.get("age")
        if age and ages:
            gap = min(abs(a - int(age)) for a in ages)
            score += 5 if gap <= 5 else (-10 if gap > 10 else 0)
        out.append(Candidate(m["cluster_id"], m["person_id"], min(score, 100.0)))
    return sorted(out, key=lambda c: -c.score)


@dataclass
class _Vote:
    ts: float
    cluster_id: str
    person_id: str
    score: float


@dataclass
class VoteWindow:
    window_s: float = WINDOW_S
    votes: dict[str, list[_Vote]] = field(default_factory=dict)        # tower -> votes
    fired: dict[str, float] = field(default_factory=dict)              # "tower|person|kind" -> ts

    def _prune(self, tower: str, now: float) -> None:
        self.votes[tower] = [v for v in self.votes.get(tower, []) if now - v.ts <= self.window_s]
        self.fired = {k: t for k, t in self.fired.items() if now - t <= self.window_s}

    def _fire_once(self, key: str, ts: float) -> bool:
        if key in self.fired:
            return False
        self.fired[key] = ts
        return True

    def add(self, tower_id: str, ts: float, text: str, missing: list[dict]) -> list[Decision]:
        self._prune(tower_id, ts)
        camp = matcher.camp_heard(text)
        cands = score_segment(text, missing)
        if not cands:
            return []
        top = cands[0]
        # Two people scoring almost the same is ambiguous: never a vote.
        ambiguous = len(cands) > 1 and cands[1].score >= top.score - 5

        if top.score >= CONFIRM_SCORE and not ambiguous:
            self.votes[tower_id].append(_Vote(ts, top.cluster_id, top.person_id, top.score))
            n = sum(1 for v in self.votes[tower_id] if v.person_id == top.person_id)
            if n >= VOTES_NEEDED:
                if self._fire_once(f"{tower_id}|{top.person_id}|confirmed", ts):
                    return [Decision("confirmed", tower_id, ts, camp, n, top.cluster_id, top.person_id)]
                return []
        if top.score >= POSSIBLE_SCORE:
            if self._fire_once(f"{tower_id}|{top.person_id}|possible", ts):
                return [Decision("possible", tower_id, ts, camp, 1)]
        return []

    # -------------------------------------------------------- persistence

    def to_state(self) -> dict:
        return {"window_s": self.window_s,
                "votes": {t: [asdict(v) for v in vs] for t, vs in self.votes.items()},
                "fired": dict(self.fired)}

    @classmethod
    def from_state(cls, state: dict | None) -> "VoteWindow":
        if not state:
            return cls()
        return cls(
            window_s=float(state.get("window_s", WINDOW_S)),
            votes={t: [_Vote(**{**v, "ts": float(v["ts"]), "score": float(v["score"])}) for v in vs]
                   for t, vs in state.get("votes", {}).items()},
            fired={k: float(t) for k, t in state.get("fired", {}).items()},
        )
