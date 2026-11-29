"""Passkeys (WebAuthn) — registration and login.

Why passkeys here at all: the account exists to own a board on a wall, and the
thing that owns it is almost always a phone. A passkey means that phone's Face ID
or fingerprint *is* the login — no password to type on a 6" keyboard at the wall,
and nothing phishable to steal.

Design notes:

* **Discoverable, usernameless login.** The login page's "Mit Passkey anmelden"
  button asks the server for options with an *empty* `allowCredentials`, so the
  phone offers the passkey it has for `board.example.org` without the user typing an
  email first. Apple and Android both create resident keys by default, so this
  works with the passkey iCloud Keychain/Google already hold.
* **Challenges live in the database** (`WebauthnChallenge`), single-use, 5 min.
  An in-process dict would break on restart or a second uvicorn worker.
* **RP ID and origin come from settings** (`PERRON_BASE_URL`), so the same code
  works for `board.example.org` in production and `http://localhost:8099` on a desk
  (localhost *is* a secure context, so passkeys are testable).
* The password stays as the fallback — losing a phone must never lock anyone out
  of their own board.
"""

from __future__ import annotations

import base64
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as OrmSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.config import settings
from app.models import Passkey, User, WebauthnChallenge

log = logging.getLogger(__name__)

CHALLENGE_TTL = timedelta(minutes=5)


class PasskeyError(Exception):
    """A ceremony failed for a reason worth showing the user."""


@dataclass
class LoginResult:
    user: User
    passkey: Passkey


# ------------------------------------------------------------------- helpers
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _transports(value: Any) -> list[AuthenticatorTransport]:
    out: list[AuthenticatorTransport] = []
    for item in value or []:
        try:
            out.append(AuthenticatorTransport(item))
        except ValueError:  # an authenticator inventing a transport is not fatal
            continue
    return out


def _store_challenge(db: OrmSession, kind: str, challenge: bytes, user_id: Any = None) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    db.execute(delete(WebauthnChallenge).where(WebauthnChallenge.expires_at < now))
    db.add(
        WebauthnChallenge(
            kind=kind,
            user_id=user_id,
            challenge=_b64(challenge),
            expires_at=now + CHALLENGE_TTL,
        )
    )
    db.commit()


def _take_challenge(db: OrmSession, kind: str, user_id: Any = None) -> bytes:
    """Pop the most recent live challenge for this ceremony.

    `user_id` is only used for *registration*, where the challenge is bound to the
    logged-in account. A login challenge is deliberately anonymous: the whole
    point of a usernameless login is that the server does not know who is coming
    until the assertion names a credential. Filtering the login challenge by the
    user id (looked up from the credential *afterwards*) matched nothing and
    produced a permanent "challenge expired" — found 2026-11-25 when a user's
    Apple passkey could not sign in.
    """
    now = datetime.now(UTC).replace(microsecond=0)
    stmt = (
        select(WebauthnChallenge)
        .where(WebauthnChallenge.kind == kind)
        .where(WebauthnChallenge.expires_at >= now)
        .order_by(WebauthnChallenge.created_at.desc())
        .limit(1)
    )
    if kind == "register" and user_id is not None:
        stmt = stmt.where(WebauthnChallenge.user_id == user_id)
    row = db.scalar(stmt)
    if row is None:
        raise PasskeyError("challenge_expired")
    raw = _unb64(row.challenge)
    db.delete(row)
    db.commit()
    return raw


# -------------------------------------------------------------- registration
def registration_options(db: OrmSession, user: User) -> dict[str, Any]:
    """Options for `navigator.credentials.create()`.

    `exclude_credentials` lists what the account already has, so a phone that is
    already registered says "already added" instead of silently creating a second
    credential nobody will ever pick.
    """
    existing = list(db.scalars(select(Passkey).where(Passkey.user_id == user.id)))
    options = generate_registration_options(
        rp_id=settings().rp_id,
        rp_name=settings().webauthn_rp_name,
        user_id=user.id.bytes,
        user_name=user.email,
        user_display_name=user.display_name or user.email,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=_unb64(pk.credential_id)) for pk in existing
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    _store_challenge(db, "register", options.challenge, user.id)
    return json.loads(options_to_json(options))


def finish_registration(
    db: OrmSession, user: User, credential: dict[str, Any], name: str = ""
) -> Passkey:
    challenge = _take_challenge(db, "register", user.id)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings().rp_id,
            expected_origin=settings().rp_origin,
            require_user_verification=False,
        )
    except Exception as exc:  # the library raises a family of exceptions
        log.warning("passkey registration rejected: %s", exc)
        raise PasskeyError("registration_failed") from exc

    credential_id = _b64(verified.credential_id)
    if db.scalar(select(Passkey).where(Passkey.credential_id == credential_id)) is not None:
        raise PasskeyError("already_registered")

    pk = Passkey(
        user_id=user.id,
        credential_id=credential_id,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count or 0,
        transports=",".join(
            str(t) for t in _transports(credential.get("response", {}).get("transports"))
        ),
        aaguid=str(getattr(verified, "aaguid", "") or ""),
        name=(name or "Passkey")[:60],
        backup_eligible=bool(getattr(verified, "credential_backed_up", False)),
        backup_state=bool(getattr(verified, "credential_backed_up", False)),
    )
    db.add(pk)
    db.commit()
    db.refresh(pk)
    log.info("passkey registered for %s (%s)", user.email, pk.name)
    return pk


# --------------------------------------------------------------------- login
def authentication_options(db: OrmSession, email: str | None = None) -> dict[str, Any]:
    """Options for `navigator.credentials.get()`.

    With an email we can narrow the choice to that account's passkeys; without
    one we ask for a discoverable credential ("usernameless"), which is what makes
    the login page a single button.
    """
    allow: list[PublicKeyCredentialDescriptor] = []
    user_id = None
    if email:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is not None:
            user_id = user.id
            for pk in db.scalars(select(Passkey).where(Passkey.user_id == user.id)):
                allow.append(
                    PublicKeyCredentialDescriptor(id=_unb64(pk.credential_id),
                                                  transports=_transports(pk.transports.split(",")))
                )

    options = generate_authentication_options(
        rp_id=settings().rp_id,
        allow_credentials=allow,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    _store_challenge(db, "login", options.challenge, user_id)
    return json.loads(options_to_json(options))


def finish_authentication(db: OrmSession, credential: dict[str, Any]) -> LoginResult:
    raw_id = credential.get("rawId") or credential.get("id") or ""
    pk = db.scalar(select(Passkey).where(Passkey.credential_id == str(raw_id)))
    if pk is None:
        raise PasskeyError("unknown_passkey")

    challenge = _take_challenge(db, "login")  # anonymous by design, see above
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings().rp_id,
            expected_origin=settings().rp_origin,
            credential_public_key=pk.public_key,
            credential_current_sign_count=pk.sign_count,
            require_user_verification=False,
        )
    except Exception as exc:
        log.warning("passkey login rejected for %s: %s", pk.name, exc)
        raise PasskeyError("authentication_failed") from exc

    user = db.get(User, pk.user_id)
    if user is None or not user.is_active:
        raise PasskeyError("account_inactive")

    pk.sign_count = verified.new_sign_count or pk.sign_count
    pk.last_used_at = datetime.now(UTC).replace(microsecond=0)
    db.add(pk)
    db.commit()
    log.info("passkey login: %s via %s", user.email, pk.name)
    return LoginResult(user=user, passkey=pk)


# ------------------------------------------------------------------ listing
def list_for_user(db: OrmSession, user: User) -> list[Passkey]:
    return list(
        db.scalars(select(Passkey).where(Passkey.user_id == user.id).order_by(Passkey.created_at))
    )


def delete_passkey(db: OrmSession, user: User, passkey_id: str) -> bool:
    import uuid as _uuid

    try:
        key = _uuid.UUID(str(passkey_id))
    except ValueError:
        return False
    pk = db.get(Passkey, key)
    if pk is None or pk.user_id != user.id:
        return False
    db.delete(pk)
    db.commit()
    log.info("passkey removed for %s (%s)", user.email, pk.name)
    return True


def purge_expired(db: OrmSession) -> int:
    now = datetime.now(UTC).replace(microsecond=0)
    result = db.execute(delete(WebauthnChallenge).where(WebauthnChallenge.expires_at < now))
    db.commit()
    return int(result.rowcount or 0)


def random_name(prefix: str = "Passkey") -> str:
    return f"{prefix} {secrets.token_hex(2)}"


__all__ = [
    "LoginResult",
    "PasskeyError",
    "authentication_options",
    "delete_passkey",
    "finish_authentication",
    "finish_registration",
    "list_for_user",
    "purge_expired",
    "registration_options",
]
