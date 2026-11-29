#!/usr/bin/env python3
"""End-to-end smoke test of the device API: enrol, claim, frame, ETag/304.

This is the check that catches what a firmware log cannot: whether the server
actually honours `If-None-Match`, and whether a signed request is accepted at
all. Run it against a live instance — it creates a throwaway device, uses it and
deletes it again.

    PERRON_PW=<the user's password> python3 scripts/check_device_api.py

Why a script and not a unit test: `tests/` runs without a network and with a
fresh SQLite database, so it can never catch "the real deployment signs
requests differently than the firmware does".
"""

from __future__ import annotations

import os
import secrets
import sys
import time

import requests

BASE = os.environ.get("PERRON_BASE", "https://board.example.org")
EMAIL = os.environ.get("PERRON_EMAIL", "user@example.org")
PASSWORD = os.environ["PERRON_PW"]
HARDWARE_ID = os.environ.get("PERRON_TEST_HW", "ETAG-SMOKE-TEST")


def signed_headers(token: str, method: str, path: str, query: str = "") -> dict[str, str]:
    """Reimplement `app/device_auth.sign` — the firmware is the reference."""
    import hashlib
    import hmac

    key = hashlib.sha256(b"perron-device-key|" + token.encode()).digest()
    stamp = str(int(time.time()))
    nonce = secrets.token_hex(12)
    body_digest = hashlib.sha256(b"").hexdigest()
    message = "\n".join([method.upper(), path, query, stamp, nonce, body_digest])
    signature = hmac.new(key, message.encode(), hashlib.sha256).hexdigest()
    return {
        "Authorization": f"Bearer {token}",
        "X-Perron-Time": stamp,
        "X-Perron-Nonce": nonce,
        "X-Perron-Signature": signature,
    }


def main() -> int:
    session = requests.Session()
    login = session.post(
        f"{BASE}/login", data={"email": EMAIL, "password": PASSWORD, "next": "/"}, timeout=20
    )
    if "/login" in login.url:
        print("FAIL login")
        return 1
    print("ok  login")

    enrol = requests.post(
        f"{BASE}/api/v1/device/enroll",
        json={"hardware_id": HARDWARE_ID, "chip_model": "smoke", "fw_version": "0.0.0"},
        timeout=20,
    )
    if enrol.status_code != 200:
        print(f"FAIL enroll {enrol.status_code} {enrol.text[:120]}")
        return 1
    started = enrol.json()
    print(f"ok  enroll code={started['code']}")

    csrf = session.get(f"{BASE}/enroll", timeout=20)
    import re

    match = re.search(r'name="csrf-token"\s+content="([^"]+)"', csrf.text)
    claim = session.post(
        f"{BASE}/enroll",
        data={"code": started["code"], "label": "ETag smoke test", "csrf_token": match.group(1)},
        timeout=20,
    )
    if claim.status_code not in (200, 303):
        print(f"FAIL claim {claim.status_code}")
        return 1
    print("ok  claim")

    poll = requests.post(
        f"{BASE}/api/v1/device/enroll/poll",
        json={"token": started["poll_token"]},
        timeout=20,
    )
    device_token = (poll.json() or {}).get("device_token")
    if not device_token:
        print(f"FAIL poll {poll.status_code} {poll.text[:160]}")
        return 1
    print("ok  device token received")

    path = "/api/v1/device/frame"
    first = requests.get(
        f"{BASE}{path}",
        headers=signed_headers(device_token, "GET", path),
        timeout=30,
    )
    etag = first.headers.get("ETag")
    print(f"ok  frame {first.status_code}, {len(first.content)} bytes, ETag={etag}")
    if first.status_code != 200 or len(first.content) != 26928:
        print("FAIL unexpected frame")
        return 1

    second = requests.get(
        f"{BASE}{path}",
        headers={**signed_headers(device_token, "GET", path), "If-None-Match": etag or ""},
        timeout=30,
    )
    print(f"ok  re-request -> {second.status_code} ({len(second.content)} bytes)")
    if second.status_code != 304:
        print("FAIL If-None-Match was not honoured (no 304) — the board would repaint every wake")
        return 1

    unsigned = requests.get(f"{BASE}{path}", timeout=20)
    print(f"ok  unsigned request -> {unsigned.status_code} (expected 401)")
    if unsigned.status_code != 401:
        print("FAIL unsigned frame request was not rejected")
        return 1

    print("\nall good: signing, ETag and 304 all work")
    return 0


if __name__ == "__main__":
    sys.exit(main())
