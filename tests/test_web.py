"""Password hashing, tokens, codes and the web UI flows they protect."""

from __future__ import annotations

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
