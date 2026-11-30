"""Passkey error paths, without an authenticator.

The happy path needs a phone; the branches that decide what a user sees when
something goes wrong do not. These cover the ceremony failures that end in a
JSON error instead of a traceback: no challenge, a challenge that was already
consumed, an unknown credential, a credential that fails verification, and a
passkey that belongs to somebody else.
"""

from __future__ import annotations

import uuid

from app.db import session_scope
from app.models import Passkey, User, WebauthnChallenge

ORIGIN = {"origin": "http://testserver"}


def _challenges() -> list[WebauthnChallenge]:
    with session_scope() as db:
        return list(db.query(WebauthnChallenge))


def test_registration_options_are_returned_with_a_stored_challenge(admin):
    response = admin.post("/account/passkey/options", headers=ORIGIN)

    assert response.status_code == 200
    body = response.json()
    assert body["challenge"]
    assert body["rp"]["name"]
    assert len(_challenges()) == 1


def test_a_second_verify_without_new_options_says_the_challenge_expired(admin):
    admin.post("/account/passkey/options", headers=ORIGIN)

    first = admin.post("/account/passkey/verify", json={"credential": {}}, headers=ORIGIN)
    second = admin.post("/account/passkey/verify", json={"credential": {}}, headers=ORIGIN)

    assert first.status_code == 400
    assert first.json()["ok"] is False
    assert second.status_code == 400
    assert second.json()["error"] == "challenge_expired"


def test_login_options_for_an_unknown_email_still_ask_for_a_discoverable_key(client):
    response = client.post("/login/passkey/options",
                           json={"email": "niemand@example.com"})

    assert response.status_code == 200
    body = response.json()
    assert body["challenge"]
    assert body.get("allowCredentials") in (None, [])


def test_an_unknown_credential_is_401(client):
    response = client.post("/login/passkey/verify", json={"credential": {"rawId": "nope"}})

    assert response.status_code == 401
    assert response.json()["error"] == "unknown_passkey"


def test_a_known_credential_with_a_bad_signature_is_401(admin):
    """The row exists, the assertion does not verify: the branch must not 500."""
    admin.post("/login/passkey/options", json={})
    with session_scope() as db:
        user = db.query(User).filter(User.email == "admin@example.com").one()
        db.add(Passkey(user_id=user.id, credential_id="known-but-bogus",
                       public_key=b"\x00" * 32, sign_count=0, transports="",
                       aaguid="", name="Test", backup_eligible=False, backup_state=False))
        db.commit()

    response = admin.post("/login/passkey/verify",
                          json={"credential": {"rawId": "known-but-bogus", "response": {}}})

    assert response.status_code == 401
    assert response.json()["error"] == "authentication_failed"


def test_deleting_someone_elses_passkey_is_refused(admin):
    with session_scope() as db:
        other = User(email="other@example.com", password_hash="x", role="user")
        db.add(other)
        db.flush()
        pk = Passkey(user_id=other.id, credential_id="not-mine", public_key=b"\x00" * 32,
                     sign_count=0, transports="", aaguid="", name="Other",
                     backup_eligible=False, backup_state=False)
        db.add(pk)
        db.commit()
        pk_id = str(pk.id)

    response = admin.post(f"/account/passkey/{uuid.UUID(pk_id)}/delete", headers=ORIGIN,
                          follow_redirects=False)

    assert response.status_code == 303
    assert "err=" in response.headers["location"]