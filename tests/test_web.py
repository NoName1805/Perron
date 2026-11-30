"""Password hashing, tokens, codes and the web UI flows they protect."""

from __future__ import annotations

import uuid

from app.security import (
    CODE_ALPHABET,
    hash_password,
    needs_rehash,
    new_enrollment_code,
    normalize_code,
    password_problems,
    sha256,
    verify_password,
)


def test_password_roundtrip_and_rehash_flag():
    hashed = hash_password("correct horse battery")
    assert hashed.startswith("$argon2id$")
    assert verify_password("correct horse battery", hashed)
    assert not verify_password("wrong password here", hashed)
    assert needs_rehash(hashed) is False


def test_password_policy():
    assert password_problems("short") == ["password.min_length"]
    assert password_problems("aaaaaaaaaaaa") == ["password.too_repetitive"]
    assert password_problems("a-long-but-safe-passphrase") == []


def test_enrollment_codes_are_readable_and_normalizable():
    code = new_enrollment_code()
    assert len(code) == 8
    assert set(code) <= set(CODE_ALPHABET)
    assert "0" not in CODE_ALPHABET and "O" not in CODE_ALPHABET  # e-ink readability
    assert normalize_code(" abcd-efgh ") == "ABCDEFGH"
    assert normalize_code("AB0CD-EFGH") == "ABCDEFGH"  # 0 is not in the alphabet


def test_sha256_is_stable():
    assert sha256("perron") == sha256("perron")
    assert sha256("perron") != sha256("Perron")


def test_setup_creates_exactly_one_admin(client):
    first = client.post(
        "/setup",
        data={"email": "a@example.com", "password": "correct horse battery"},
        follow_redirects=False,
    )
    assert first.status_code == 303
    # a second POST must not create a second admin
    second = client.post(
        "/setup",
        data={"email": "b@example.com", "password": "correct horse battery"},
        follow_redirects=False,
    )
    assert second.status_code == 303
    assert second.headers["location"].startswith("/login")
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.models import User

    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1


def test_login_required_redirects_and_login_works(client):
    assert client.get("/", follow_redirects=False).status_code == 303
    client.post("/setup", data={"email": "a@example.com", "password": "correct horse battery"})
    client.post("/logout", follow_redirects=False)

    bad = client.post(
        "/login",
        data={"email": "a@example.com", "password": "nope nope nope"},
        follow_redirects=False,
    )
    assert bad.status_code == 200
    assert "falsch" in bad.text

    ok = client.post(
        "/login",
        data={"email": "a@example.com", "password": "correct horse battery"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert client.get("/").status_code == 200


def test_invite_flow_creates_user_with_role(client, admin):
    admin.post(
        "/invites",
        data={"email": "friend@example.com", "role": "user"},
        headers={"origin": "http://testserver"},
        follow_redirects=False,
    )
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Invite

    with session_scope() as db:
        invite = db.scalar(select(Invite))
        code = invite.code

    client.post("/logout", follow_redirects=False)
    response = client.post(
        "/signup",
        data={
            "code": code,
            "email": "friend@example.com",
            "password": "another good passphrase",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert client.get("/").status_code == 200


def test_csrf_is_enforced_for_sessions_but_not_for_login(client):
    """A cross-site POST without token and without Origin must be rejected."""
    client.post("/setup", data={"email": "a@example.com", "password": "correct horse battery"})
    response = client.post("/plans", data={"device_id": "x"}, follow_redirects=False)
    assert response.status_code == 403


def test_login_throttle_locks_after_five_failures(client):
    client.post("/setup", data={"email": "a@example.com", "password": "correct horse battery"})
    client.post("/logout", follow_redirects=False)
    for _ in range(5):
        client.post("/login", data={"email": "a@example.com", "password": "wrong wrong wrong"})
    locked = client.post(
        "/login", data={"email": "a@example.com", "password": "correct horse battery"}
    )
    assert "Zu viele Versuche" in locked.text


def test_default_sources_are_written_on_a_fresh_install(tmp_path, monkeypatch):
    """A wheel install has no data/ — it must still get one working source."""
    import json

    from app.config import ensure_default_sources, settings

    monkeypatch.setattr(settings(), "sources_file", tmp_path / "sources.json")
    assert ensure_default_sources() is True
    written = json.loads((tmp_path / "sources.json").read_text(encoding="utf-8"))
    assert written["sources"][0]["kind"] == "wienerlinien_ogd"
    assert ensure_default_sources() is False  # never overwrite


# --------------------------------------------------------------------- device rotate / remove

ORIGIN = {"origin": "http://testserver"}


def _enroll_and_claim(client, hardware_id="AA:BB:CC:DD:EE:FF", label="Küche"):
    """Helper: enroll a device and claim it via the web UI. Returns device_id."""
    response = client.post(
        "/api/v1/device/enroll",
        json={"hardware_id": hardware_id, "chip_model": "esp32-s3", "fw_version": "0.1.0"},
    )
    assert response.status_code == 200
    code = response.json()["code"]

    claim_resp = client.post(
        "/enroll", data={"code": code, "label": label}, headers=ORIGIN, follow_redirects=False
    )
    assert claim_resp.status_code == 303
    # location is /devices/{device_id}?msg=...
    location = claim_resp.headers["location"]
    device_id = location.split("/devices/")[1].split("?")[0]
    return device_id


def test_rotate_resets_device_for_repairing(client, admin):
    """After rotate, the device is in 'pending' state and can be re-enrolled."""
    device_id = _enroll_and_claim(admin)

    # Get the device token before rotate
    from app.db import session_scope
    from app.models import Device

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.state == "claimed"
        assert device.token_hash is not None
        assert device.user_id is not None
        old_token_prefix = device.token_prefix

    # Rotate via web UI
    rotate_resp = admin.post(
        f"/devices/{device_id}/rotate", headers=ORIGIN, follow_redirects=False
    )
    assert rotate_resp.status_code == 303
    loc = rotate_resp.headers["location"]
    assert "zur%C3%BCckgesetzt" in loc or "zurückgesetzt" in loc
    assert "kopple" in loc or "neu gekoppelt" in loc or "neu+gekoppelt" in loc

    # Device should now be in pending state, token cleared, but user_id and config preserved
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.state == "pending"
        assert device.token_hash is None
        assert device.token_prefix is None
        assert device.user_id is not None  # ownership preserved
        assert device.config_version == 1  # config preserved
        assert device.label == "Küche"

    # Re-enrollment must now succeed (no already_claimed error)
    enroll_resp = client.post(
        "/api/v1/device/enroll",
        json={"hardware_id": "AA:BB:CC:DD:EE:FF", "chip_model": "esp32-s3", "fw_version": "0.1.0"},
    )
    assert enroll_resp.status_code == 200
    new_code = enroll_resp.json()["code"]

    # Claim again
    claim_resp = client.post(
        "/enroll", data={"code": new_code, "label": "Küche"}, headers=ORIGIN, follow_redirects=False
    )
    assert claim_resp.status_code == 303

    # Verify device is claimed again with new token
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.state == "claimed"
        assert device.token_hash is not None
        assert device.token_prefix != old_token_prefix  # new token


def test_remove_detaches_device_from_account(client, admin):
    """Remove sets user_id=NULL, state=pending, clears token; config and row stay."""
    device_id = _enroll_and_claim(admin, label="Wohnzimmer")

    from sqlalchemy import select

    from app.db import session_scope
    from app.models import AuditLog, Device

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.state == "claimed"
        assert device.user_id is not None
        assert device.token_hash is not None
        hardware_id = device.hardware_id

    # Remove via web UI
    remove_resp = admin.post(
        f"/devices/{device_id}/remove", headers=ORIGIN, follow_redirects=False
    )
    assert remove_resp.status_code == 303
    loc = remove_resp.headers["location"]
    assert "entfernt" in loc
    assert "neu+gekoppelt" in loc or "neu gekoppelt" in loc

    # Device should be detached but row and config preserved
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.state == "pending"
        assert device.user_id is None
        assert device.token_hash is None
        assert device.token_prefix is None
        assert device.hardware_id == hardware_id
        assert device.label == "Wohnzimmer"
        assert device.config_version == 1
        assert device.config == {} or "pages" in (device.config or {})

        # Audit log entry
        audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "device.remove").order_by(AuditLog.at.desc())
        )
        assert audit is not None
        assert audit.actor_type == "user"
        assert audit.target == str(device_id)
        assert audit.meta["hardware_id"] == hardware_id
        assert audit.meta["label"] == "Wohnzimmer"

    # Device must not appear on dashboard (filters on user_id == user.id)
    dash = admin.get("/")
    assert dash.status_code == 200
    assert "Wohnzimmer" not in dash.text

    # Device can be claimed by anyone (including same owner)
    enroll_resp = client.post(
        "/api/v1/device/enroll",
        json={"hardware_id": hardware_id, "chip_model": "esp32-s3", "fw_version": "0.1.0"},
    )
    assert enroll_resp.status_code == 200
    new_code = enroll_resp.json()["code"]

    claim_resp = client.post(
        "/enroll", data={"code": new_code, "label": "Neu"}, headers=ORIGIN, follow_redirects=False
    )
    assert claim_resp.status_code == 303

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.state == "claimed"
        assert device.user_id is not None
        assert device.label == "Neu"


def test_rotate_audit_log_action_is_device_repair(client, admin):
    """Rotate writes audit action 'device.repair' (not the old 'device.token.rotate')."""
    device_id = _enroll_and_claim(admin)

    from sqlalchemy import select

    from app.db import session_scope
    from app.models import AuditLog

    admin.post(f"/devices/{device_id}/rotate", headers=ORIGIN, follow_redirects=False)

    with session_scope() as db:
        audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "device.repair").order_by(AuditLog.at.desc())
        )
        assert audit is not None
        assert audit.actor_type == "user"
        assert audit.target == str(device_id)

    # Old action should not be written
    with session_scope() as db:
        old_audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "device.token.rotate")
        )
        assert old_audit is None
