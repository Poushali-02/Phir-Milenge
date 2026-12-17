"""Burst test against a DEPLOYED stack: 50 parallel QR scans + 50 public count reads.

Not collected by pytest. Run only after `sam deploy`, with a field volunteer's ID token:

  $env:PM_API_URL = "<HttpApiUrl output>"
  $env:PM_ID_TOKEN = "<Cognito ID token of a field volunteer>"
  python tests/load_smoke_test.py

Expect every scan of a random (unregistered) band to return 404 quickly, no 5xx,
and no 429s at this size (API throttle is 25 rps sustained / 50 burst).
"""
import json
import os
import statistics
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

API = os.environ["PM_API_URL"].rstrip("/")
TOKEN = os.environ["PM_ID_TOKEN"]


def req(method, path, body=None, auth=True):
    r = urllib.request.Request(API + path, method=method,
                               data=json.dumps(body).encode() if body is not None else None,
                               headers={"content-type": "application/json",
                                        **({"authorization": TOKEN} if auth else {})})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            code = resp.status
    except urllib.error.HTTPError as e:
        code = e.code
    return code, time.perf_counter() - t


def scan(_):
    return req("POST", "/qr/scan", {"qr_token": f"QR-{uuid.uuid4()}"})


def counts(_):
    return req("GET", "/public/counts", auth=False)


for name, fn in (("qr scan (unknown bands)", scan), ("public counts", counts)):
    with ThreadPoolExecutor(max_workers=50) as ex:
        res = list(ex.map(fn, range(50)))
    codes = {}
    for c, _ in res:
        codes[c] = codes.get(c, 0) + 1
    lat = sorted(t for _, t in res)
    print(f"{name}: codes={codes} p50={statistics.median(lat):.2f}s p95={lat[int(len(lat) * .95) - 1]:.2f}s")
    assert not any(c >= 500 for c in codes), "server errors under burst"
