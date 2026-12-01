"""Browser UI: login, setup, pairing, device configuration, plans, invites.

Deliberately server-rendered: Jinja2 + HTMX, no build step, no SPA. The whole
point of this app is that a board's configuration is a form you can fix from a
phone at 23:40 without a toolchain.
"""

from __future__ import annotations

import copy
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app import passkeys
from app import route as route_plan
from app.auth import (
    clear_session_cookie,
    client_ip,
    csrf_ok,
    csrf_token,
    current_user,
    end_session,
    set_session_cookie,
    start_session,
    throttle,
    try_login,
)
from app.config import settings
from app.db import get_db
from app.enrollment import (
    EnrollmentError,
    claim_enrollment,
    revoke_device,
    rotate_device_token,
)
from app.models import AuditLog, Device, Invite, Plan, User, bump_config
from app.plans_service import band_for_device, complete_plan
from app.providers import geocode as places_provider
from app.providers import weather
from app.ratelimit import SlidingWindow
from app.render import theme as board_theme
from app.render.canvas import HEIGHT, WIDTH
from app.render.page import (
    LAYOUT_LABELS,
    LAYOUTS,
    expand_slots,
    place_widgets,
    validate_page,
)
from app.render.widgets import REGISTRY, WIDGET_DESCRIPTIONS, WIDGET_OPTION_HINTS
from app.runtime import runtime
from app.security import (
    new_invite_code,
    normalize_code,
    password_problems,
    sha256,
)

log = logging.getLogger(__name__)

TEMPLATES = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES))

router = APIRouter(include_in_schema=False)

# typing a pairing code is a guessable action: 10 tries per 15 min per user
claim_limiter = SlidingWindow(limit=10, window_s=900)


class LoginRequired(Exception):
    """Raised by web routes; the handler turns it into a redirect to /login."""

    def __init__(self, next_url: str = "/") -> None:
        self.next_url = next_url


def require_web_user(request: Request, db: Annotated[OrmSession, Depends(get_db)]) -> User:
    """Browser pages redirect to /login instead of answering 401."""
    user = current_user(request, db)
    if user is None:
        raise LoginRequired(request.url.path)
    return user


# ------------------------------------------------------------------- filters
def _fmt_dt(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        local = value.astimezone() if value.tzinfo else value
        return local.strftime("%d.%m. %H:%M")
    return str(value)


def _fmt_battery(mv: Any) -> str:
    if not mv:
        return "—"
    # rough LiPo single-cell curve, honest enough for a footer
    pct = max(0, min(100, round((float(mv) - 3300) / (4200 - 3300) * 100)))
    return f"{float(mv) / 1000:.2f} V · {pct} %"


def _fmt_rssi(dbm: Any) -> str:
    if not dbm:
        return "—"
    return f"{int(dbm)} dBm"


templates.env.filters["dt"] = _fmt_dt
templates.env.filters["battery"] = _fmt_battery
templates.env.filters["rssi"] = _fmt_rssi


# Enum values reach the screen as stored -- English machine words ("claimed",
# "admin"). A reader gets the German word instead (task T10). One table per
# enum, exposed to every template, so dashboard, device page and invite list
# cannot drift apart; an unknown value is shown unchanged rather than blanked.
DEVICE_STATE_LABELS = {
    "pending": "wartet auf Kopplung",
    "claimed": "gekoppelt",
    "revoked": "gesperrt",
    "lost": "verschollen",
}
ROLE_LABELS = {"admin": "Verwaltung", "user": "Benutzer"}


def _state_label(value: Any) -> str:
    text = str(value or "")
    return DEVICE_STATE_LABELS.get(text, text)


def _role_label(value: Any) -> str:
    text = str(value or "")
    return ROLE_LABELS.get(text, text)


templates.env.globals["state_label"] = _state_label
templates.env.globals["role_label"] = _role_label
templates.env.globals["layout_label"] = lambda name: LAYOUT_LABELS.get(str(name), str(name))


# ------------------------------------------------------------------- helpers
def _render(request: Request, name: str, *, user: User | None = None, **ctx: Any):
    return templates.TemplateResponse(
        request,
        name,
        {
            "user": user,
            "csrf": csrf_token(request),
            "msg": request.query_params.get("msg"),
            "err": request.query_params.get("err"),
            "locale": "de",
            # passkeys need a secure context; show the button only where the
            # browser would actually be able to use one
            "passkeys_enabled": (
                settings().rp_origin.startswith("https://")
                or "localhost" in settings().rp_origin
                or "127.0.0.1" in settings().rp_origin
            ),
            **ctx,
        },
    )


def _looks_like_time(value: str) -> bool:
    text = value.strip().replace(".", ":")
    if ":" not in text:
        return False
    hours, _, minutes = text.partition(":")
    return (
        hours.isdigit()
        and minutes.isdigit()
        and 0 <= int(hours) <= 47
        and 0 <= int(minutes) < 60
    )


def safe_next(url: str) -> str:
    """Only local paths: `next` comes from a form and must never leave the site."""
    from urllib.parse import urlsplit

    candidate = (url or "").strip()
    if not candidate.startswith("/") or candidate.startswith("//"):
        return "/"
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc:
        return "/"
    return candidate


def _go(url: str, **params: str) -> RedirectResponse:
    if params:
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        query.update(params)
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return RedirectResponse(url, status_code=303)


def _check_csrf(request: Request, form: Any) -> None:
    """CSRF only applies to logged-in sessions; login/setup are exempt.

    Two accepted proofs: the per-session token (hidden field or header), or a
    same-origin Origin/Referer — which is what a browser sends anyway and what
    keeps the form working if scripting is unavailable.
    """
    if getattr(request.state, "session_row", None) is None:
        return
    token = form.get("csrf_token") if form else None
    if csrf_ok(request, token):
        return
    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if origin:
        from urllib.parse import urlsplit

        from app.config import allowed_hosts

        # compare hostnames: an Origin carries the port, the allow-list usually not
        if (urlsplit(origin).hostname or "").lower() in allowed_hosts():
            return
    raise HTTPException(status_code=403, detail="Ungültige Anfrage — Seite neu laden.")


def _form_int(form: Any, key: str, default: int, *, lo: int | None = None,
              hi: int | None = None) -> int:
    """A form value as an int, clamped — a typed `rows=abc` must not 500.

    Every widget option that is a number goes through this: the browser sends
    strings, a hand-edited or replayed form can send anything, and FastAPI's
    path validation does not apply to form bodies.
    """
    raw = str(form.get(key, default)).strip() or str(default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def _owned_device(db: OrmSession, user: User, device_id: str) -> Device:
    try:
        did = uuid.UUID(device_id)
    except ValueError as exc:
        raise HTTPException(404, "Board nicht gefunden") from exc
    device = db.scalar(select(Device).where(Device.id == did, Device.user_id == user.id))
    if device is None:
        raise HTTPException(404, "Board nicht gefunden")
    return device


def _config(device: Device) -> dict[str, Any]:
    # deepcopy: SQLAlchemy compares JSON values with == before writing, so a
    # shallow copy that mutates the same nested list would never be persisted.
    # An empty document stays empty: the device page shows an empty state with a
    # call to action instead of silently inventing a default page.
    config = copy.deepcopy(device.config or {})
    config.setdefault("schema", 3)
    config.setdefault("pages", [])
    config.setdefault("schedule", {"power": "battery", "refresh_s": 300})
    config.setdefault("rotation", {"enabled": False, "dwell_s": 60})
    config.setdefault("locale", "de")
    config.setdefault("home", None)
    return config


def _pages(config: dict[str, Any]) -> list[dict[str, Any]]:
    return list(config.get("pages") or [])


def _find_page(config: dict[str, Any], page_id: str | None) -> dict[str, Any] | None:
    pages = _pages(config)
    if not pages:
        return None
    if page_id:
        for page in pages:
            if str(page.get("id")) == page_id:
                return page
    return pages[0]


def _save(db: OrmSession, device: Device, config: dict[str, Any]) -> None:
    bump_config(device, config)
    db.commit()


# -------------------------------------------------------------------- preview
def _preview_stamp(device: Device) -> dict[str, Any]:
    """T8: what the preview card needs to prove it is a fresh frame.

    `version` is the config version the frame was drawn from, `time` the second
    it was drawn and `token` that same second as a number. The image URL carries
    version and token, so a re-rendered card asks the browser for a new frame
    instead of showing the cached one.
    """
    now = runtime.now()
    return {
        "version": device.config_version,
        "time": now.strftime("%H:%M:%S"),
        "token": int(now.timestamp()),
    }


def _wants_fragment(request: Request) -> bool:
    """htmx marks its calls. A save from the device page swaps just the preview
    card, so the flash message has to be rendered inside the card — the copy at
    the top of the page is not part of the swap and would never be seen."""
    return request.headers.get("HX-Request", "").lower() == "true"


# ------------------------------------------------------------------ onboarding
# How long a board may stay silent before the checklist calls it out again.
ONBOARDING_SEEN_MINUTES = 15


def _onboarding(user: User, devices: list[Device]) -> dict[str, Any]:
    """T4: the getting-started checklist on the dashboard.

    Five steps, each pointing at the page where it can be fixed. The card is
    only rendered while something is open, so a working setup stops nagging.
    Ticks come first from the account, then from whatever the boards already do.
    """
    now = datetime.now(UTC)
    first = devices[0] if devices else None
    # No board yet: the only place to fix anything is the pairing page.
    device_link = f"/devices/{first.id}" if first else "/enroll"

    def seen_recently(device: Device) -> bool:
        seen = device.last_seen_at
        if seen is None:
            return False
        if seen.tzinfo is None:  # SQLite hands back naive timestamps
            seen = seen.replace(tzinfo=UTC)
        return now - seen < timedelta(minutes=ONBOARDING_SEEN_MINUTES)

    def has_widget(device: Device) -> bool:
        return any(page.get("widgets") for page in (device.config or {}).get("pages") or [])

    def has_place(device: Device) -> bool:
        config = device.config or {}
        if config.get("home"):
            return True
        for page in config.get("pages") or []:
            for widget in page.get("widgets") or []:
                options = widget.get("options") or {}
                if options.get("place") or options.get("lat") is not None:
                    return True
        return False

    steps = [
        {
            "key": "account",
            "label": "Konto angelegt",
            "hint": "Dein Zugang steht. Ein Passkey macht die Anmeldung schneller.",
            "href": "/account",
            "done": bool(user.email and user.password_hash),
        },
        {
            "key": "board",
            "label": "Board koppeln",
            "hint": "Board einschalten und den 8-stelligen Code hier eintragen.",
            "href": "/enroll",
            "done": any(d.state == "claimed" for d in devices),
        },
        {
            "key": "widget",
            "label": "Erstes Widget hinzufügen",
            "hint": "Eine Seite mit mindestens einem Widget — sonst bleibt das Display leer.",
            "href": f"{device_link}#add-widget" if first else "/enroll",
            "done": any(has_widget(d) for d in devices),
        },
        {
            "key": "seen",
            "label": "Board meldet sich über WLAN",
            "hint": f"Letzter Kontakt liegt weniger als {ONBOARDING_SEEN_MINUTES} Minuten zurück.",
            "href": device_link,
            "done": any(seen_recently(d) for d in devices),
        },
        {
            "key": "place",
            "label": "Ort wählen",
            "hint": "Zuhause-Adresse eintragen, damit „Losgehen“-Karten die Haltestelle kennen.",
            "href": f"{device_link}#home" if first else "/enroll",
            "done": any(has_place(d) for d in devices),
        },
    ]
    open_steps = [s for s in steps if not s["done"]]
    # Open steps first: the card leads with the next click, done ones trail as ticks.
    return {
        "steps": open_steps + [s for s in steps if s["done"]],
        "open": open_steps,
        "complete": not open_steps,
    }


def _slug(name: str) -> str:
    base = "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-")
    base = "-".join(filter(None, base.split("-"))) or "page"
    return base[:24]


# --------------------------------------------------------------------- setup
@router.get("/setup")
def setup_page(request: Request, db: Annotated[OrmSession, Depends(get_db)]):
    if db.scalar(select(User).limit(1)) is not None:
        return _go("/login")
    return _render(request, "setup.html")


@router.post("/setup")
async def setup_submit(request: Request, db: Annotated[OrmSession, Depends(get_db)]):
    if db.scalar(select(User).limit(1)) is not None:
        return _go("/login")
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    display_name = str(form.get("display_name", "")).strip()

    problems = password_problems(password)
    if not email or "@" not in email:
        return _render(request, "setup.html", err="Bitte gib eine gültige E-Mail-Adresse ein.")
    if problems:
        return _render(
            request, "setup.html", err="Das Passwort ist zu kurz (mindestens 10 Zeichen)."
        )

    from app.security import hash_password

    user = User(
        email=email,
        password_hash=hash_password(password),
        display_name=display_name or email.split("@")[0],
        role="admin",
    )
    db.add(user)
    db.commit()
    _, raw = start_session(
        db, user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    response = _go("/", msg="Willkommen. Richte ein Board ein oder koppel es.")
    set_session_cookie(response, raw)
    return response


# --------------------------------------------------------------------- login
@router.get("/login")
def login_page(request: Request, next: str = "/"):
    return _render(request, "login.html", next=next)


@router.post("/login")
async def login_submit(request: Request, db: Annotated[OrmSession, Depends(get_db)]):
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    next_url = safe_next(str(form.get("next", "/")))
    ip = client_ip(request)

    locked = throttle.locked(ip, email)
    if locked:
        return _render(
            request,
            "login.html",
            err=f"Zu viele Versuche. In {locked // 60 + 1} Minuten geht es wieder.",
            next=next_url,
            email=email,
        )

    user = try_login(db, email, password, ip)
    if user is None:
        db.add(AuditLog(actor_type="user", actor_id=email, action="login.failed", ip=ip))
        db.commit()
        return _render(
            request,
            "login.html",
            err="E-Mail oder Passwort ist falsch.",
            next=next_url,
            email=email,
        )

    _, raw = start_session(db, user, ip=ip, user_agent=request.headers.get("user-agent"))
    response = _go(next_url)
    set_session_cookie(response, raw)
    return response


# ------------------------------------------------------------------ passkeys
# The ceremony is split in two: /options hands the browser a challenge, the
# /verify call answers with the signed result. Both are JSON, both are POST, and
# both are same-origin only (CSP `connect-src 'self'` is the second lock).
@router.get("/account")
def account_page(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    return _render(
        request,
        "account.html",
        user=user,
        passkeys=passkeys.list_for_user(db, user),
        webauthn_supported=settings().rp_origin.startswith("https://")
        or "localhost" in settings().rp_origin,
    )


@router.post("/account/passkey/options")
def passkey_register_options(
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    try:
        return JSONResponse(passkeys.registration_options(db, user))
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("passkey options failed: %s", exc)
        raise HTTPException(400, "passkey_options_failed") from exc


@router.post("/account/passkey/verify")
async def passkey_register_verify(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    payload = await request.json()
    credential = payload.get("credential") or {}
    name = str(payload.get("name") or "").strip()
    try:
        pk = passkeys.finish_registration(db, user, credential, name or "Passkey")
    except passkeys.PasskeyError as exc:
        return JSONResponse({"ok": False, "error": exc.args[0] if exc.args else "failed"},
                            status_code=400)
    db.add(
        AuditLog(actor_type="user", actor_id=str(user.id), action="passkey.register",
                 target=str(pk.id), ip=client_ip(request))
    )
    db.commit()
    return JSONResponse({"ok": True, "id": str(pk.id), "name": pk.name})


@router.post("/account/passkey/{passkey_id}/delete")
async def passkey_delete(
    request: Request,
    passkey_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    if not passkeys.delete_passkey(db, user, passkey_id):
        return _go("/account", err="Dieser Passkey gehört nicht zu deinem Konto.")
    db.add(
        AuditLog(actor_type="user", actor_id=str(user.id), action="passkey.delete",
                 target=passkey_id, ip=client_ip(request))
    )
    db.commit()
    return _go("/account", msg="Passkey entfernt.")


@router.post("/login/passkey/options")
async def passkey_login_options(
    request: Request,
    db: Annotated[OrmSession, Depends(get_db)],
):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    email = str(payload.get("email") or "").strip().lower() or None
    return JSONResponse(passkeys.authentication_options(db, email))


@router.post("/login/passkey/verify")
async def passkey_login_verify(
    request: Request,
    db: Annotated[OrmSession, Depends(get_db)],
):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "bad_request") from None
    credential = payload.get("credential") or {}
    try:
        result = passkeys.finish_authentication(db, credential)
    except passkeys.PasskeyError as exc:
        code = exc.args[0] if exc.args else "failed"
        return JSONResponse({"ok": False, "error": code}, status_code=401)

    _, raw = start_session(
        db, result.user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    db.add(
        AuditLog(actor_type="user", actor_id=str(result.user.id), action="login.passkey",
                 ip=client_ip(request))
    )
    db.commit()
    response = JSONResponse({"ok": True, "next": "/"})
    set_session_cookie(response, raw)
    return response


@router.post("/logout")
async def logout(request: Request, db: Annotated[OrmSession, Depends(get_db)]):
    end_session(db, request.cookies.get("perron_session"), ip=client_ip(request))
    response = _go("/login", msg="Abgemeldet.")
    clear_session_cookie(response)
    return response


# -------------------------------------------------------------------- signup
@router.get("/signup")
def signup_page(request: Request, code: str = ""):
    return _render(request, "signup.html", code=code)


@router.post("/signup")
async def signup_submit(request: Request, db: Annotated[OrmSession, Depends(get_db)]):
    form = await request.form()
    code = normalize_code(str(form.get("code", "")))
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    display_name = str(form.get("display_name", "")).strip()

    invite = db.scalar(select(Invite).where(Invite.code == code))
    if invite is None or invite.used_at is not None:
        return _render(request, "signup.html", code=code, err="Dieser Einladungscode ist ungültig.")
    expires = invite.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if expires < datetime.now(UTC):
        return _render(request, "signup.html", code=code, err="Diese Einladung ist abgelaufen.")
    if password_problems(password):
        return _render(
            request,
            "signup.html",
            code=code,
            err="Das Passwort ist zu kurz (mindestens 10 Zeichen).",
        )
    if db.scalar(select(User).where(User.email == email)) is not None:
        return _render(
            request, "signup.html", code=code, err="Für diese E-Mail gibt es schon ein Konto."
        )

    from app.security import hash_password

    user = User(
        email=email,
        password_hash=hash_password(password),
        display_name=display_name or email.split("@")[0],
        role=invite.role,
    )
    db.add(user)
    db.flush()
    invite.used_at = datetime.now(UTC).replace(microsecond=0)
    invite.used_by = user.id
    db.add(
        AuditLog(actor_type="user", actor_id=str(user.id), action="signup", ip=client_ip(request))
    )
    db.commit()

    _, raw = start_session(
        db, user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    response = _go("/", msg="Konto angelegt.")
    set_session_cookie(response, raw)
    return response


# ------------------------------------------------------------------ dashboard
@router.get("/")
def dashboard(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    devices = list(
        db.scalars(select(Device).where(Device.user_id == user.id).order_by(Device.created_at))
    )
    plans = list(
        db.scalars(
            select(Plan).where(Plan.created_by == user.id).order_by(Plan.target_time).limit(6)
        )
    )
    users = (
        list(db.scalars(select(User).order_by(User.created_at))) if user.role == "admin" else [user]
    )
    return _render(
        request,
        "dashboard.html",
        user=user,
        devices=devices,
        plans=plans,
        users=users,
        onboarding=_onboarding(user, devices),
    )


# ------------------------------------------------------------------ enrollment
# The enrollment layer reports stable machine codes; the pairing page shows a
# sentence, so the codes are mapped here instead of being printed raw.
ENROLL_ERRORS = {
    "hardware_id_missing": "Dem Board fehlt eine Hardware-ID.",
    "already_claimed": "Dieses Board ist schon gekoppelt.",
    "code_invalid": "Das ist kein Kopplungscode — prüfe die Zeichen auf dem Display.",
    "code_unknown": "Diesen Code kennt der Server nicht. Tippe ihn noch einmal ein.",
    "code_used": "Dieser Code wurde schon benutzt. Starte das Board neu für einen neuen.",
    "code_expired": "Der Code ist abgelaufen. Starte das Board neu für einen neuen.",
    "device_missing": "Das Board ist nicht mehr bekannt.",
}


@router.get("/enroll")
def enroll_page(request: Request, user: Annotated[User, Depends(require_web_user)]):
    return _render(request, "enroll.html", user=user)


@router.post("/enroll")
async def enroll_submit(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    allowed, retry = claim_limiter.allow(f"claim:{user.id}")
    if not allowed:
        return _render(
            request,
            "enroll.html",
            user=user,
            err=f"Zu viele Kopplungsversuche. In {retry // 60 + 1} Minuten geht es wieder.",
        )
    code = str(form.get("code", ""))
    label = str(form.get("label", "")).strip()
    try:
        result = claim_enrollment(db, code=code, user=user, label=label, ip=client_ip(request))
    except EnrollmentError as exc:
        return _render(
            request,
            "enroll.html",
            user=user,
            err=ENROLL_ERRORS.get(exc.code, "Das hat nicht geklappt — versuch es noch einmal."),
        )
    return _go(
        f"/devices/{result.device.id}", msg=f"Board gekoppelt. Token-Präfix {result.token_prefix}…"
    )


# ------------------------------------------------------------------- devices
def _slot_map(page: dict[str, Any] | None) -> list[dict[str, Any]]:
    """T5: the page's layout as boxes, so the template can draw a board map.

    Each cell carries its position in percent of the frame (792×272) plus the
    index of the widget sitting in it — that index is what the drag & drop
    handler posts back to the `…/widget/{index}/slot` endpoint.

    T6 adds the cell's size in pixels, read straight from `LAYOUTS`, so the
    "Größe" control can promise a number the renderer actually honours.
    """
    if page is None:
        return []
    widgets = page.get("widgets") or []
    # a slot holds at most one widget, so the last writer wins if a hand-edited
    # config has two on the same cell
    base = LAYOUTS.get(str(page.get("layout", "board")), {})
    # the map shows the cells the renderer actually draws: widgets with a slot
    # that does not exist are placed in the first free cell, exactly like the
    # frame; a cell that grew into free space covers the cells it took
    placed = place_widgets(base, widgets)
    by_slot = {slot: i for i, (_widget, slot) in enumerate(placed) if slot}
    slots = expand_slots(base, [{"slot": slot} for _w, slot in placed if slot])
    cells: list[dict[str, Any]] = []
    for name, rect in slots.items():
        index = by_slot.get(name)
        widget = widgets[index] if index is not None else None
        cells.append(
            {
                "name": name,
                "x": round(rect.x / WIDTH * 100, 3),
                "y": round(rect.y / HEIGHT * 100, 3),
                "w": round(rect.w / WIDTH * 100, 3),
                "h": round(rect.h / HEIGHT * 100, 3),
                "w_px": rect.w,
                "h_px": rect.h,
                "index": index,
                "type": str(widget.get("type")) if widget else "",
            }
        )
    return cells


def _resize_info(page: dict[str, Any] | None) -> dict[str, Any]:
    """T6: is a free cell left, and if not, which layout is roomier?

    Picking another slot of the *same* layout only works while one is free.
    Once every cell is taken the honest answer is a different layout, so `hint`
    names the layout whose biggest cell beats the biggest cell here, with its
    pixel size. Both numbers come from `LAYOUTS`; `hint` is None when no layout
    can do better.
    """
    if page is None:
        return {"has_free": False, "hint": None}
    layout = str(page.get("layout", "board"))
    base = LAYOUTS.get(layout, {})
    placed = place_widgets(base, page.get("widgets"))
    taken = {slot for _widget, slot in placed if slot}
    slots = expand_slots(base, [{"slot": slot} for _w, slot in placed if slot])
    if any(name not in taken for name in slots):
        return {"has_free": True, "hint": None}
    here = max((rect.w * rect.h for rect in slots.values()), default=0)
    hint: dict[str, Any] | None = None
    for name, cells in LAYOUTS.items():
        if name == layout or not cells:
            continue
        biggest = max(cells.values(), key=lambda rect: rect.w * rect.h)
        area = biggest.w * biggest.h
        if area > here and (hint is None or area > hint["w"] * hint["h"]):
            hint = {"layout": name, "w": biggest.w, "h": biggest.h}
    return {"has_free": False, "hint": hint}


@router.get("/devices/{device_id}")
def device_page(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    device = _owned_device(db, user, device_id)
    config = _config(device)
    pages = _pages(config)
    page = _find_page(config, request.query_params.get("page"))
    # `page is None` means the board has no pages yet: render the device page
    # with a first-page call to action instead of bouncing to the dashboard.
    slots = list(LAYOUTS.get(page.get("layout", "board"), {}).keys()) if page else []
    return _render(
        request,
        "device.html",
        user=user,
        device=device,
        config=config,
        pages=pages,
        page=page,
        slots=slots,
        slot_map=_slot_map(page),
        resize=_resize_info(page),
        layouts=list(LAYOUTS.keys()),
        widget_types=sorted(REGISTRY),
        widget_descriptions=WIDGET_DESCRIPTIONS,
        option_hints=WIDGET_OPTION_HINTS,
        sources=runtime.sources_configured,
        preview=_preview_stamp(device),
        fragment=_wants_fragment(request),
        board_theme=_theme_view(config),
    )


def _theme_view(config: dict[str, Any]) -> dict[str, Any]:
    """What the "Board-Theme" card needs: the current theme and the choices."""
    current = board_theme.from_dict(config.get("theme"))
    return {
        "current": current.as_dict(),
        "preset": board_theme.preset_id(current),
        "presets": [
            {"id": key, "name": name, "note": note, "values": preset.as_dict()}
            for key, (name, note, preset) in board_theme.PRESETS.items()
        ],
        "options": board_theme.OPTIONS,
        "labels": board_theme.LABELS,
    }


@router.post("/devices/{device_id}/theme")
async def device_theme(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Save the board theme. A preset button posts `preset`; the custom form posts
    every field. Unknown values are dropped by `from_dict`, never stored."""
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    if form.get("preset") in board_theme.PRESETS:
        chosen = board_theme.from_dict({"preset": form.get("preset")})
    else:
        chosen = board_theme.from_dict({k: form.get(k) for k in board_theme.OPTIONS})
    config["theme"] = board_theme.to_config(chosen)
    _save(db, device, config)
    preset = board_theme.preset_id(chosen)
    name = board_theme.PRESETS[preset][0] if preset in board_theme.PRESETS else "Eigenes Theme"
    return _go(f"/devices/{device_id}#board-theme", msg=f"Board-Theme „{name}“ gespeichert.")


@router.post("/devices/{device_id}/label")
async def device_label(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    device.label = str(form.get("label", "")).strip()[:120]
    db.commit()
    return _go(f"/devices/{device_id}", msg="Name gespeichert.")


@router.post("/devices/{device_id}/locale")
async def device_locale(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    config["locale"] = "de" if str(form.get("locale")) == "de" else "en"
    _save(db, device, config)
    return _go(f"/devices/{device_id}", msg="Sprache gespeichert.")


@router.post("/devices/{device_id}/schedule")
async def device_schedule(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    power = str(form.get("power", "battery"))
    config["schedule"] = {
        "power": "usb" if power == "usb" else "battery",
        "refresh_s": 20 if power == "usb" else 300,
    }
    _save(db, device, config)
    return _go(f"/devices/{device_id}", msg="Versorgung gespeichert.")


# ------------------------------------------------------------- home location
# Where you leave from. Stored on the device (not the page) because it is a fact
# about the person, not about a layout: every plan on every page can use it.
@router.get("/home-search")
def home_search(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    q: str = "",
    device_id: str = "",
):
    places = places_provider.addresses(q, limit=5)
    rows = []
    for place in places:
        live = places_provider.nearest_live_stop(place.lat, place.lon)
        rows.append({"place": place, "stops": [live] if live else []})
    return _render(request, "_home.html", user=user, query=q, rows=rows, device_id=device_id)


@router.post("/devices/{device_id}/home")
async def device_home(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    if str(form.get("clear", "")) in {"1", "on", "true"}:
        config.pop("home", None)
        _save(db, device, config)
        return _go(f"/devices/{device_id}", msg="Zuhause entfernt.")
    try:
        lat = float(str(form.get("lat", "")))
        lon = float(str(form.get("lon", "")))
    except ValueError:
        return _go(f"/devices/{device_id}", err="Wähle eine Adresse aus der Liste.")
    config["home"] = {
        "address": str(form.get("address", "")).strip()[:120],
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "stop_id": str(form.get("stop_id", "")).strip()[:32],
        "stop_name": str(form.get("stop_name", "")).strip()[:60],
        "walk_min": _form_int(form, "walk_min", 5, lo=1, hi=60),
    }
    _save(db, device, config)
    home = config["home"]
    return _go(f"/devices/{device_id}",
               msg=f"Zuhause: {home['address']} → {home['stop_name'] or home['stop_id']} "
                   f"({home['walk_min']} Min. zu Fuß).")


@router.post("/devices/{device_id}/rotation")
async def device_rotation(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Turn page rotation on/off and set the dwell time.

    Rotation is stateless on the server (page = f(wall clock)), so all this stores
    is "enabled" and "how long each page stays up". The board needs no change: it
    already asks for "the frame" and the server decides which page that is.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    try:
        dwell = _form_int(form, "dwell_s", 60, lo=20, hi=3600)
    except ValueError:
        dwell = 60
    config["rotation"] = {
        "enabled": str(form.get("enabled", "")) in {"1", "on", "true"},
        "dwell_s": dwell,
    }
    _save(db, device, config)
    pages = len(config.get("pages") or [])
    if config["rotation"]["enabled"] and pages < 2:
        return _go(
            f"/devices/{device_id}", err="Für die Rotation braucht es mindestens zwei Seiten."
        )
    return _go(
        f"/devices/{device_id}",
        msg=f"Rotation {('an' if config['rotation']['enabled'] else 'aus')} · {dwell} s pro Seite.",
    )


@router.post("/devices/{device_id}/page/{page_id}/leave")
async def widget_leave(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Options for `plan.leave`: the walk, the ride and the thing you cannot miss."""
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[index]
    if widget.get("type") != "plan.leave":
        return _go(
            f"/devices/{device_id}?page={page_id}", err="Dieses Widget hat keinen Losgeh-Plan."
        )

    options = widget.setdefault("options", {})
    options["source"] = str(form.get("source", "wl"))
    options["stop_id"] = str(form.get("stop_id", "")).strip()
    options["label"] = str(form.get("label", "")).strip()[:60]
    options["towards"] = str(form.get("towards", "")).strip()[:40]
    for key, default in (("walk_min", 10), ("ride_min", 15)):
        try:
            options[key] = _form_int(form, key, default, lo=0, hi=180)
        except ValueError:
            options[key] = default
    need_by = str(form.get("need_by", "")).strip()
    if need_by and not _looks_like_time(need_by):
        return _go(
            f"/devices/{device_id}?page={page_id}",
            err="Die Deadline muss im Format HH:MM stehen.",
        )
    options["need_by"] = need_by
    _save(db, device, config)
    return _go(
        f"/devices/{device_id}?page={page_id}",
        msg=f"Losgeh-Plan gespeichert · Gehen {options['walk_min']} Min. "
        f"· Fahrt {options['ride_min']} Min.",
    )


@router.post("/devices/{device_id}/page/{page_id}/activity")
async def widget_activity(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Options for `activity.today`: which idea, and an optional narrowing."""
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "page not found")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget not found.")
    widget = widgets[index]
    if widget.get("type") != "activity.today":
        return _go(
            f"/devices/{device_id}?page={page_id}",
            err="That widget takes no activity options.",
        )

    options = widget.setdefault("options", {})
    for key in ("tag", "area"):
        value = str(form.get(key, "")).strip().casefold()[:24]
        if value:
            options[key] = value
        else:
            options.pop(key, None)
    try:
        options["offset"] = _form_int(form, "offset", 0, lo=0, hi=30)
    except ValueError:
        options["offset"] = 0
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Aktivitäts-Widget gespeichert.")


@router.post("/devices/{device_id}/page/{page_id}/todo")
async def widget_todo(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Save the owner's own list for a `todo.list` widget.

    One task per line; a leading `x ` or `[x] ` marks it done. Blank lines are
    dropped, the list is capped at eight entries of eighty characters — enough
    for the biggest cell and short enough to stay readable on 1-bit.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[index]
    if widget.get("type") != "todo.list":
        return _go(f"/devices/{device_id}?page={page_id}",
                   err="Dieses Widget nimmt keine Aufgaben.")
    items: list[str] = []
    for line in str(form.get("items", "")).splitlines():
        text = " ".join(line.split())
        if text and text not in {"x", "[x]", "X", "[X]"}:
            items.append(text[:80])
    widget.setdefault("options", {})["items"] = items[:8]
    _save(db, device, config)
    count = len(widget["options"]["items"])
    note = "1 Aufgabe" if count == 1 else f"{count} Aufgaben"
    return _go(f"/devices/{device_id}?page={page_id}", msg=f"Liste gespeichert — {note}.")


@router.post("/devices/{device_id}/page/{page_id}/countdown")
async def widget_countdown(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[index]
    if widget.get("type") != "countdown":
        return _go(f"/devices/{device_id}?page={page_id}", err="Dieses Widget nimmt kein Datum.")
    options = widget.setdefault("options", {})
    raw_date = str(form.get("date", "")).strip()
    if raw_date:
        try:
            date.fromisoformat(raw_date)
        except ValueError:
            return _go(f"/devices/{device_id}?page={page_id}", err="Das ist kein gültiges Datum.")
    options["date"] = raw_date
    options["label"] = str(form.get("label", "")).strip()[:40]
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Countdown gespeichert.")


@router.post("/devices/{device_id}/page/{page_id}/egg")
async def widget_egg(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Options for `egg`: how often the surprise wins against the drawn train."""
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[index]
    if widget.get("type") != "egg":
        return _go(
            f"/devices/{device_id}?page={page_id}",
            err="Dieses Widget nimmt keine Wahrscheinlichkeit.",
        )
    try:
        chance = _form_int(form, "chance", 15, lo=0, hi=100)
    except ValueError:
        chance = 15
    widget.setdefault("options", {})["chance"] = chance
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}",
               msg=f"Überraschung bei {chance} % der Bilder.")


@router.post("/devices/{device_id}/rotate")
async def device_rotate(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    rotate_device_token(db, device, user=user)
    return _go(
        f"/devices/{device_id}",
        msg="Board zurückgesetzt. Starte das Board neu und kopple es mit dem neuen Code.",
    )


@router.post("/devices/{device_id}/revoke")
async def device_revoke(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    revoke_device(db, device, user=user)
    return _go("/", msg="Board gesperrt.")


@router.post("/devices/{device_id}/remove")
async def device_remove(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Detach a board from the account. The device row and config stay,
    so the same hardware can be claimed again by anyone (including the same owner)."""
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)

    hardware_id = device.hardware_id
    label = device.label

    device.user_id = None
    device.state = "pending"
    device.token_hash = None
    device.token_prefix = None
    # config, config_version, claimed_at, paired_by, label all stay intact

    db.add(
        AuditLog(
            actor_type="user",
            actor_id=str(user.id),
            action="device.remove",
            target=str(device.id),
            ip=client_ip(request),
            meta={"hardware_id": hardware_id, "label": label},
        )
    )
    db.commit()
    return _go("/", msg="Board aus dem Konto entfernt. Es kann jetzt neu gekoppelt werden.")


# --------------------------------------------------------------------- pages
@router.post("/devices/{device_id}/page/new")
async def page_new(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    name = str(form.get("name", "")).strip() or "Seite"
    layout = str(form.get("layout", "board"))
    if layout not in LAYOUTS:
        layout = "board"
    existing = {str(p.get("id")) for p in _pages(config)}
    page_id = _slug(name)
    while page_id in existing:
        page_id = f"{page_id}-{uuid.uuid4().hex[:4]}"
    config["pages"].append({"id": page_id, "name": name, "layout": layout, "widgets": []})
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Seite angelegt.")


@router.post("/devices/{device_id}/page/{page_id}/rename")
async def page_rename(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    page["name"] = str(form.get("name", "")).strip() or page.get("name", "Seite")
    layout = str(form.get("layout", page.get("layout", "board")))
    layout = layout if layout in LAYOUTS else "board"
    # A new layout may not have the slots the widgets sit on (footer is missing
    # in duo/stack, "main" in tiles). Move those widgets to free cells of the
    # new layout instead of leaving the page unrenderable; if there are not
    # enough cells, say so and change nothing.
    slots = list(LAYOUTS[layout])
    used = {str(w.get("slot")) for w in page.get("widgets") or [] if w.get("slot") in slots}
    moved = 0
    for widget in page.get("widgets") or []:
        if str(widget.get("slot")) in slots:
            continue
        free = next((name for name in slots if name not in used), None)
        if free is None:
            return _go(f"/devices/{device_id}?page={page_id}",
                       err="Diese Aufteilung hat zu wenige Plätze für die Widgets — "
                           "erst Widgets entfernen, dann umstellen.")
        widget["slot"] = free
        used.add(free)
        moved += 1
    page["layout"] = layout
    _save(db, device, config)
    note = f" — {moved} Widget(s) auf freie Plätze verteilt." if moved else ""
    return _go(f"/devices/{device_id}?page={page_id}", msg=f"Seite gespeichert{note}")


@router.post("/devices/{device_id}/page/{page_id}/delete")
async def page_delete(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    pages = [p for p in _pages(config) if str(p.get("id")) != page_id]
    if not pages:
        return _go(f"/devices/{device_id}", err="Ein Board braucht mindestens eine Seite.")
    config["pages"] = pages
    _save(db, device, config)
    return _go(f"/devices/{device_id}", msg="Seite gelöscht.")


@router.post("/devices/{device_id}/page/{page_id}/duplicate")
async def page_duplicate(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """T7: copy a page — name, layout and widgets — under a fresh id.

    The id is what the tabs, the URLs and `?page=` use, so the copy must never
    reuse it: it is the source name slugged plus a `-kopie` suffix, made unique
    with a random tail if that is taken too. The name keeps the original's and
    gets a "(Kopie)" suffix so two tabs stay tellable apart. Widgets are deep
    copies, so tuning a station on the copy leaves the original untouched.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    source = _find_page(config, page_id)
    if source is None:
        raise HTTPException(404, "Seite nicht gefunden")
    pages = _pages(config)
    existing = {str(p.get("id")) for p in pages}
    name = str(source.get("name") or source.get("id") or "Seite")
    new_id = f"{_slug(name)}-kopie"
    while new_id in existing:
        new_id = f"{new_id}-{uuid.uuid4().hex[:4]}"
    clone = _fresh_copy(source)
    clone["id"] = new_id
    clone["name"] = f"{name} (Kopie)"
    clone["widgets"] = [_fresh_copy(w) for w in source.get("widgets") or []]
    pages.append(clone)
    config["pages"] = pages
    _save(db, device, config)
    return _go(f"/devices/{device_id}", page=new_id, msg=f"Seite dupliziert — „{clone['name']}“.")


# ------------------------------------------------------------------- widgets
def _first_free_slot(page: dict[str, Any]) -> str | None:
    """T7: the first slot of the page's own layout that no widget occupies."""
    slots = LAYOUTS.get(str(page.get("layout", "board")), {})
    taken = {str(w.get("slot")) for w in page.get("widgets") or []}
    return next((name for name in slots if name not in taken), None)


def _fresh_copy(item: dict[str, Any]) -> dict[str, Any]:
    """T7: a deep copy of a widget (or page) that shares nothing with the original.

    Deep instead of shallow because options nest lists — a transit widget's
    `watch` stations, for instance — so a shallow copy would let an edit on the
    duplicate change the original as well. Widgets carry no id of their own
    today, but a hand-edited document may give them one; a copied id would be a
    lie, so it is replaced with a fresh one.
    """
    clone = copy.deepcopy(item)
    if "id" in clone:
        clone["id"] = uuid.uuid4().hex[:12]
    return clone


@router.post("/devices/{device_id}/page/{page_id}/widget/add")
async def widget_add(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    wtype = str(form.get("type", ""))
    slot = str(form.get("slot", ""))
    if wtype not in REGISTRY:
        return _go(f"/devices/{device_id}?page={page_id}", err="Unbekannter Widget-Typ.")
    slots = list(LAYOUTS.get(page.get("layout", "board"), {}).keys())
    if slot not in slots:
        return _go(
            f"/devices/{device_id}?page={page_id}", err="Unbekannter Platz für dieses Layout."
        )
    if any(str(w.get("slot")) == slot for w in page.get("widgets", [])):
        return _go(f"/devices/{device_id}?page={page_id}", err="Dieser Platz ist schon belegt.")
    options: dict[str, Any] = {"watch": []} if wtype == "transit.monitor" else {}
    page.setdefault("widgets", []).append({"slot": slot, "type": wtype, "options": options})
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Widget hinzugefügt.")


@router.post("/devices/{device_id}/page/{page_id}/widget/{index}/slot")
async def widget_slot(
    request: Request,
    device_id: str,
    page_id: str,
    index: int,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """T5: move the widget at `index` to the slot named in the form.

    An empty slot takes the widget; an occupied one is **swapped** with it, which
    is what dragging a tile onto another tile means to anybody who has used a
    phone home screen — and it can never lose a widget the way an overwrite
    would. Unknown slot, unknown widget index: nothing is written, the user gets
    an error flash.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    back = f"/devices/{device_id}?page={page_id}"
    widgets = page.get("widgets") or []
    if not 0 <= index < len(widgets):
        return _go(back, err="Dieses Widget gibt es nicht mehr — Seite neu laden.")
    slot = str(form.get("slot", ""))
    if slot not in LAYOUTS.get(str(page.get("layout", "board")), {}):
        return _go(back, err="Unbekannter Platz für dieses Layout.")
    widget = widgets[index]
    if str(widget.get("slot")) == slot:
        return _go(back, msg="Das Widget liegt schon dort.")
    other = next((w for w in widgets if str(w.get("slot")) == slot), None)
    if other is not None:
        other["slot"] = widget.get("slot")
    widget["slot"] = slot
    _save(db, device, config)
    return _go(back, msg="Platz getauscht." if other is not None else "Widget verschoben.")


@router.post("/devices/{device_id}/page/{page_id}/widget/{index}/delete")
async def widget_delete(
    request: Request,
    device_id: str,
    page_id: str,
    index: int,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    widgets = page.get("widgets", [])
    if 0 <= index < len(widgets):
        widgets.pop(index)
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Widget entfernt.")


@router.post("/devices/{device_id}/page/{page_id}/widget/{index}/duplicate")
async def widget_duplicate(
    request: Request,
    device_id: str,
    page_id: str,
    index: int,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """T7: copy the widget at `index` into the first free slot of this layout.

    The copy needs a cell of its own and never overwrites a widget that is
    already sitting on one — it takes the first free slot in layout order. When
    the layout is full the honest answer is "no room here", so nothing is
    written and the flash points at the two ways out (another layout or a new
    page). Options are deep-copied, so editing the duplicate leaves the original
    alone; a widget id, if the document carries one, is re-minted.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    back = f"/devices/{device_id}?page={page_id}"
    widgets = page.get("widgets") or []
    if not 0 <= index < len(widgets):
        return _go(back, err="Dieses Widget gibt es nicht mehr — Seite neu laden.")
    slot = _first_free_slot(page)
    if slot is None:
        return _go(back, err="Kein freier Platz auf dieser Seite — eine andere Aufteilung "
                             "wählen oder eine neue Seite anlegen.")
    clone = _fresh_copy(widgets[index])
    clone["slot"] = slot
    widgets.append(clone)
    _save(db, device, config)
    return _go(back, msg=f"Widget dupliziert — die Kopie liegt auf Platz {slot}.")


# ------------------------------------------------------------------ stations
# A station add must not wait on a slow upstream: the station itself is what the
# user asked for, the line checkboxes are a convenience. Five seconds is enough
# for a healthy adapter; after that the watch is stored without lines and the
# "Linien neu laden" button fills them in later.
LINE_DISCOVERY_TIMEOUT_S = 5.0
_line_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lines")


def _known_lines_for(source_id: str, stop_id: str, station_group: str | None) -> list[str]:
    """Ask the adapter which lines serve this stop, for the checkbox list."""
    adapter = runtime.adapters.get(source_id)
    if adapter is None:
        return []
    from app.sources.base import StopRef

    try:
        # three hours and a modest row budget: enough to see night and day
        # services, few enough that the upstream answer stays small.
        result = adapter.departures(
            [StopRef(stop_id=stop_id, name="", source_id=source_id, station_group=station_group)],
            horizon_min=180,
            max_rows=60,
        )
        lines: list[str] = []
        for dep in result.departures:
            if dep.line not in lines:
                lines.append(dep.line)
        return sorted(lines, key=lambda s: (len(s), s))
    except Exception:
        log.warning("could not resolve lines for %s/%s", source_id, stop_id, exc_info=True)
        return []


def _known_lines_bounded(source_id: str, stop_id: str,
                         station_group: str | None) -> tuple[list[str], bool]:
    """`_known_lines_for` with a deadline; returns (lines, timed_out)."""
    future = _line_pool.submit(_known_lines_for, source_id, stop_id, station_group)
    try:
        return future.result(timeout=LINE_DISCOVERY_TIMEOUT_S), False
    except FuturesTimeout:
        log.info("line discovery for %s/%s exceeded %ss", source_id, stop_id,
                 LINE_DISCOVERY_TIMEOUT_S)
        return [], True


@router.post("/devices/{device_id}/page/{page_id}/station/add")
async def station_add(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    widget_index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= widget_index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[widget_index]
    if widget.get("type") != "transit.monitor":
        return _go(
            f"/devices/{device_id}?page={page_id}", err="Dieses Widget nimmt keine Haltestellen."
        )

    stop_id = str(form.get("stop_id", "")).strip()
    label = str(form.get("label", "")).strip()
    station_group = str(form.get("station_group", "")).strip() or None
    source_id = str(form.get("source", "")).strip() or default_source_id()
    if stop_id and source_id not in runtime.adapters:
        # a watch pointing at a network that does not exist would render an
        # empty card forever; say so now instead of storing a dead entry
        known_ids = ", ".join(sorted(runtime.adapters)) or "keine"
        return _go(f"/devices/{device_id}?page={page_id}",
                   err=f"Quelle „{source_id}“ ist nicht eingerichtet ({known_ids}).")
    if not stop_id:
        return _go(f"/devices/{device_id}?page={page_id}", err="Keine Haltestelle gewählt.")
    known, slow = _known_lines_bounded(source_id, stop_id, station_group)
    watch = widget.setdefault("options", {}).setdefault("watch", [])
    for existing in watch:
        if (str(existing.get("source")), str(existing.get("stop_id")),
                existing.get("station_group") or None) == (source_id, stop_id, station_group):
            return _go(f"/devices/{device_id}?page={page_id}",
                       err=f"{label or stop_id} steht schon auf der Liste.")
    watch.append(
        {
            "source": source_id,
            "stop_id": stop_id,
            "station_group": station_group,
            "label": label or stop_id,
            "lines": known,
            "known_lines": known,
            "rows": 3,
        }
    )
    _save(db, device, config)
    message = f"{label or stop_id} hinzugefügt."
    if slow:
        message += (" Die Linien haben zu lange gebraucht — später „Linien neu laden“ drücken, "
                    "dann stehen sie in der Auswahl.")
    return _go(f"/devices/{device_id}?page={page_id}", msg=message)


@router.post("/devices/{device_id}/page/{page_id}/station/{index}/lines")
async def station_lines(
    request: Request,
    device_id: str,
    page_id: str,
    index: int,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    widget_index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= widget_index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    watch = widgets[widget_index].setdefault("options", {}).setdefault("watch", [])
    if not (0 <= index < len(watch)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Haltestelle nicht gefunden.")
    entry = watch[index]
    # checkboxes *and* the free-text field: a line the discovery call missed must
    # still be selectable, so the two sources are merged instead of either/or
    checked = [str(x) for x in form.getlist("lines")]
    extra = [x.strip() for x in str(form.get("lines_text", "")).split(",") if x.strip()]
    entry["lines"] = list(dict.fromkeys(checked + extra))
    entry["rows"] = _form_int(form, "rows", 3, lo=1, hi=6)
    entry["direction"] = str(form.get("direction", "")).strip()
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Haltestelle gespeichert.")


@router.post("/devices/{device_id}/page/{page_id}/station/{index}/relearn")
async def station_relearn(request: Request, device_id: str, page_id: str, index: int,
                          user: Annotated[User, Depends(require_web_user)],
                          db: Annotated[OrmSession, Depends(get_db)]):
    """Re-discover the lines at this stop and merge them into the checkbox list.

    Stations are added at some point in time; the line set changes (night lines,
    seasonal services, a new route). This is the "ask again" button, and it never
    drops a line you already selected.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    widget_index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= widget_index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    watch = widgets[widget_index].setdefault("options", {}).setdefault("watch", [])
    if not (0 <= index < len(watch)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Haltestelle nicht gefunden.")
    entry = watch[index]
    found = _known_lines_for(entry.get("source", "wl"), entry.get("stop_id", ""),
                             entry.get("station_group"))
    merged = set(found) | set(entry.get("known_lines") or []) | set(entry.get("lines") or [])
    entry["known_lines"] = sorted(merged, key=lambda s: (len(s), s))
    _save(db, device, config)
    if not found:
        return _go(f"/devices/{device_id}?page={page_id}",
                   err="Quelle nicht erreichbar — die Linienliste bleibt unverändert.")
    return _go(f"/devices/{device_id}?page={page_id}",
               msg=f"{len(entry['known_lines'])} Linien an dieser Haltestelle bekannt.")


@router.post("/devices/{device_id}/page/{page_id}/station/{index}/delete")
async def station_delete(
    request: Request,
    device_id: str,
    page_id: str,
    index: int,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    widget_index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if 0 <= widget_index < len(widgets):
        watch = widgets[widget_index].setdefault("options", {}).setdefault("watch", [])
        if 0 <= index < len(watch):
            watch.pop(index)
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}", msg="Haltestelle entfernt.")


# --------------------------------------------------- places & symbols (M2b)
# Weather and quotes need a *choice*, not a default: the board ships with no
# location, and the user picks any place by name. The geocoder is Open-Meteo's,
# so no key and no coordinates in a config file.
@router.get("/geo")
def geo_search(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    q: str = "",
    device_id: str = "",
    page_id: str = "",
    widget: int = 0,
):
    # names come back in the local language; the UI itself is German-only today,
    # so ask the geocoder for German and keep "Wien" instead of "Vienna"
    results = weather.search(q, count=8, lang="de")
    return _render(
        request,
        "_geo.html",
        user=user,
        results=results,
        query=q,
        device_id=device_id,
        page_id=page_id,
        widget=widget,
    )


@router.post("/devices/{device_id}/page/{page_id}/place")
async def widget_place(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[index]
    if not str(widget.get("type", "")).startswith("weather."):
        return _go(f"/devices/{device_id}?page={page_id}", err="Dieses Widget nimmt keinen Ort.")

    options = widget.setdefault("options", {})
    if form.get("clear"):
        for key in ("place", "lat", "lon", "tz"):
            options.pop(key, None)
        _save(db, device, config)
        return _go(f"/devices/{device_id}?page={page_id}", msg="Ort entfernt.")

    if form.get("days"):
        # the forecast length belongs to the same widget, so it rides along here
        options["days"] = _form_int(form, "days", 3, lo=2, hi=5)
        _save(db, device, config)
        return _go(f"/devices/{device_id}?page={page_id}", msg="Vorhersagelänge gespeichert.")

    try:
        lat = float(str(form.get("lat", "")))
        lon = float(str(form.get("lon", "")))
    except ValueError:
        return _go(f"/devices/{device_id}?page={page_id}", err="Wähle einen Ort aus der Liste.")
    options["lat"] = round(lat, 4)
    options["lon"] = round(lon, 4)
    options["place"] = str(form.get("place", "")).strip()[:60]
    tz = str(form.get("tz", "")).strip()
    if tz:
        options["tz"] = tz[:64]
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}",
               msg=f"Wetterort auf {options['place'] or 'den gewählten Punkt'} gesetzt.")


@router.post("/devices/{device_id}/page/{page_id}/symbols")
async def widget_symbols(
    request: Request,
    device_id: str,
    page_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, device_id)
    config = _config(device)
    page = _find_page(config, page_id)
    if page is None:
        raise HTTPException(404, "Seite nicht gefunden")
    index = _form_int(form, "widget", -1)
    widgets = page.get("widgets", [])
    if not (0 <= index < len(widgets)):
        return _go(f"/devices/{device_id}?page={page_id}", err="Widget nicht gefunden.")
    widget = widgets[index]
    if widget.get("type") != "stocks.quote":
        return _go(f"/devices/{device_id}?page={page_id}", err="Dieses Widget nimmt keine Symbole.")

    raw = str(form.get("symbols", ""))
    symbols: list[str] = []
    for token in raw.replace(";", ",").split(","):
        symbol = token.strip().upper()
        if symbol and symbol not in symbols:
            symbols.append(symbol[:12])
    widget.setdefault("options", {})["symbols"] = symbols[:4]
    _save(db, device, config)
    return _go(f"/devices/{device_id}?page={page_id}",
               msg=f"Verfolgt: {', '.join(symbols[:4]) or 'nichts'}.")


# -------------------------------------------------------------------- search
def default_source_id() -> str:
    """The network a search should use when the picker did not name one.

    "wl" first because that is the default deployment; else whatever the first
    configured source is. Empty string only when nothing is configured at all.
    """
    if "wl" in runtime.adapters:
        return "wl"
    return next(iter(runtime.adapters), "")


@router.get("/search")
def search(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    q: str = "",
    device_id: str = "",
    page_id: str = "",
    widget: int = 0,
    source: str = "",
):
    # An unknown or empty picker value falls back to the default network instead
    # of searching with an adapter that does not exist. The resolved id is what
    # the fragment posts back, so the watch entry and the search always agree.
    source_id = source if source in runtime.adapters else default_source_id()
    ctx = {
        "user": user,
        "results": [],
        "device_id": device_id,
        "page_id": page_id,
        "widget": widget,
        "source": source_id,
    }
    if len(q.strip()) < 2:
        return _render(request, "_search.html", **ctx)
    adapter = runtime.adapters.get(source_id)
    if adapter is None:
        return _render(request, "_search.html", error="Keine Quelle eingerichtet.", **ctx)
    try:
        ctx["results"] = adapter.search_stops(q, limit=8)
    except Exception as exc:
        log.warning("station search failed: %s", exc)
        return _render(request, "_search.html", error="Die Suche ist fehlgeschlagen.", **ctx)
    return _render(request, "_search.html", **ctx)


# ------------------------------------------------------------------- preview
@router.get("/devices/{device_id}/preview.png")
def device_preview(
    request: Request,
    device_id: str,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
    page: str = "",
):
    device = _owned_device(db, user, device_id)
    config = _config(device)
    # the saved theme, unless the theme editor asks for an unsaved one: query
    # fields (preset / mode / font / ...) override it for this one image only
    theme_raw: dict[str, Any] = dict(config.get("theme") or {})
    overrides = {k: v for k, v in request.query_params.items()
                 if k == "preset" or k in board_theme.OPTIONS}
    if "preset" in overrides:
        theme_raw = {}
    theme_raw.update(overrides)
    theme = board_theme.from_dict(theme_raw)
    page_def = _find_page(config, page)
    if page_def is None:
        raise HTTPException(404, "Seite nicht gefunden")
    band, _evaluation, _plan = band_for_device(
        db, device.id, now=runtime.now(), locale=config.get("locale") or "de"
    )
    frame = runtime.render(page_def, locale=config.get("locale", "de"), band=band, theme=theme)
    buf = BytesIO()
    frame.image.save(buf, format="PNG")
    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Config-Version": str(device.config_version)},
    )


# --------------------------------------------------------------------- plans
@router.get("/plans")
def plans_page(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    devices = list(db.scalars(select(Device).where(Device.user_id == user.id)))
    plans = list(
        db.scalars(select(Plan).where(Plan.created_by == user.id).order_by(Plan.target_time))
    )
    return _render(request, "plans.html", user=user, devices=devices, plans=plans)


@router.post("/plans")
async def plans_create(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    """Create a plan: a route (start → destination by a clock time) or a train.

    The route form posts `origin`, `destination` and `arrive_by`; the ride time
    is estimated from the stop distance unless `ride_min` says otherwise, and
    `lead_minutes` becomes walk + ride so the catch engine counts down to the
    moment you have to leave. The older "catch this train" form still works: it
    posts `stop_name`/`stop_id`, `line` and `target_time`.
    """
    form = await request.form()
    _check_csrf(request, form)
    device = _owned_device(db, user, str(form.get("device_id", "")))
    arrive_raw = (str(form.get("arrive_by", "")).strip()
                  or str(form.get("target_time", "")).strip())
    try:
        target = time.fromisoformat(arrive_raw)
    except ValueError:
        return _go("/plans", err="Bitte gib eine gültige Uhrzeit ein.")
    target_date = None
    raw_date = str(form.get("target_date", "")).strip()
    if raw_date:
        try:
            target_date = date.fromisoformat(raw_date)
        except ValueError:
            return _go("/plans", err="Bitte gib ein gültiges Datum ein.")
    weekdays = [int(x) for x in form.getlist("weekdays") if str(x).isdigit()]

    origin_id = str(form.get("stop_id", "")).strip()
    origin_text = (str(form.get("origin", "")).strip()
                   or str(form.get("stop_name", "")).strip())
    dest_id = str(form.get("dest_stop_id", "")).strip()
    dest_text = str(form.get("destination", "")).strip()

    origin: dict[str, Any] | None = None
    if origin_id:
        # an id from the old form is trusted; the stop list may not be downloaded
        origin = places_provider.stop_by_id(origin_id) or {
            "stop_id": origin_id,
            "name": origin_text or origin_id,
            "lat": None,
            "lon": None,
        }
    elif origin_text:
        origin = places_provider.find_stop(origin_text)
        if origin is None:
            return _go("/plans", err=_stop_error("Start", origin_text))
    if origin is None:
        return _go("/plans", err="Bitte einen Start angeben — Name oder Haltestellen-ID.")

    dest: dict[str, Any] | None = None
    if dest_id:
        dest = places_provider.stop_by_id(dest_id) or {
            "stop_id": dest_id,
            "name": dest_text or dest_id,
            "lat": None,
            "lon": None,
        }
    elif dest_text:
        dest = places_provider.find_stop(dest_text)
        if dest is None:
            return _go("/plans", err=_stop_error("Ziel", dest_text))

    line = str(form.get("line", "")).strip()[:16]
    direction = str(form.get("direction", "")).strip()[:120]
    walk = _form_int(form, "walk_min", 10, lo=0, hi=60)
    ride = _form_int(form, "ride_min", 0, lo=0, hi=180)

    if dest is not None:
        if ride <= 0:
            estimated = route_plan.ride_minutes(origin, dest)
            if estimated is None:
                return _go("/plans", err="Für diese Verbindung kenne ich keine Fahrzeit — "
                                          "bitte die Minuten im Feld „Fahrt“ angeben.")
            ride = estimated
        lead = walk + ride
        mode = "leave_by"
    else:
        # the old shape: a specific train, with a manual buffer to the platform
        lead = _form_int(form, "lead_minutes", 8, lo=0, hi=240)
        walk = ride = 0
        mode = "catch" if line else "leave_by"

    plan = Plan(
        device_id=device.id,
        created_by=user.id,
        title=str(form.get("title", "")).strip()[:120] or "Plan",
        source_id="wl",
        stop_id=origin["stop_id"],
        stop_name=origin["name"],
        dest_stop_id=dest["stop_id"] if dest else "",
        dest_name=dest["name"] if dest else "",
        line=line,
        direction=direction,
        target_time=target,
        target_date=target_date,
        weekdays=weekdays or None,
        lead_minutes=lead,
        ride_min=ride,
        walk_min=walk,
        mode=mode,
        warns_before_minutes=_form_int(form, "warns_before", 60, lo=0, hi=1440),
        notes=str(form.get("notes", "")).strip(),
    )
    db.add(plan)
    db.commit()
    if dest is not None:
        return _go("/plans", msg=f"Plan angelegt — los um {plan.leave_at:%H:%M}.")
    return _go("/plans", msg="Plan angelegt.")


def _stop_error(field: str, text: str) -> str:
    hits = places_provider.suggest_stops(text)
    if hits:
        names = ", ".join(hit["name"] for hit in hits)
        return f"{field} „{text}“ nicht gefunden — meintest du {names}?"
    return f"{field} „{text}“ nicht gefunden. Tippe einen Namen wie „Nestroyplatz“."


@router.post("/plans/{plan_id}/done")
async def plans_done(
    plan_id: str,
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    plan = db.get(Plan, uuid.UUID(plan_id))
    if plan is None or plan.created_by != user.id:
        raise HTTPException(404, "Plan nicht gefunden")
    complete_plan(db, plan)
    return _go("/plans", msg="Plan erledigt.")


@router.post("/plans/{plan_id}/toggle")
async def plans_toggle(
    plan_id: str,
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    plan = db.get(Plan, uuid.UUID(plan_id))
    if plan is None or plan.created_by != user.id:
        raise HTTPException(404, "Plan nicht gefunden")
    plan.is_active = not plan.is_active
    db.commit()
    return _go("/plans", msg="Plan aktualisiert.")


@router.post("/plans/{plan_id}/delete")
async def plans_delete(
    plan_id: str,
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    plan = db.get(Plan, uuid.UUID(plan_id))
    if plan is None or plan.created_by != user.id:
        raise HTTPException(404, "Plan nicht gefunden")
    db.delete(plan)
    db.commit()
    return _go("/plans", msg="Plan gelöscht.")


# ------------------------------------------------------------------- invites
@router.get("/invites")
def invites_page(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    if user.role != "admin":
        return _go("/", err="Nur die Verwaltung darf einladen.")
    invites = list(
        db.scalars(select(Invite).where(Invite.used_at.is_(None)).order_by(Invite.created_at))
    )
    return _render(request, "invites.html", user=user, invites=invites)


@router.post("/invites")
async def invites_create(
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    if user.role != "admin":
        return _go("/", err="Nur die Verwaltung darf einladen.")
    code = new_invite_code()
    invite = Invite(
        code=code,
        created_by=user.id,
        email=str(form.get("email", "")).strip().lower() or None,
        role="admin" if str(form.get("role")) == "admin" else "user",
        expires_at=datetime.now(UTC).replace(microsecond=0)
        + timedelta(hours=settings().invite_ttl_hours),
    )
    db.add(invite)
    db.commit()
    return _go("/invites", msg=f"Einladung erstellt: {code}")


@router.post("/invites/{invite_id}/delete")
async def invites_delete(
    invite_id: str,
    request: Request,
    user: Annotated[User, Depends(require_web_user)],
    db: Annotated[OrmSession, Depends(get_db)],
):
    form = await request.form()
    _check_csrf(request, form)
    invite = db.get(Invite, uuid.UUID(invite_id))
    if invite is not None:
        db.delete(invite)
        db.commit()
    return _go("/invites", msg="Einladung gelöscht.")


# ------------------------------------------------------------------- sources
@router.get("/sources")
def sources_page(request: Request, user: Annotated[User, Depends(require_web_user)]):
    rows = []
    for source in runtime.sources_configured:
        adapter = runtime.adapters.get(source.id)
        health = adapter.health() if adapter else {"ok": False, "error": "not built"}
        rows.append({"id": source.id, "kind": source.kind, "label": source.label, "health": health})
    return _render(request, "sources.html", user=user, sources=rows)


__all__ = ["LoginRequired", "router", "sha256", "validate_page"]
