"""Device pairing — the state machine behind "match this board to my account".

Flow (decision D7):

    device boots, no token
      POST /api/v1/device/enroll {hardware_id}     → {code, poll_token}
      device shows  CODE  on the panel and polls
      user opens the web app, types the code       → device claimed by user
      device polls again                           → {status: claimed, device_token}
      device stores the token in NVS, done

Nothing is hardcoded: the code is minted per device, expires in 15 minutes and
can only be claimed once. The device token is delivered exactly once — the
server keeps only its hash afterwards.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.config import settings
from app.models import AuditLog, Device, EnrollmentCode, User
from app.security import (
    TOKEN_PREFIX,
    new_enrollment_code,
    new_token,
    normalize_code,
    sha256,
)

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass
class EnrollmentStart:
    device: Device
    code: str
    poll_token: str
    expires_at: datetime


class EnrollmentError(Exception):
    """Raised with a stable code the API can translate."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


# --------------------------------------------------------------------- start
def start_enrollment(
    db: OrmSession,
    *,
    hardware_id: str,
    chip_model: str = "",
    fw_version: str = "",
    ip: str | None = None,
    label: str = "",
) -> EnrollmentStart:
    """Register (or re-register) a device and mint a pairing code."""
    hardware_id = hardware_id.strip()
    if not hardware_id:
        raise EnrollmentError("hardware_id_missing", "hardware_id is required")

    device = db.scalar(select(Device).where(Device.hardware_id == hardware_id))
    if device is None:
        device = Device(hardware_id=hardware_id, label="", state="pending", config={})
        db.add(device)
        db.flush()
    elif device.state == "claimed":
        # Re-enrollment of a claimed device is a deliberate act: the owner must
        # reset it first. Otherwise anyone with the MAC could steal a board.
        raise EnrollmentError("already_claimed", "device is already paired")

    device.chip_model = chip_model or device.chip_model
    device.fw_version = fw_version or device.fw_version
    # the name typed into the board's captive portal becomes its first label;
    # a label the owner set in the web UI is never overwritten by it
    if label and not (device.label or "").strip():
        device.label = label.strip()[:120]

    # one live code per device
    for old in db.scalars(
        select(EnrollmentCode).where(
            EnrollmentCode.device_id == device.id, EnrollmentCode.claimed_at.is_(None)
        )
    ):
        db.delete(old)

    expires_at = _now() + timedelta(minutes=settings().enrollment_ttl_minutes)
    code = new_enrollment_code()
    while db.scalar(select(EnrollmentCode).where(EnrollmentCode.code == code)):
        code = new_enrollment_code()

    poll_token = new_token(24, prefix="e_")
    db.add(
        EnrollmentCode(
            device_id=device.id,
            code=code,
            poll_token_hash=sha256(poll_token),
            expires_at=expires_at,
        )
    )
    db.add(
        AuditLog(
            actor_type="device",
            actor_id=hardware_id,
            action="enroll.start",
            target=code,
            ip=ip,
        )
    )
    db.commit()
    log.info("enrollment started for %s (%s)", hardware_id, code)
    return EnrollmentStart(device=device, code=code, poll_token=poll_token, expires_at=expires_at)


# ---------------------------------------------------------------------- poll
@dataclass
class EnrollmentPoll:
    status: str  # pending | claimed | expired | unknown
    device_token: str | None = None
    device_id: str | None = None
    label: str | None = None
    config_version: int | None = None
    expires_in: int = 0


def poll_enrollment(db: OrmSession, poll_token: str) -> EnrollmentPoll:
    row = db.scalar(
        select(EnrollmentCode).where(EnrollmentCode.poll_token_hash == sha256(poll_token))
    )
    if row is None:
        return EnrollmentPoll(status="unknown")

    now = _now()
    expires = _aware(row.expires_at) or now
    if row.claimed_at is None and expires <= now:
        return EnrollmentPoll(status="expired")

    device = db.get(Device, row.device_id)
    if row.claimed_at is None or device is None:
        return EnrollmentPoll(
            status="pending", expires_in=max(0, int((expires - now).total_seconds()))
        )

    if device.state == "revoked":
        return EnrollmentPoll(status="revoked")

    # Deliver the token exactly once, then forget it.
    token = row.pending_token
    if token:
        row.pending_token = None
        db.commit()

    return EnrollmentPoll(
        status="claimed",
        device_token=token,
        device_id=str(device.id),
        label=device.label,
        config_version=device.config_version,
    )


# --------------------------------------------------------------------- claim
@dataclass
class ClaimResult:
    device: Device
    token_prefix: str


def claim_enrollment(
    db: OrmSession,
    *,
    code: str,
    user: User,
    label: str = "",
    ip: str | None = None,
) -> ClaimResult:
    """Called from the web UI when the user types the code shown on the panel."""
    normalized = normalize_code(code)
    if not normalized:
        raise EnrollmentError("code_invalid", "that is not a pairing code")

    row = db.scalar(select(EnrollmentCode).where(EnrollmentCode.code == normalized))
    if row is None:
        raise EnrollmentError("code_unknown", "unknown pairing code")

    now = _now()
    expires = _aware(row.expires_at) or now
    if row.claimed_at is not None:
        raise EnrollmentError("code_used", "this code was already used")
    if expires <= now:
        raise EnrollmentError("code_expired", "this code expired — restart the device")

    device = db.get(Device, row.device_id)
    if device is None:
        raise EnrollmentError("device_missing", "device not found")
    if device.state == "claimed":
        raise EnrollmentError("already_claimed", "device is already paired")

    raw_token = new_token(24, prefix=TOKEN_PREFIX)
    device.token_hash = sha256(raw_token)
    device.token_prefix = raw_token[:8]
    device.state = "claimed"
    device.user_id = user.id
    device.label = (label or device.label or "Perron").strip()[:120]
    device.claimed_at = now
    device.paired_by = user.id

    # seed the device with a usable default page if it has none
    if not (device.config or {}).get("pages"):
        device.config = default_device_config(device.label)
        device.config_version = 1

    row.claimed_at = now
    row.claimed_by = user.id
    row.pending_token = raw_token

    db.add(
        AuditLog(
            actor_type="user",
            actor_id=str(user.id),
            action="device.claim",
            target=str(device.id),
            ip=ip,
            meta={"hardware_id": device.hardware_id, "label": device.label},
        )
    )
    db.commit()
    log.info("device %s claimed by %s", device.hardware_id, user.email)
    return ClaimResult(device=device, token_prefix=raw_token[:8])


# -------------------------------------------------------------------- config
def default_device_config(label: str = "Perron") -> dict:
    """A board that works on first boot: one page, one station, no surprises."""
    return {
        "schema": 3,
        "pages": [
            {
                "id": "home",
                "name": "Zuhause",
                "layout": "board",
                "widgets": [
                    {
                        "slot": "main",
                        "type": "transit.monitor",
                        "options": {
                            "watch": [
                                {
                                    "source": "wl",
                                    "stop_id": "60200916",
                                    "label": "Nestroyplatz",
                                    "lines": ["U1"],
                                    "rows": 4,
                                }
                            ]
                        },
                    },
                    {"slot": "footer", "type": "system.status", "options": {}},
                ],
            }
        ],
        "schedule": {"power": "usb", "refresh_s": 60},
        "locale": "de",
        "label": label,
    }


def rotate_device_token(db: OrmSession, device: Device, *, user: User | None = None) -> None:
    """Reset a device for re-pairing.

    The old token is revoked immediately. The device is set to "pending" so
    start_enrollment() can issue a fresh pairing code. The board must be
    restarted and the new code entered in the web UI — there is no way to push
    a token to a device that does not already hold a valid one.

    Ownership (user_id), config, and the audit trail are preserved.
    """
    # Revoke the old credential — the board can never receive a new one
    # without going through the enrollment flow again.
    device.token_hash = None
    device.token_prefix = None
    device.state = "pending"
    # user_id, config, config_version, claimed_at, paired_by all stay intact

    db.add(
        AuditLog(
            actor_type="user" if user else "system",
            actor_id=str(user.id) if user else None,
            action="device.repair",
            target=str(device.id),
        )
    )
    db.commit()


def revoke_device(db: OrmSession, device: Device, *, user: User | None = None) -> None:
    device.state = "revoked"
    device.token_hash = None
    device.token_prefix = None
    db.add(
        AuditLog(
            actor_type="user" if user else "system",
            actor_id=str(user.id) if user else None,
            action="device.revoke",
            target=str(device.id),
        )
    )
    db.commit()


def device_by_token(db: OrmSession, raw_token: str) -> Device | None:
    if not raw_token:
        return None
    device = db.scalar(select(Device).where(Device.token_hash == sha256(raw_token)))
    if device is None or device.state != "claimed":
        return None
    return device


__all__ = [
    "ClaimResult",
    "EnrollmentError",
    "EnrollmentPoll",
    "EnrollmentStart",
    "claim_enrollment",
    "default_device_config",
    "device_by_token",
    "poll_enrollment",
    "revoke_device",
    "rotate_device_token",
    "start_enrollment",
    "uuid",
]
