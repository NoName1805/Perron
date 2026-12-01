"""SQLAlchemy models — the schema in PLAN.md §4, portable across SQLite/Postgres.

Design notes that matter:

* `Device.config` is the whole per-device document (pages, widgets, schedule,
  locale). The firmware only knows "give me the frame for page *n*", so adding a
  widget is a config change, never a reflash.
* `config_version` is bumped on every save; the device compares it in the
  heartbeat and re-fetches when it changed (decision D8).
* Device tokens are stored as SHA-256 hashes only. The one exception is
  `EnrollmentCode.pending_token`: the freshly minted token has to survive until
  the device polls for it, then it is cleared. It lives for minutes, not days.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    Time,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def new_id() -> uuid.UUID:
    return uuid.uuid4()


# --------------------------------------------------------------------- users
class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[str] = mapped_column(String(16), default="user")  # admin | user
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    devices: Mapped[list[Device]] = relationship(
        back_populates="owner", foreign_keys="Device.user_id"
    )

    def __repr__(self) -> str:  # pragma: no cover - debug only
        return f"<User {self.email} ({self.role})>"


class Invite(Base):
    __tablename__ = "invites"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    email: Mapped[str | None] = mapped_column(String(255), default=None)
    role: Mapped[str] = mapped_column(String(16), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    used_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))


class Session(Base):
    """A logged-in browser session. The cookie holds the raw token."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(255), default=None)

    user: Mapped[User] = relationship()


# ------------------------------------------------------------------- devices
class Device(Base):
    __tablename__ = "devices"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    label: Mapped[str] = mapped_column(String(120), default="")
    hardware_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    chip_model: Mapped[str] = mapped_column(String(64), default="")
    fw_version: Mapped[str] = mapped_column(String(32), default="")

    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    token_prefix: Mapped[str | None] = mapped_column(String(8), default=None)
    state: Mapped[str] = mapped_column(
        String(16), default="pending"
    )  # pending|claimed|revoked|lost

    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config_version: Mapped[int] = mapped_column(Integer, default=1)

    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_battery_mv: Mapped[int | None] = mapped_column(Integer, default=None)
    last_rssi: Mapped[int | None] = mapped_column(Integer, default=None)
    last_wake_reason: Mapped[str | None] = mapped_column(String(32), default=None)
    last_frame_etag: Mapped[str | None] = mapped_column(String(32), default=None)
    last_fw_offer: Mapped[str | None] = mapped_column(String(32), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    paired_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))

    owner: Mapped[User | None] = relationship(
        back_populates="devices", foreign_keys="Device.user_id"
    )

    __table_args__ = (Index("ix_devices_owner_state", "user_id", "state"),)


class EnrollmentCode(Base):
    """Short-lived pairing code. The device shows it, the user types it in."""

    __tablename__ = "enrollment_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    device_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(8), unique=True, index=True)
    poll_token_hash: Mapped[str] = mapped_column(String(64), index=True)
    # the raw device token, held only until the device polls for it, then cleared
    pending_token: Mapped[str | None] = mapped_column(String(64), default=None)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    claimed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    device: Mapped[Device] = relationship()


# --------------------------------------------------------------------- plans
class Plan(Base):
    """A planned train to catch — the 'Zahnarzt 18:40' card."""

    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    device_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(120))
    source_id: Mapped[str] = mapped_column(String(32), default="wl")
    stop_id: Mapped[str] = mapped_column(String(64))
    stop_name: Mapped[str] = mapped_column(String(120), default="")
    # A route plan: where you are going and how long the ride takes. Empty on a
    # "catch this train" plan, which only knows the origin and the line.
    dest_stop_id: Mapped[str] = mapped_column(String(64), default="")
    dest_name: Mapped[str] = mapped_column(String(120), default="")
    ride_min: Mapped[int] = mapped_column(Integer, default=0)
    walk_min: Mapped[int] = mapped_column(Integer, default=0)
    line: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str | None] = mapped_column(String(120), default=None)
    target_time: Mapped[time] = mapped_column(Time)
    target_date: Mapped[date | None] = mapped_column(Date, default=None)
    weekdays: Mapped[list[int] | None] = mapped_column(JSON, default=None)
    lead_minutes: Mapped[int] = mapped_column(Integer, default=10)
    warns_before_minutes: Mapped[int] = mapped_column(Integer, default=60)
    mode: Mapped[str] = mapped_column(String(16), default="catch")  # catch | leave_by
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # catch-engine state, so the sweeper can log transitions (and not spam)
    last_phase: Mapped[str | None] = mapped_column(String(16), default=None)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str] = mapped_column(Text, default="")

    device: Mapped[Device] = relationship()

    @property
    def leave_at(self) -> time:
        """Clock time to walk out — arrival minus the walk and the ride."""
        base = datetime.combine(date.today(), self.target_time)
        return (base - timedelta(minutes=int(self.lead_minutes or 0))).time()


class PlanEvent(Base):
    """What the catch engine actually did — one row per phase transition."""

    __tablename__ = "plan_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("plans.id", ondelete="CASCADE"), index=True
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    kind: Mapped[str] = mapped_column(String(16))  # approach|action|now|missed|completed
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)

    plan: Mapped[Plan] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor_type: Mapped[str] = mapped_column(String(16), default="system")  # user|device|system
    actor_id: Mapped[str | None] = mapped_column(String(64), default=None)
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(120), default=None)
    ip: Mapped[str | None] = mapped_column(String(64), default=None)
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)


# ------------------------------------------------------------------ helpers
def bump_config(device: Device, config: dict[str, Any]) -> None:
    """Replace the device document and bump its version (D8)."""
    device.config = config
    device.config_version = int(device.config_version or 0) + 1


def device_page(device: Device, page_key: str | None) -> dict[str, Any] | None:
    """Resolve a page from a device document, or None."""
    pages = list((device.config or {}).get("pages") or [])
    if not pages:
        return None
    if page_key is None:
        return pages[0]
    for page in pages:
        if str(page.get("id")) == page_key:
            return page
    if page_key.isdigit() and int(page_key) < len(pages):
        return pages[int(page_key)]
    return None


__all__ = [
    "AuditLog",
    "Device",
    "EnrollmentCode",
    "Invite",
    "Plan",
    "PlanEvent",
    "Session",
    "SmallInteger",
    "User",
    "bump_config",
    "device_page",
    "new_id",
    "utcnow",
]


# ------------------------------------------------------------------- passkeys
class Passkey(Base):
    """A WebAuthn credential — one row per passkey a user has registered.

    `credential_id` is stored base64url-encoded (not bytes) so the same row is
    readable in `psql` and SQLite alike, and so the value can be compared to what
    the browser hands back without a decode step in every code path.

    `public_key` is the raw COSE key bytes the authenticator returned; the sign
    counter is kept because a clone of a non-synced (hardware) authenticator
    shows up as a counter that does not advance.
    """

    __tablename__ = "passkeys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    credential_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    transports: Mapped[str] = mapped_column(String(80), default="")
    aaguid: Mapped[str] = mapped_column(String(36), default="")
    name: Mapped[str] = mapped_column(String(60), default="Passkey")
    # synced passkeys (iCloud Keychain, Google Password Manager) set these; they
    # cannot be relied on for "this is the same device" but are worth showing
    backup_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    backup_state: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    user: Mapped[User] = relationship()


class WebauthnChallenge(Base):
    """A pending WebAuthn challenge.

    Kept in the database rather than in memory so a restart (or a second worker)
    between "options" and "verify" does not silently break the ceremony. Rows are
    single-use and short-lived; `webauthn_purge()` deletes the expired ones.
    """

    __tablename__ = "webauthn_challenges"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16))  # register | login
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), default=None
    )
    challenge: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
