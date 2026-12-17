"""Deterministic place and name matching (no model involved).

Transcribe hi-IN returns Devanagari; volunteers may type Bengali or English.
Everything is transliterated to plain lowercase Latin, then compared with
rapidfuzz against the Census district list in data/districts_in.json.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

DATA = Path(__file__).resolve().parent.parent / "data" / "districts_in.json"

HIGH = 88.0   # trust: can be used as a matching hint
LOW = 75.0    # shown to the volunteer as "maybe", never used on its own

# ---------------------------------------------------------------- transliteration
# Devanagari (U+0900) and Bengali (U+0980) share layout, so one table covers both.

_CONS = {
    0x15: "k", 0x16: "kh", 0x17: "g", 0x18: "gh", 0x19: "n",
    0x1A: "ch", 0x1B: "chh", 0x1C: "j", 0x1D: "jh", 0x1E: "n",
    0x1F: "t", 0x20: "th", 0x21: "d", 0x22: "dh", 0x23: "n",
    0x24: "t", 0x25: "th", 0x26: "d", 0x27: "dh", 0x28: "n",
    0x2A: "p", 0x2B: "ph", 0x2C: "b", 0x2D: "bh", 0x2E: "m",
    0x2F: "y", 0x30: "r", 0x32: "l", 0x35: "v", 0x36: "sh", 0x37: "sh", 0x38: "s", 0x39: "h",
    0x5C: "r", 0x5D: "rh", 0x5F: "y",  # Bengali ড় ঢ় য়
    0x58: "q", 0x59: "kh", 0x5A: "g", 0x5B: "z", 0x5E: "f",
}
_VOWELS = {0x05: "a", 0x06: "a", 0x07: "i", 0x08: "i", 0x09: "u", 0x0A: "u", 0x0B: "ri",
           0x0F: "e", 0x10: "ai", 0x13: "o", 0x14: "au", 0x0D: "e", 0x11: "o"}
_MATRAS = {0x3E: "a", 0x3F: "i", 0x40: "i", 0x41: "u", 0x42: "u", 0x43: "ri",
           0x47: "e", 0x48: "ai", 0x4B: "o", 0x4C: "au", 0x45: "e", 0x49: "o"}
_VIRAMA, _ANUSVARA, _CHANDRA, _VISARGA, _NUKTA = 0x4D, 0x02, 0x01, 0x03, 0x3C


def _offset(ch: str) -> int | None:
    cp = ord(ch)
    if 0x0900 <= cp <= 0x097F:
        return cp - 0x0900
    if 0x0980 <= cp <= 0x09FF:
        return cp - 0x0980
    return None


def transliterate(text: str) -> str:
    """Indic script -> rough Latin. Latin text passes through unchanged.

    The inherent vowel is written inside a word and dropped at the end of a
    word (Hindi schwa deletion): मेदिनीपुर -> medinipur, रमेश -> ramesh.
    """
    out: list[str] = []
    pending_a = False  # consonant waiting for its inherent vowel
    word_len = 0       # Indic letters in the current word

    def close_word() -> None:
        nonlocal pending_a, word_len
        if pending_a and word_len == 1:  # one-letter word keeps its vowel
            out.append("a")
        pending_a = False
        word_len = 0

    for ch in text:
        off = _offset(ch)
        if off is None:
            close_word()
            out.append(ch)
            continue
        if 0x66 <= off <= 0x6F:  # Indic digits
            close_word()
            out.append(str(off - 0x66))
            continue
        word_len += 1
        if off in _CONS:
            if pending_a:
                out.append("a")
            out.append(_CONS[off])
            pending_a = True
        elif off in _MATRAS:
            out.append(_MATRAS[off])
            pending_a = False
        elif off == _VIRAMA:
            pending_a = False
        elif off in (_ANUSVARA, _CHANDRA):
            if pending_a:
                out.append("a")
                pending_a = False
            out.append("n")
        elif off in _VOWELS:
            if pending_a:
                out.append("a")
                pending_a = False
            out.append(_VOWELS[off])
        elif off == _NUKTA:  # ड़ / ড় arrive decomposed: d + nukta -> r
            word_len -= 1
            if out and out[-1] in ("d", "dh"):
                out[-1] = "r" if out[-1] == "d" else "rh"
        elif off == _VISARGA:
            word_len -= 1
        else:  # danda and other marks end the word
            close_word()
            out.append(" ")
    close_word()
    return "".join(out)


def normalise(text: str) -> str:
    t = transliterate(unicodedata.normalize("NFC", text)).lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _squash(s: str) -> str:
    return s.replace(" ", "")


# ---------------------------------------------------------------- districts


@dataclass(frozen=True)
class PlaceMatch:
    district: str
    state: str
    score: float
    heard: str

    @property
    def confident(self) -> bool:
        return self.score >= HIGH


@lru_cache(maxsize=1)
def _index() -> tuple[dict[str, tuple[str, str]], list[str]]:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    by_key: dict[str, tuple[str, str]] = {}
    for state, districts in data["states"].items():
        for dist in districts:
            by_key[_squash(normalise(dist))] = (dist, state)
    for dist, alts in data["aliases"].items():
        state = next(s for s, ds in data["states"].items() if dist in ds)
        for a in alts:
            by_key.setdefault(_squash(normalise(a)), (dist, state))
    return by_key, list(by_key)


def _ngrams(words: list[str], max_n: int = 3):
    for n in range(1, max_n + 1):
        for i in range(len(words) - n + 1):
            yield " ".join(words[i:i + n])


def match_district(text: str, limit: int = 3) -> list[PlaceMatch]:
    """Best district candidates heard in free text, highest score first.

    Short names (<= 4 letters, e.g. Mau, Puri, Gaya) must match exactly so that
    ordinary words in an announcement do not turn into places.
    """
    by_key, keys = _index()
    words = normalise(text).split()
    best: dict[str, PlaceMatch] = {}
    for gram in _ngrams(words):
        g = _squash(gram)
        if len(g) < 3:
            continue
        hit = process.extractOne(g, keys, scorer=fuzz.ratio, score_cutoff=LOW)
        if not hit:
            continue
        key, score, _ = hit
        if (len(key) <= 4 or len(g) <= 4) and key != g:
            continue
        dist, state = by_key[key]
        if dist not in best or score > best[dist].score:
            best[dist] = PlaceMatch(dist, state, float(score), gram)
    return sorted(best.values(), key=lambda m: -m.score)[:limit]


# ---------------------------------------------------------------- names, ages, camps


def name_score(name: str, text: str) -> float:
    """How well a person's name appears in text (0-100)."""
    n = normalise(name)
    words = normalise(text).split()
    if not n or not words:
        return 0.0
    span = len(n.split())
    best = 0.0
    for size in {span, span + 1, max(span - 1, 1)}:
        for i in range(len(words) - size + 1):
            gram = " ".join(words[i:i + size])
            best = max(best, fuzz.ratio(_squash(n), _squash(gram)))
    return best


# Hindi, English and Bengali (বয়স bayas, বছর bachhar/bochor) words for age.
_NUM_WORDS = {"saal", "sal", "baras", "years", "year", "umar", "umra", "age", "bochor", "bachhar", "bachar", "bayas", "boyos", "boyosh"}


def ages_heard(text: str) -> list[int]:
    words = normalise(text).split()
    out = []
    for i, w in enumerate(words):
        if w.isdigit() and 1 <= int(w) <= 110:
            near = set(words[max(0, i - 2): i + 3])
            if near & _NUM_WORDS:
                out.append(int(w))
    return out


_CAMP = re.compile(
    r"\b(?:camp|kai?[nm]?p|kemp|kyamp|kyampa|shivir|shibir)\s*(?:number|n[au][nm]bar|nmbr|no|sankhya)?\s*(\d{1,3})\b"
)


def camp_heard(text: str) -> int | None:
    m = _CAMP.search(normalise(text))
    return int(m.group(1)) if m else None
