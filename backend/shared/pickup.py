"""One-time 4-digit pickup code.

The family gets the code on Telegram; the desk types what the family says.
Only an HMAC of the code is stored (keyed by a server-side pepper and salted
with the pair id), and a pair allows MAX_ATTEMPTS wrong tries before it locks
and escalates. Four digits are guessable offline if the pepper leaks, so the
pepper lives in SSM/Secrets Manager, never in the table.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

MAX_ATTEMPTS = 3


def _pepper() -> bytes:
    p = os.environ.get("PICKUP_CODE_PEPPER")
    if not p:
        raise RuntimeError("PICKUP_CODE_PEPPER not set")
    return p.encode()


def new_code() -> str:
    return f"{secrets.randbelow(10_000):04d}"


def hash_code(pair_id: str, code: str) -> str:
    return hmac.new(_pepper(), f"{pair_id}:{code}".encode(), hashlib.sha256).hexdigest()


def check_code(pair_id: str, code: str, stored_hash: str) -> bool:
    code = "".join(ch for ch in code if ch.isdigit())
    if len(code) != 4:
        return False
    return hmac.compare_digest(hash_code(pair_id, code), stored_hash)
