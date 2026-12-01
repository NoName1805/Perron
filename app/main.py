"""Perron — FastAPI app.

Two faces:

*  **Browser UI** (`app/routes_web.py`): login, pairing, page builder, plans.
   Server-rendered Jinja2 + HTMX, cookie sessions, CSRF.
*  **Device API** (`app/routes_device.py`): enrollment, heartbeat and the raw
   26 928-byte 1-bit frame. Bearer tokens, ETag/304.

`/health`, `/api/*` and `/preview.png` stay open (read-only, no user data) so a
deployment can be inspected without an account.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import db as database
from app import middleware
from app.config import ensure_default_sources, load_pages, settings, tz
from app.render.canvas import BYTES_PER_ROW, HEIGHT
from app.render.page import LAYOUTS
from app.render.widgets import REGISTRY
from app.routes_device import router as device_router
from app.routes_web import LoginRequired, templates
from app.routes_web import router as web_router
from app.runtime import runtime
from app.scheduler import PlanSweeper, RetentionJob
from app.sources.base import StopRef
from app.version import version_info, version_string

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    level = getattr(logging, settings().log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    if settings().auto_create_schema:
        database.create_all()
    ensure_default_sources()
    if settings().auto_sync_stops:
        import threading
        from pathlib import Path

        from app.tools.sync_stops import ensure as ensure_stops

        stops_csv = Path(settings().data_dir) / "cache" / "haltepunkte.csv"
        threading.Thread(target=ensure_stops, args=(stops_csv,), daemon=True).start()
    runtime.load()
    sweeper = PlanSweeper()
    if settings().sweeper_enabled:
        sweeper.start()
    retention = RetentionJob()
    if settings().retention_days > 0:
        retention.start()
    log.info(
        "ready · %d source(s) · %d page(s) · db=%s",
        len(runtime.adapters),
        len(runtime.pages),
        database.database_url().split("://", 1)[0],
    )
    yield
    await sweeper.stop()
    await retention.stop()
    runtime.close()



app = FastAPI(
    title="Perron",
    version=version_string(),
    lifespan=lifespan,
    description="E-ink departure board backend — Wien U-Bahn/tram (v1)",
    # A public deployment should not hand out a map of its own API surface.
    docs_url="/docs" if settings().docs_enabled else None,
    redoc_url="/redoc" if settings().docs_enabled else None,
    openapi_url="/openapi.json" if settings().docs_enabled else None,
)

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(web_router)
app.include_router(device_router)


# ------------------------------------------------------------ PWA entry points
# Both live at the root on purpose: a service worker served from /static/ can
# only control /static/ unless the host explicitly allows a wider scope, and the
# manifest's `start_url`/`scope` are resolved against its own directory.
@app.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/sw.js")
def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="text/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-store"},
    )
middleware.install(app)


# ------------------------------------------------------------------- errors
@app.exception_handler(LoginRequired)
def _login_required(_request: Request, exc: LoginRequired):
    target = f"/login?next={exc.next_url}" if exc.next_url not in ("", "/") else "/login"
    return RedirectResponse(target, status_code=303)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    if exc.status_code in (404, 409) and str(exc.detail) != "Not Found":
        return RedirectResponse("/?err=" + str(exc.detail).replace(" ", "+"), status_code=303)
    return _error_page(request, exc.status_code, str(exc.detail or ""))


# A request to a path that does not exist is not an HTTPException our routes
# raise, so Starlette's own 404 never reaches the handler above.
@app.exception_handler(StarletteHTTPException)
async def _http_error_starlette(request: Request, exc: StarletteHTTPException):
    return await _http_error(request, exc)


# What the error page says. The technical detail stays below in small type; the
# sentence above it is what a person needs (the bare-text 403 was a complaint).
_ERROR_TEXT: dict[int, tuple[str, str, str]] = {
    400: ("Ungültige Anfrage",
          "Die Anfrage war unvollständig oder falsch aufgebaut.",
          "Meist war ein Formular noch nicht fertig geladen. Lade die Seite neu "
          "und versuche es noch einmal."),
    401: ("Anmeldung nötig", "Für diese Seite musst du angemeldet sein.",
          "Melde dich an und öffne die Seite noch einmal."),
    403: ("Nicht erlaubt",
          "Diese Aktion durfte nicht ausgeführt werden.",
          "Das passiert, wenn eine Seite zu lange offen war oder ein Formular "
          "nicht vollständig geladen wurde. Lade die Seite neu und versuche es "
          "erneut; wenn es bleibt, melde dich neu an."),
    404: ("Seite nicht gefunden",
          "Diese Seite gibt es nicht (mehr).",
          "Vielleicht ist der Link veraltet oder die Seite wurde umbenannt."),
    405: ("Nicht unterstützt", "Diese Adresse nimmt diese Art von Anfrage nicht an.", ""),
}


def _error_page(request: Request, status: int, detail: str, *,
                title: str | None = None, message: str | None = None,
                hint: str | None = None):
    default_title, default_message, default_hint = _ERROR_TEXT.get(
        status, ("Fehler", "Da ist etwas schiefgelaufen.", ""))
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "user": None,
            "csrf": "",
            "msg": None,
            "err": None,
            "locale": "de",
            "status": status,
            "title": title or default_title,
            "message": message or default_message,
            "hint": hint if hint is not None else default_hint,
            "detail": detail,
        },
        status_code=status,
    )


# --------------------------------------------------------------------- meta
@app.get("/health")
def health() -> dict[str, Any]:
    sources = {sid: adapter.health() for sid, adapter in runtime.adapters.items()}
    info = version_info()
    if not settings().health_detail:
        return {
            "ok": all(bool(s.get("ok")) for s in sources.values()) if sources else False,
            "version": info["version"],
        }
    return {
        "ok": all(bool(s.get("ok")) for s in sources.values()) if sources else False,
        "version": info["version"],
        "version_base": info["base"],
        "commit": info["commit"],
        "time": datetime.now(tz()).replace(microsecond=0).isoformat(),
        "frame_bytes": BYTES_PER_ROW * HEIGHT,
        "sources": sources,
        "pages": [p.get("id") for p in runtime.pages],
        "database": database.database_url().split("://", 1)[0],
    }


@app.get("/api", response_class=PlainTextResponse)
def api_index() -> str:
    return (
        "Perron API\n"
        "  GET  /health\n"
        "  GET  /api/sources         configured networks\n"
        "  GET  /api/catalog         layouts + widget types\n"
        "  GET  /api/pages           file-based pages (dev)\n"
        "  GET  /api/stops?q=&source=\n"
        "  GET  /api/departures?stop_id=&lines=\n"
        "  GET  /preview.png?page=   human-readable frame\n"
        "  GET  /api/v1/device/frame?page=   raw 1-bit frame (ETag/304)\n"
        "  POST /api/v1/device/enroll  POST /api/v1/device/enroll/poll\n"
        "  POST /api/v1/device/heartbeat\n"
        "  docs: /docs\n"
    )


@app.get("/api/sources")
def api_sources() -> dict[str, Any]:
    return {
        "sources": [
            {"id": s.id, "kind": s.kind, "label": s.label, "available": s.id in runtime.adapters}
            for s in runtime.sources_configured
        ]
    }


@app.get("/api/catalog")
def api_catalog() -> dict[str, Any]:
    return {
        "layouts": {name: list(slots) for name, slots in LAYOUTS.items()},
        "widgets": sorted(REGISTRY),
    }


@app.get("/api/pages")
def api_pages() -> dict[str, Any]:
    return {"pages": load_pages()}


def _anon_guard(request: Request) -> None:
    """Throttle the anonymous read API: these endpoints proxy somebody else's
    upstream, so an unlimited loop hammers Wiener Linien through this box."""
    from app.ratelimit import anon_limiter

    ip = request.client.host if request.client else "?"
    allowed, retry = anon_limiter.allow(f"read:{ip}")
    if not allowed:
        raise HTTPException(429, "too many requests", headers={"Retry-After": str(retry)})


@app.get("/api/stops")
def api_stops(
    request: Request,
    q: str = Query(..., min_length=2),
    source: str = "wl",
    limit: int = 12,
):
    _anon_guard(request)
    adapter = runtime.adapters.get(source)
    if adapter is None:
        raise HTTPException(404, f"source {source!r} not available")
    refs = adapter.search_stops(q, limit=limit)
    return {
        "source": source,
        "query": q,
        "stops": [
            {
                "stop_id": r.stop_id,
                "name": r.name,
                "station_group": r.station_group,
                "detail": r.detail,
                "lines": list(r.lines),
            }
            for r in refs
        ],
    }


@app.get("/api/departures")
def api_departures(
    request: Request,
    source: str = "wl",
    stop_id: str = "",
    lines: str = "",
    horizon_min: int = 120,
    max_rows: int = 12,
):
    _anon_guard(request)
    adapter = runtime.adapters.get(source)
    if adapter is None:
        raise HTTPException(404, f"source {source!r} not available")
    if not stop_id:
        raise HTTPException(422, "stop_id is required")
    wanted = tuple(x.strip() for x in lines.split(",") if x.strip())
    ref = StopRef(source_id=source, stop_id=stop_id, name="", lines=wanted, station_group=stop_id)
    now = runtime.now()
    result = adapter.departures([ref], horizon_min=horizon_min, max_rows=max_rows, now=now)
    return {
        "source": source,
        "stop_id": stop_id,
        "ok": result.ok,
        "age_s": result.age_s,
        "error": result.error,
        "departures": [
            {
                "line": d.line,
                "mode": d.mode,
                "towards": d.towards,
                "planned": d.planned.isoformat(),
                "real": d.real.isoformat() if d.real else None,
                "countdown_min": d.minutes_until(now),
                "platform": d.platform,
                "realtime": d.is_realtime,
                "night": bool(d.extra.get("night")),
            }
            for d in result.departures
        ],
    }


@app.get("/preview.png")
def preview(request: Request, page: str | None = None, locale: str | None = None):
    page_def = runtime.page(page)
    if page_def is None:
        # a fresh install has no file pages; answer honestly instead of bouncing
        # an <img> request through the HTML 404 redirect
        return PlainTextResponse("no file pages configured", status_code=404)
    frame = runtime.render(page_def, locale=locale)
    buf = BytesIO()
    frame.image.save(buf, format="PNG")
    etag = f'"{frame.etag}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(
        buf.getvalue(),
        media_type="image/png",
        headers={
            "ETag": etag,
            "X-Frame-Etag": frame.etag,
            "X-Next-Wake": str(frame.next_wake_s),
            "Cache-Control": "no-store",
        },
    )


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    log.exception("unhandled error: %s", exc)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": type(exc).__name__}, status_code=500)
    return _error_page(
        request, 500, type(exc).__name__,
        message="Da ist etwas schiefgelaufen.",
        hint="Der Fehler steht im Server-Log. Lade die Seite neu; bleibt es, "
             "hilft ein Blick hinein.",
    )
