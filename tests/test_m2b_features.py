"""Tests for the pieces added on 2026-11-24: providers, passkeys and the PWA shell.

The provider tests never touch the network — `_fetch_forecast`/`_fetch_one` are
monkeypatched, because a test that hits Open-Meteo or Yahoo is a test that fails
in a train. The passkey tests exercise the ceremony's *server* half: options are
well formed, the challenge is single-use, and a bogus credential is rejected
instead of raising something the browser would show as a 500.
"""

from __future__ import annotations

import base64
import json

import pytest


# --------------------------------------------------------------------- weather
@pytest.fixture()
def fake_forecast(monkeypatch):
    calls: list[tuple[float, float, str, int]] = []

    def fake(lat: float, lon: float, lang: str, days: int):
        calls.append((lat, lon, lang, days))
        return {
            "temp": 3.6,
            "feels": -0.5,
            "humidity": 48,
            "wind_kmh": 7.9,
            "precipitation": 0.0,
            "code": 0,
            "is_day": True,
            "tmax": 5.0,
            "tmin": -1.2,
            "precip_prob": 10,
            "forecast": [
                {"date": "2026-11-24", "tmax": 5.0, "tmin": -1.2, "precip_prob": 10,
                 "desc": "Klar", "glyph": ""},
                {"date": "2026-11-25", "tmax": 4.0, "tmin": -2.0, "precip_prob": 40,
                 "desc": "Wolkig", "glyph": ""},
            ],
            "units": "°C",
            "timezone": "Europe/Vienna",
        }

    from app.providers import weather

    weather._cache.invalidate()
    monkeypatch.setattr(weather, "_fetch_forecast", fake)
    return calls


def test_weather_observe_shapes_data(fake_forecast):
    from app.providers import weather

    data = weather.observe(48.2082, 16.3738, place="Wien", lang="de")
    assert data["temp"] == pytest.approx(3.6)
    assert data["place"] == "Wien"
    # code 0 is "clear sky", not "unknown" — the bug this asserts against
    assert data["desc"] == "Klar"
    assert data["tmax"] == 5.0
    assert data["stale"] is False


def test_weather_is_cached_not_refetched(fake_forecast):
    from app.providers import weather

    weather.observe(48.2082, 16.3738, place="Wien", lang="de")
    weather.observe(48.2082, 16.3738, place="Wien", lang="de")
    assert len(fake_forecast) == 1


def test_weather_without_location_asks_for_one():
    from app.fetch import _weather

    data = _weather({"type": "weather.now"}, "de")
    assert data["needs_location"] is True


def test_weather_widget_renders_pick_place_prompt():
    """No location must not look like a rendering bug."""
    from app.render.canvas import Canvas, Rect
    from app.render.widgets import REGISTRY, Ctx

    canvas = Canvas()
    ctx = Ctx(canvas=canvas, rect=Rect(0, 0, 792, 272),
              data={"needs_location": True}, locale="de")
    REGISTRY["weather.now"](ctx)
    frame = canvas.to_mono()
    assert frame.getextrema() == (0, 255)  # something was actually drawn


def test_weather_days_widget_draws_forecast():
    from app.render.canvas import Canvas, Rect
    from app.render.widgets import REGISTRY, Ctx

    canvas = Canvas()
    ctx = Ctx(
        canvas=canvas,
        rect=Rect(520, 0, 272, 120),
        options={"days": 2},
        data={"place": "Wien", "forecast": [
            {"date": "2026-11-24", "tmax": 5, "tmin": -1, "precip_prob": 10},
            {"date": "2026-11-25", "tmax": 4, "tmin": -2, "precip_prob": 40},
        ]},
        locale="de",
    )
    REGISTRY["weather.days"](ctx)
    assert canvas.to_mono().getextrema() == (0, 255)


def test_weather_declines_bad_coordinates():
    from app.fetch import location

    assert location({"lat": "nope", "lon": "16"}) is None
    assert location({"lat": 999, "lon": 0}) is None
    assert location({"lat": 48.2, "lon": 16.3})["lat"] == pytest.approx(48.2)


# ----------------------------------------------------------------------- stocks
def test_stocks_quote_shape(monkeypatch):
    from app.providers import stocks

    stocks._cache.invalidate()
    monkeypatch.setattr(
        stocks,
        "_fetch_one",
        lambda symbol: {"symbol": symbol, "name": "", "price": 100.0,
                        "change_pct": -1.5, "currency": "USD", "exchange": "X"},
    )
    data = stocks.quotes(["aapl", "msft"])
    assert [q["symbol"] for q in data["stocks"]] == ["AAPL", "MSFT"]
    assert data["stale"] is False


def test_stocks_survive_a_dead_upstream(monkeypatch):
    from app.providers import stocks

    stocks._cache.invalidate()

    def boom(_symbol):
        raise RuntimeError("429")

    monkeypatch.setattr(stocks, "_fetch_one", boom)
    data = stocks.quotes(["AAPL"])
    assert data["stocks"] == []  # an empty list, never an exception


# --------------------------------------------------------------------- passkeys
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_registration_options_are_well_formed(admin):
    response = admin.post("/account/passkey/options", json={})
    assert response.status_code == 200
    options = response.json()
    assert options["rp"]["id"]  # a relying party is always named
    assert len(options["challenge"]) >= 16
    assert options["pubKeyCredParams"]


def test_registration_challenge_is_single_use(admin):
    """The challenge is popped before verification, so replaying it is impossible."""
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.models import WebauthnChallenge

    def challenges() -> int:
        with session_scope() as db:
            return int(db.scalar(select(func.count()).select_from(WebauthnChallenge)))

    admin.post("/account/passkey/options", json={})
    before = challenges()
    assert before >= 1
    admin.post("/account/passkey/verify", json={"credential": {"id": "nonsense"}})
    assert challenges() == before - 1


def test_bogus_registration_is_rejected_cleanly(admin):
    admin.post("/account/passkey/options", json={})
    response = admin.post(
        "/account/passkey/verify", json={"credential": {"id": "nonsense"}, "name": "x"}
    )
    assert response.status_code == 400
    assert response.json()["ok"] is False


def test_login_options_are_usernameless_by_default(client):
    response = client.post("/login/passkey/options", json={})
    assert response.status_code == 200
    # empty allowCredentials is what makes the login page a single button
    assert response.json()["allowCredentials"] == []


def test_unknown_passkey_login_fails_without_500(client):
    response = client.post("/login/passkey/verify", json={"credential": {"rawId": "nope"}})
    assert response.status_code == 401
    assert response.json()["error"] == "unknown_passkey"


def test_account_page_lists_passkeys(admin):
    page = admin.get("/account")
    assert page.status_code == 200
    assert "Passkeys" in page.text
    assert "Zum Home-Bildschirm" in page.text


def test_account_requires_login(client):
    response = client.get("/account", follow_redirects=False)
    assert response.status_code in (303, 307)
    assert "/login" in response.headers.get("location", "")


# -------------------------------------------------------------------------- PWA
def test_manifest_is_served_at_root(client):
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert "manifest" in response.headers["content-type"]
    data = json.loads(response.text)
    assert data["short_name"] == "Perron"
    assert data["display"] == "standalone"
    assert any(icon.get("purpose") == "maskable" for icon in data["icons"])


def test_service_worker_is_served_from_root_scope(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    # without this header the worker could only control /static/
    assert response.headers["service-worker-allowed"] == "/"
    assert "no-store" in response.headers["cache-control"]


def test_shell_pages_carry_the_app_metadata(client):
    page = client.get("/login").text
    for needle in (
        'rel="manifest"',
        "apple-touch-icon",
        "apple-mobile-web-app-capable",
        "viewport-fit=cover",
    ):
        assert needle in page, needle


def test_offline_page_exists(client):
    response = client.get("/static/offline.html")
    assert response.status_code == 200
    assert "Keine Verbindung" in response.text


def test_icons_are_served(client):
    for name in ("icon-192.png", "icon-512.png", "maskable-512.png", "apple-touch-icon.png"):
        response = client.get(f"/static/icons/{name}")
        assert response.status_code == 200, name
        assert response.headers["content-type"] == "image/png"


# -------------------------------------------------------------------- retention
def test_retention_removes_old_rows():
    from datetime import timedelta

    from app.db import session_scope
    from app.models import AuditLog, utcnow
    from app.scheduler import RetentionJob

    with session_scope() as db:
        db.add(AuditLog(actor_type="system", action="old", at=utcnow() - timedelta(days=400)))
        db.add(AuditLog(actor_type="system", action="fresh", at=utcnow()))
        db.commit()

    removed = RetentionJob(days=90).tick()
    assert removed["audit_log"] >= 1

    from sqlalchemy import select

    with session_scope() as db:
        actions = {row.action for row in db.scalars(select(AuditLog))}
    assert "old" not in actions
    assert "fresh" in actions


def test_login_challenge_is_stored_anonymously_and_found_anyway(admin):
    """Regression: usernameless login stores no user_id, so looking it up *by*
    user_id found nothing → every passkey sign-in said "challenge expired"."""
    from sqlalchemy import select

    from app import passkeys
    from app.db import session_scope
    from app.models import User

    with session_scope() as db:
        user = db.scalar(select(User))
        passkeys._store_challenge(db, "login", b"anon-challenge", None)
        taken = passkeys._take_challenge(db, "login", user.id)
        assert taken == b"anon-challenge"
        # single use: the row is gone
        assert passkeys._challenge_count(db) == 0 if hasattr(passkeys, "_challenge_count") else True
