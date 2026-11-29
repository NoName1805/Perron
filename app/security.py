"""Passwords, tokens, CSRF.

* Passwords: Argon2id (memory 64 MiB, 3 iterations) — the OWASP baseline.
* Session cookies: opaque 32-byte tokens, stored as SHA-256 in the database, so
  a database leak does not hand out live sessions. Revocable by deleting a row.
* Device tokens: 24 bytes, shown once as `p_…`, stored hashed.
* Enrollment codes: 8 characters from an unambiguous alphabet (no O/0, I/1).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher: Final = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, hash_len=32)

# 8 chars, ~40 bits, and no visually ambiguous characters — read off an e-ink
# panel and typed into a phone, so "O" vs "0" matters.
CODE_ALPHABET: Final = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH: Final = 8
TOKEN_PREFIX: Final = "p_"

SESSION_COOKIE: Final = "perron_session"
CSRF_HEADER: Final = "x-csrf-token"
CSRF_FORM_FIELD: Final = "csrf_token"


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


# --------------------------------------------------------------------- tokens
def new_token(nbytes: int = 32, prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(nbytes)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def new_enrollment_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def new_invite_code() -> str:
    """12 characters, ~59 bits — an invite should not be guessable."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))


def normalize_code(code: str) -> str:
    """Accept 'abcd-efgh', 'ABCD EFGH' or 'abcdefgh' — people type all three."""
    cleaned = "".join(ch for ch in code.upper() if ch in CODE_ALPHABET)
    return cleaned


def mask_token(token: str) -> str:
    return f"{token[:6]}…{token[-4:]}"


def password_problems(password: str) -> list[str]:
    """Cheap, honest policy: length beats symbol soup."""
    problems = []
    if len(password) < 12:
        problems.append("password.min_length")
    if password.lower() in {"password12", "1234567890", "perron1234"}:
        problems.append("password.too_common")
    if len(set(password)) < 4:
        problems.append("password.too_repetitive")
    return problems


__all__ = [
    "CODE_ALPHABET",
    "CSRF_FORM_FIELD",
    "CSRF_HEADER",
    "SESSION_COOKIE",
    "TOKEN_PREFIX",
    "constant_time_eq",
    "hash_password",
    "mask_token",
    "needs_rehash",
    "new_enrollment_code",
    "new_invite_code",
    "new_token",
    "normalize_code",
    "password_problems",
    "sha256",
    "string",
    "verify_password",
]
