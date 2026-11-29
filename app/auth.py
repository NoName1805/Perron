"""Sessions, the current-user dependency, CSRF and login throttling.

Cookie sessions are opaque tokens in the database: logout really revokes, and a
stolen dump of the `sessions` table contains no usable cookie.

CSRF: every session carries a token; forms post it in a hidden field and HTMX
requests send it in `X-CSRF-Token`. Both are checked on every unsafe method.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.config import settings
from app.db import get_db
from app.models import AuditLog, User
from app.models import Session as SessionRow
from app.security import (
    CSRF_FORM_FIELD,
    CSRF_HEADER,
    SESSION_COOKIE,
    constant_time_eq,
    new_token,
    sha256,
    verify_password,
)

log = logging.getLogger(__name__)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def _session_lifetime() -> timedelta:
    return timedelta(days=settings().session_absolute_days)


# ------------------------------------------------------------------ throttling
class LoginThrottle:
    """In-memory sliding window: 5 failures per 15 min per (ip, email).

    Deliberately in-process: one small app, one process. If we ever run several
    workers, this moves to Redis or a table — noted in docs/SECURITY.md.
    """

    def __init__(self, limit: int = 5, window_s: int = 900, lockout_s: int = 900) -> None:
        self.limit = limit
        self.window_s = window_s
        self.lockout_s = lockout_s
        self._fails: dict[str, deque[float]] = defaultdict(deque)
        self._locked_until: dict[str, float] = {}

    def _key(self, ip: str, email: str) -> str:
        return f"{ip}|{email.lower()}"

    def locked(self, ip: str, email: str) -> int:
        """Seconds remaining in a lockout, or 0."""
        until = self._locked_until.get(self._key(ip, email))
        if not until:
            return 0
        remaining = int(until - time.monotonic())
        if remaining <= 0:
            self._locked_until.pop(self._key(ip, email), None)
            return 0
        return remaining

    def fail(self, ip: str, email: str) -> None:
        key = self._key(ip, email)
        now = time.monotonic()
        q = self._fails[key]
        q.append(now)
        while q and now - q[0] > self.window_s:
            q.popleft()
        if len(q) >= self.limit:
            self._locked_until[key] = now + self.lockout_s
            q.clear()

    def success(self, ip: str, email: str) -> None:
        self._fails.pop(self._key(ip, email), None)
        self._locked_until.pop(self._key(ip, email), None)


throttle = LoginThrottle()


# --------------------------------------------------------------------- sessions
def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def start_session(
    db: OrmSession,
    user: User,
    *,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[SessionRow, str]:
    """Create a session row and return (row, raw cookie token)."""
    raw = new_token(32)
    row = SessionRow(
        user_id=user.id,
        token_hash=sha256(raw),
        csrf_token=new_token(16),
        expires_at=_now() + _session_lifetime(),
        ip=ip,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(row)
    user.last_login_at = _now()
    db.add(
        AuditLog(
            actor_type="user",
            actor_id=str(user.id),
            action="login",
            target=user.email,
            ip=ip,
            meta={"ua": (user_agent or "")[:120]},
        )
    )
    db.commit()
    return row, raw


def end_session(db: OrmSession, raw_cookie: str | None, *, ip: str | None = None) -> None:
    if not raw_cookie:
        return
    row = db.scalar(select(SessionRow).where(SessionRow.token_hash == sha256(raw_cookie)))
    if row:
        db.add(AuditLog(actor_type="user", actor_id=str(row.user_id), action="logout", ip=ip))
        db.delete(row)
        db.commit()


def set_session_cookie(response: Response, raw: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=int(_session_lifetime().total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings().secure_cookies,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def session_from_cookie(db: OrmSession, raw: str | None) -> SessionRow | None:
    if not raw:
        return None
    row = db.scalar(select(SessionRow).where(SessionRow.token_hash == sha256(raw)))
    if row is None:
        return None
    now = _now()

    def aware(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    absolute = aware(row.expires_at) or now
    idle_deadline = (aware(row.last_seen_at) or now) + timedelta(
        hours=settings().session_idle_hours
    )
    if absolute <= now or idle_deadline <= now:
        db.delete(row)  # absolute expiry or abandoned session
        db.commit()
        return None
    row.last_seen_at = now
    db.commit()
    return row


# ------------------------------------------------------------------ dependencies
def current_user(request: Request, db: Annotated[OrmSession, Depends(get_db)]) -> User | None:
    raw = request.cookies.get(SESSION_COOKIE)
    row = session_from_cookie(db, raw)
    if row is None:
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    request.state.session_row = row
    return user


def require_user(request: Request, db: Annotated[OrmSession, Depends(get_db)]) -> User:
    user = current_user(request, db)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="login required")
    return user


def require_admin(user: Annotated[User, Depends(require_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin only")
    return user


# ------------------------------------------------------------------------- CSRF
def csrf_ok(request: Request, form_token: str | None = None) -> bool:
    row = getattr(request.state, "session_row", None)
    if row is None:
        return False
    sent = form_token or request.headers.get(CSRF_HEADER) or request.query_params.get("csrf")
    return bool(sent) and constant_time_eq(sent, row.csrf_token)


def csrf_token(request: Request) -> str:
    row = getattr(request.state, "session_row", None)
    return row.csrf_token if row else ""


def require_csrf(request: Request, form_token: str | None = None) -> None:
    if request.method.upper() in SAFE_METHODS:
        return
    if not csrf_ok(request, form_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="csrf token missing")


def client_ip(request: Request) -> str:
    """Real client IP. X-Forwarded-For is only trusted behind our own proxy —
    otherwise any client could pick its own rate-limit bucket."""
    if settings().trust_proxy:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


def try_login(db: OrmSession, email: str, password: str, ip: str) -> User | None:
    """Verify credentials with throttling. Returns the user or None."""
    if throttle.locked(ip, email):
        return None
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        throttle.fail(ip, email)
        return None
    throttle.success(ip, email)
    return user


__all__ = [
    "CSRF_FORM_FIELD",
    "LoginThrottle",
    "clear_session_cookie",
    "client_ip",
    "csrf_ok",
    "csrf_token",
    "current_user",
    "end_session",
    "require_admin",
    "require_csrf",
    "require_user",
    "session_from_cookie",
    "set_session_cookie",
    "start_session",
    "throttle",
    "try_login",
]
