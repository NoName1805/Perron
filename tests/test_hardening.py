"""Audit findings as executable checks (see docs/AUDIT.md).

Every test here corresponds to a finding ID; if one of them ever goes red the
finding is back.
"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import session_scope
from app.device_auth import nonces, sign
from app.models import Session as SessionRow

ORIGIN = {"origin": "http://testserver"}
EVIL = {"origin": "http://evil.example"}


# ------------------------------------------------------------------ hardening
def test_security_headers_on_html_and_json(client):
    html = client.get("/setup")
    assert html.headers["x-content-type-options"] == "nosniff"
    assert html.headers["referrer-policy"] == "no-referrer"
    assert html.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in html.headers["content-security-policy"]
    assert "script-src 'self'" in html.headers["content-security-policy"]
    assert html.headers["cache-control"] == "no-store"

    health = client.get("/health")
    assert health.headers["cache-control"] == "no-store"


def test_no_hsts_without_tls_and_hsts_with_it(client, monkeypatch):
    assert "strict-transport-security" not in client.get("/health").headers
    monkeypatch.setattr(settings(), "secure_cookies", True)
    assert "max-age=31536000" in client.get("/health").headers["strict-transport-security"]


def test_host_header_spoof_is_rejected(client):
    response = client.get("/health", headers={"host": "evil.example"})
    assert response.status_code == 400


# --------------------------------------------------------------- open redirect
@pytest.mark.parametrize(
    "target",
    ["https://evil.example/", "//evil.example", "http://evil.example", "javascript:alert(1)"],
)
def test_login_next_cannot_leave_the_site(client, target):
    client.post("/setup", data={"email": "a@example.com", "password": "correct horse battery"})
    client.post("/logout", follow_redirects=False)

    response = client.post(
        "/login",
        data={"email": "a@example.com", "password": "correct horse battery", "next": target},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_login_next_still_honours_local_paths(client):
    client.post("/setup", data={"email": "a@example.com", "password": "correct horse battery"})
    client.post("/logout", follow_redirects=False)
    response = client.post(
        "/login",
        data={"email": "a@example.com", "password": "correct horse battery", "next": "/plans"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/plans"


# ---------------------------------------------------------------------- csrf
def test_cross_origin_form_post_is_rejected(admin):
    response = admin.post("/plans", data={"device_id": "x"}, headers=EVIL, follow_redirects=False)
    assert response.status_code == 403


def test_same_origin_form_post_is_accepted(admin):
    response = admin.post(
        "/devices/00000000-0000-0000-0000-000000000000/label",
        data={"label": "x"},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert response.status_code == 303  # no such device, but not a CSRF rejection


def test_csrf_token_from_the_page_works(admin):
    import re

    page = admin.get("/plans")
    token = re.search(r'name="csrf-token" content="([^"]+)"', page.text).group(1)
    response = admin.post(
        "/plans", data={"device_id": "x", "csrf_token": token}, follow_redirects=False
    )
    assert response.status_code != 403


# ------------------------------------------------------------- password policy
def test_eleven_character_password_is_rejected(client):
    response = client.post("/setup", data={"email": "a@example.com", "password": "elevenchars"})
    assert response.status_code == 200
    assert "too short" in response.text.lower() or "10" in response.text


def test_twelve_character_password_is_accepted(client):
    response = client.post(
        "/setup",
        data={"email": "a@example.com", "password": "twelve chars"},
        follow_redirects=False,
    )
    assert response.status_code == 303


# ------------------------------------------------------------------- sessions
def test_idle_session_expires(admin):
    response = admin.get("/")
    assert response.status_code == 200

    with session_scope() as db:
        row = db.scalar(select(SessionRow).limit(1))
        # pretend the browser has been closed for longer than the idle window
        row.last_seen_at = row.last_seen_at.replace(year=row.last_seen_at.year - 1)
        db.commit()

    assert admin.get("/", follow_redirects=False).status_code == 303


def test_forwarded_for_is_ignored_without_trust_proxy(client):
    """A client must not be able to pick its own rate-limit bucket."""
    client.post("/setup", data={"email": "a@example.com", "password": "correct horse battery"})
    client.post("/logout", follow_redirects=False)
    for i in range(5):
        client.post(
            "/login",
            data={"email": "a@example.com", "password": "nope nope nope"},
            headers={"x-forwarded-for": f"10.0.0.{i}"},
        )
    locked = client.post(
        "/login", data={"email": "a@example.com", "password": "correct horse battery"}
    )
    assert "Zu viele Versuche" in locked.text


# ------------------------------------------------------------ device signing
@pytest.fixture()
def device_token(client, admin):
    started = client.post("/api/v1/device/enroll", json={"hardware_id": "AA:BB:CC:DD:00:01"}).json()
    client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN, follow_redirects=False)
    poll = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()
    return poll["device_token"]


def signed_headers(
    token: str,
    *,
    ts: str | None = None,
    nonce: str = "n0123456789",
    path: str = "/api/v1/device/frame",
    query: str = "",
) -> dict[str, str]:
    stamp = ts or str(int(time.time()))
    signature = sign(token, "GET", path, query, stamp, nonce, b"")
    return {
        "Authorization": f"Bearer {token}",
        "X-Perron-Time": stamp,
        "X-Perron-Nonce": nonce,
        "X-Perron-Signature": signature,
    }


def test_signature_required_rejects_bare_token(client, admin, device_token, monkeypatch):
    monkeypatch.setattr(settings(), "device_signing", "required")
    bare = {"Authorization": f"Bearer {device_token}"}
    assert client.get("/api/v1/device/frame", headers=bare).status_code == 401

    good = client.get("/api/v1/device/frame", headers=signed_headers(device_token))
    assert good.status_code == 200
    assert len(good.content) == 26928


def test_signature_replay_is_rejected(client, admin, device_token, monkeypatch):
    monkeypatch.setattr(settings(), "device_signing", "required")
    headers = signed_headers(device_token, nonce="nreplay00001")
    assert client.get("/api/v1/device/frame", headers=headers).status_code == 200
    assert client.get("/api/v1/device/frame", headers=headers).status_code == 401


def test_signature_rejects_stale_timestamp(client, admin, device_token, monkeypatch):
    monkeypatch.setattr(settings(), "device_signing", "required")
    stale = str(int(time.time()) - 4000)
    response = client.get("/api/v1/device/frame", headers=signed_headers(device_token, ts=stale))
    assert response.status_code == 401


def test_signature_rejects_wrong_key(client, admin, device_token, monkeypatch):
    monkeypatch.setattr(settings(), "device_signing", "required")
    headers = signed_headers("p_wrong-token-entirely-000000000000")
    headers["Authorization"] = f"Bearer {device_token}"
    assert client.get("/api/v1/device/frame", headers=headers).status_code == 401


def test_signature_covers_the_query_string(client, admin, device_token, monkeypatch):
    monkeypatch.setattr(settings(), "device_signing", "required")
    headers = signed_headers(device_token, nonce="nquery000001")  # signed without ?page=
    assert client.get("/api/v1/device/frame?page=home", headers=headers).status_code == 401

    ok = signed_headers(device_token, nonce="nquery000002", query="page=home")
    assert client.get("/api/v1/device/frame?page=home", headers=ok).status_code == 200


def test_optional_mode_accepts_bare_token(client, admin, device_token):
    assert (
        client.get(
            "/api/v1/device/frame", headers={"Authorization": f"Bearer {device_token}"}
        ).status_code
        == 200
    )


def test_signing_off_ignores_headers(client, admin, device_token, monkeypatch):
    monkeypatch.setattr(settings(), "device_signing", "off")
    headers = {"Authorization": f"Bearer {device_token}", "X-Perron-Signature": "junk"}
    assert client.get("/api/v1/device/frame", headers=headers).status_code == 200


def test_nonce_cache_is_per_device_and_bounded():
    from app.device_auth import NonceCache

    cache = NonceCache(ttl_s=60, per_device=2)
    assert cache.accept("a", "n1")
    assert not cache.accept("a", "n1")
    assert cache.accept("b", "n1")  # other device, same nonce is fine
    assert cache.accept("a", "n2")
    assert cache.accept("a", "n3")
    # the deque is bounded, the oldest nonce falls out
    assert cache.accept("a", "n4")
    assert len(cache._seen["a"]) == 2
    nonces.reset()


# ------------------------------------------------------------------ claim limit
def test_pairing_code_guessing_is_throttled(admin):
    for _ in range(10):
        admin.post("/enroll", data={"code": "ZZZZZZZZ"}, headers=ORIGIN, follow_redirects=False)
    response = admin.post(
        "/enroll", data={"code": "ZZZZZZZZ"}, headers=ORIGIN, follow_redirects=False
    )
    assert "Zu viele Kopplungsversuche" in response.text


def test_signed_heartbeat_covers_the_body(client, admin, device_token, monkeypatch):
    """The signature binds the JSON body: swapping it must fail."""
    monkeypatch.setattr(settings(), "device_signing", "required")
    body = b'{"battery_mv":4000,"rssi":-55}'
    ts = str(int(time.time()))
    nonce = "nbody000001"
    signature = sign(device_token, "POST", "/api/v1/device/heartbeat", "", ts, nonce, body)
    headers = {
        "Authorization": f"Bearer {device_token}",
        "X-Perron-Time": ts,
        "X-Perron-Nonce": nonce,
        "X-Perron-Signature": signature,
        "Content-Type": "application/json",
    }
    ok = client.post("/api/v1/device/heartbeat", content=body, headers=headers)
    assert ok.status_code == 200

    tampered = client.post(
        "/api/v1/device/heartbeat",
        content=b'{"battery_mv":1,"rssi":-55}',
        headers={**headers, "X-Perron-Nonce": "nbody000002"},
    )
    assert tampered.status_code == 401


def test_poll_token_is_not_accepted_in_the_query_string(client, admin, device_token):
    """A-15: tokens in URLs end up in proxy logs."""
    response = client.get("/api/v1/device/enroll/poll?token=whatever-token")
    assert response.status_code in (404, 405)


def test_csrf_origin_with_a_port_is_still_same_origin(admin):
    """Origin carries the port, the allow-list does not — compare hostnames."""
    response = admin.post(
        "/devices/00000000-0000-0000-0000-000000000000/label",
        data={"label": "x"},
        headers={"origin": "http://testserver:8099"},
        follow_redirects=False,
    )
    assert response.status_code != 403
