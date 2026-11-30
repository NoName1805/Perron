"""Device-facing API: enrollment, heartbeat, frames.

Everything here is called by the ESP32, never by a browser. Auth is a bearer
token in `Authorization: Bearer <token>`; the server stores only its hash.

    POST /api/v1/device/enroll            → {code, poll_token, expires_in}
    GET  /api/v1/device/enroll/poll       → {status, device_token?}
    POST /api/v1/device/heartbeat         → {config_version, next_wake_s, config?}
    GET  /api/v1/device/frame             → 26 928 raw bytes (ETag/304)
    GET  /api/v1/device/meta              → frame metadata, no bytes
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as OrmSession

from app.config import settings
from app.db import get_db
from app.device_auth import SignatureError
from app.device_auth import verify as verify_signature
from app.enrollment import (
    EnrollmentError,
    device_by_token,
    poll_enrollment,
    start_enrollment,
)
from app.models import AuditLog, Device, device_page
from app.plans_service import band_for_device, next_wake_for_band
from app.ratelimit import anon_limiter, device_limiter, enroll_limiter
from app.render import theme as board_theme
from app.render.canvas import BYTES_PER_ROW, HEIGHT, WIDTH
from app.runtime import runtime

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/device", tags=["device"])


# ------------------------------------------------------------------- auth
def bearer_token(authorization: Annotated[str | None, Header()] = None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


async def current_device(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    db: OrmSession = Depends(get_db),
) -> Device | None:
    """Bearer token + (optional/required) HMAC signature over the request."""
    token = bearer_token(authorization)
    if not token:
        return None
    device = device_by_token(db, token)
    if device is None:
        raise HTTPException(401, "invalid or revoked device token")
    try:
        await verify_signature(request, str(device.id), token)
    except SignatureError as exc:
        log.warning("device %s rejected: %s", device.hardware_id, exc.code)
        raise HTTPException(401, f"device auth: {exc.code}") from exc
    return device


# ------------------------------------------------------------------ models
class EnrollRequest(BaseModel):
    hardware_id: str = Field(min_length=4, max_length=64)
    chip_model: str = ""
    fw_version: str = ""
    # optional: the name typed into the captive portal, used as the initial label
    label: str = Field(default="", max_length=60)


class HeartbeatRequest(BaseModel):
    battery_mv: int | None = None
    rssi: int | None = None
    fw_version: str | None = None
    wake_reason: str | None = None
    frame_etag: str | None = None
    config_version: int | None = None
    uptime_s: int | None = None


# --------------------------------------------------------------- enrollment
@router.post("/enroll")
def enroll(
    body: EnrollRequest, request: Request, db: OrmSession = Depends(get_db)
) -> dict[str, Any]:
    """Mint a pairing code for a device that has no token yet."""
    ip = request.client.host if request.client else "?"
    allowed, retry = enroll_limiter.allow(f"enroll:{ip}")
    if not allowed:
        raise HTTPException(
            429, "too many enrollment attempts", headers={"Retry-After": str(retry)}
        )
    try:
        started = start_enrollment(
            db,
            hardware_id=body.hardware_id,
            chip_model=body.chip_model,
            fw_version=body.fw_version,
            ip=request.client.host if request.client else None,
            label=body.label,
        )
    except EnrollmentError as exc:
        code = 409 if exc.code == "already_claimed" else 400
        raise HTTPException(code, exc.code) from exc

    ttl = settings().enrollment_ttl_minutes * 60
    return {
        "code": started.code,
        "poll_token": started.poll_token,
        "expires_in": ttl,
        "enroll_url": f"{settings().base_url}/enroll",
        "device_id": str(started.device.id),
    }


class PollRequest(BaseModel):
    token: str = Field(min_length=8, max_length=128)


@router.post("/enroll/poll")
def enroll_poll(
    body: PollRequest,
    request: Request,
    db: OrmSession = Depends(get_db),
) -> dict[str, Any]:
    """Device asks 'did the user claim me yet?' and receives its token once.

    The poll token travels in the JSON body, never in the query string: query
    strings end up in HAProxy logs (finding A-15).
    """
    ip = request.client.host if request.client else "?"
    allowed, retry = enroll_limiter.allow(f"poll:{ip}")
    if not allowed:
        raise HTTPException(429, "too many polls", headers={"Retry-After": str(retry)})
    result = poll_enrollment(db, body.token)
    payload: dict[str, Any] = {"status": result.status}
    if result.status == "pending":
        payload["expires_in"] = result.expires_in
        payload["retry_in"] = 5
    elif result.status == "claimed":
        payload.update(
            {
                "device_id": result.device_id,
                "label": result.label,
                "config_version": result.config_version,
            }
        )
        if result.device_token:
            payload["device_token"] = result.device_token
            payload["token_delivered"] = True
    return payload


# --------------------------------------------------------------- heartbeat
def _next_wake_for(config: dict[str, Any]) -> int:
    schedule = config.get("schedule") or {}
    if str(schedule.get("power", "battery")) == "usb":
        return int(schedule.get("refresh_s", 60))
    return int(schedule.get("refresh_s", 300))


@router.post("/heartbeat")
def heartbeat(
    body: HeartbeatRequest,
    device: Annotated[Device | None, Depends(current_device)],
    db: OrmSession = Depends(get_db),
) -> dict[str, Any]:
    if device is None:
        raise HTTPException(401, "device token required")
    allowed, retry = device_limiter.allow(f"dev:{device.id}")
    if not allowed:
        raise HTTPException(429, "too many heartbeats", headers={"Retry-After": str(retry)})

    now = datetime.now(UTC).replace(microsecond=0)
    device.last_seen_at = now
    # A board that cannot measure its cell (this hardware has no divider) sends no
    # battery_mv at all. Keeping the last number would show a voltage that nobody
    # measured — the exact lie the 6.12 V was. So absence clears it.
    device.last_battery_mv = body.battery_mv or None
    if body.rssi is not None:
        device.last_rssi = body.rssi
    if body.fw_version:
        device.fw_version = body.fw_version
    if body.wake_reason:
        device.last_wake_reason = body.wake_reason[:32]
    if body.frame_etag:
        device.last_frame_etag = body.frame_etag[:32]

    config = device.config or {}
    changed = body.config_version is None or body.config_version != device.config_version
    db.commit()

    band, evaluation, _plan = band_for_device(
        db, device.id, now=runtime.now(), locale=config.get("locale") or "de"
    )

    payload: dict[str, Any] = {
        "ok": True,
        "config_version": device.config_version,
        "config_changed": changed,
        "next_wake_s": next_wake_for_band(evaluation, _next_wake_for(config)),
        # A board on mains power can keep the panel alive between wakes and use
        # the partial waveform (no black flash). On battery that would cost the
        # panel's idle current all night, so the server decides and tells it.
        "epd_partial": str((config.get("schedule") or {}).get("power", "battery")) == "usb",
        "server_time": int(now.timestamp()),
        "timezone": config.get("timezone") or settings().timezone,
        "locale": config.get("locale") or settings().default_locale,
        "pages": len(config.get("pages") or []),
    }
    if band:
        payload["plan"] = {
            "phase": band["phase"],
            "title": band["plan"]["title"],
            "go_minutes": band["plan"]["go_minutes"],
        }
    if changed:
        payload["config"] = config
    return payload


# -------------------------------------------------------------------- frame
def _resolve_page(
    device: Device, page_key: str | None, skip: int = 0
) -> tuple[str | None, dict[str, Any] | None]:
    """Which page to render, and the rotation those pages are on (if any).

    Rotation is **stateless**: the page is a function of the wall clock, so it
    needs no per-device state, survives restarts, and cannot drift. With
    `dwell_s = 60` and three pages, page 0 shows during even minutes :00–:59 of
    each 3-minute cycle, page 1 during the next minute, and so on.

    An explicit `?page=` from the device still wins — that is how a single page
    gets pinned for debugging, and how old firmware (which sends a slug from NVS)
    keeps working unchanged.
    """
    if page_key is not None:
        return page_key, None
    config = device.config or {}
    pages = list(config.get("pages") or [])
    rotation = config.get("rotation") or {}
    if not pages or not rotation.get("enabled") or len(pages) < 2:
        return None, None
    dwell = max(20, int(rotation.get("dwell_s") or 60))
    # `skip` is the board's manual nudge ("MENU pressed"): it shifts the stateless
    # clock index, so a press shows the next page *now* and keeps the order
    index = ((int(time.time()) // dwell) + max(0, skip)) % len(pages)
    return str(index), {"dwell_s": dwell, "count": len(pages), "index": index}


def _device_frame(db: OrmSession, device: Device, page_key: str | None, locale: str | None):
    config = device.config or {}
    page = device_page(device, page_key)
    if page is None:
        raise HTTPException(409, "device has no pages configured")
    if config.get("home"):
        # handed to the fetcher through the page: widgets read `_home` for a
        # default stop/walk time instead of every widget config repeating it
        page = {**page, "_home": config["home"]}
    band, evaluation, _plan = band_for_device(
        db,
        device.id,
        now=runtime.now(),
        locale=locale or config.get("locale") or settings().default_locale,
    )
    frame = runtime.render(
        page,
        theme=board_theme.from_dict(config.get("theme")),
        locale=locale or config.get("locale"),
        system={
            "battery_mv": device.last_battery_mv,
            "rssi": device.last_rssi,
            "device_label": device.label,
        },
        band=band,
    )
    return frame, evaluation


@router.get("/frame")
def frame(
    request: Request,
    device: Annotated[Device | None, Depends(current_device)],
    page: str | None = None,
    locale: str | None = None,
    skip: int = 0,
    db: OrmSession = Depends(get_db),
):
    """The hot path. Device token → that device's config; else file pages.

    `skip` shifts the rotation index: the board sends the number of button presses
    it has accumulated, so pressing MENU advances the page without the server
    having to keep per-device rotation state.
    """
    if device is not None:
        allowed, retry = device_limiter.allow(f"dev:{device.id}")
    else:
        ip = request.client.host if request.client else "?"
        allowed, retry = anon_limiter.allow(f"anon:{ip}")
    if not allowed:
        raise HTTPException(429, "too many frame requests", headers={"Retry-After": str(retry)})

    page_def = None
    if device is not None:
        page_key, rotation = _resolve_page(device, page, skip)
        result, _evaluation = _device_frame(db, device, page_key, locale)
        page_def = device_page(device, page_key)
        if rotation is not None:
            # wake exactly when the page changes, so a dwell of 60 s is honoured
            # instead of "whenever the last page happened to want a refresh"
            remaining = rotation["dwell_s"] - (int(time.time()) % rotation["dwell_s"])
            result.next_wake_s = max(20, min(result.next_wake_s, remaining))
        device.last_seen_at = datetime.now(UTC).replace(microsecond=0)
        device.last_frame_etag = result.etag
        db.commit()
    elif settings().allow_anon_frames:
        page_def = runtime.page(page)
        if page_def is None:
            raise HTTPException(404, "no pages configured")
        result = runtime.render(page_def, locale=locale)
    else:
        raise HTTPException(401, "device token required")

    etag = f'"{result.etag}"'
    headers = {
        "ETag": etag,
        "X-Frame-Etag": result.etag,
        "X-Frame-Kind": "full" if result.full_refresh else "partial",
        "X-Next-Wake": str(result.next_wake_s),
        "X-Frame-Bytes": str(len(result.data)),
        "X-Server-Time": str(int(runtime.now().timestamp())),
        # which page this frame is. The board compares it with the page it painted
        # last time and forces a FULL refresh when it changes: a partial refresh
        # onto a different layout leaves the old page's pixels ghosting through.
        "X-Frame-Page": str((page_def or {}).get("id") or "0") if device is not None else "0",
        "Cache-Control": "no-store",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(result.data, media_type="application/octet-stream", headers=headers)


@router.get("/meta")
def meta(
    device: Annotated[Device | None, Depends(current_device)],
    db: Annotated[OrmSession, Depends(get_db)],
    page: str | None = None,
) -> dict[str, Any]:
    if device is None:
        page_def = runtime.page(page)
        if page_def is None:
            raise HTTPException(404, "no pages configured")
        result = runtime.render(page_def)
    else:
        result, _evaluation = _device_frame(db, device, page, None)
    return {
        "etag": result.etag,
        "bytes": len(result.data),
        "next_wake_s": result.next_wake_s,
        "widgets": result.widget_types,
        "width": WIDTH,
        "height": HEIGHT,
        "bytes_per_row": BYTES_PER_ROW,
        "device": device.hardware_id if device else None,
    }


__all__ = ["AuditLog", "bearer_token", "current_device", "router"]
