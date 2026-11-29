"""Settings (env / file driven). No secrets are ever required to run locally."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PERRON_", env_file=".env", extra="ignore")

    base_url: str = "http://localhost:8099"
    timezone: str = "Europe/Vienna"
    default_locale: str = "de"
    data_dir: Path = Path("data")
    sources_file: Path | None = None
    pages_file: Path | None = None
    # Wiener Linien fair use: never below 15 s, we default to 30 s
    wl_ttl_s: int = 30
    log_level: str = "INFO"

    # --- persistence (M3) -------------------------------------------------
    # empty = SQLite file at data/perron.db; production sets a Postgres URL
    database_url: str = ""
    # set when serving over TLS (board.example.org behind HAProxy)
    secure_cookies: bool = False
    # frames are device data: default-deny. Set 1 for the file-page dev preview.
    allow_anon_frames: bool = False
    # only trust X-Forwarded-For when actually behind HAProxy/uvicorn proxy
    trust_proxy: bool = False
    # device request signing: off | optional | required (see app/device_auth.py)
    device_signing: str = "optional"
    signature_skew_s: int = 300
    nonce_ttl_s: int = 600
    # browser sessions: idle timeout and hard cap
    session_idle_hours: int = 24 * 7
    session_absolute_days: int = 30
    # download the OGD stop list on first boot when data/cache is empty
    auto_sync_stops: bool = True
    # /health shows source + db detail; turn off for a public deployment
    health_detail: bool = True
    # /docs, /redoc and /openapi.json describe the whole API to anyone who asks.
    # Off by default; set PERRON_DOCS_ENABLED=1 to work with them locally.
    docs_enabled: bool = False
    # Host header allow-list (comma separated); TrustedHostMiddleware uses it
    allowed_hosts: str = "localhost,127.0.0.1,testserver"
    # dev convenience: create the schema on boot when the database is empty
    auto_create_schema: bool = True
    invite_ttl_hours: int = 72
    enrollment_ttl_minutes: int = 15

    # --- catch engine (M5) ------------------------------------------------
    sweeper_enabled: bool = True
    sweep_interval_s: int = 20

    # --- non-transit providers (keyless) ----------------------------------
    # Open-Meteo is CC BY 4.0 and free; 10 min is far below their fair-use bar
    # and matches how often a departure board is allowed to change its weather.
    weather_ttl_s: int = 600
    # Yahoo chart endpoint: 5 min, with a 30 s floor per symbol between calls.
    markets_ttl_s: int = 300

    # --- passkeys (WebAuthn) ---------------------------------------------
    # Empty = derive from base_url, which is what production wants. Set only
    # when the Relying Party ID must differ (e.g. a local http:// dev origin
    # cannot hold passkeys at all — they need a secure context).
    webauthn_rp_id: str = ""
    webauthn_rp_name: str = "Perron"
    webauthn_origin: str = ""

    # --- retention ---------------------------------------------------------
    # 0 disables. plan_events and audit_log grow slowly but forever without this.
    retention_days: int = 90
    retention_interval_h: int = 6

    @property
    def rp_id(self) -> str:
        """WebAuthn Relying Party ID: the registrable domain, no scheme/port."""
        if self.webauthn_rp_id:
            return self.webauthn_rp_id
        from urllib.parse import urlsplit

        host = urlsplit(self.base_url).hostname or "localhost"
        return host

    @property
    def rp_origin(self) -> str:
        """Expected origin — the browser sends this in `clientDataJSON`."""
        if self.webauthn_origin:
            return self.webauthn_origin.rstrip("/")
        return self.base_url.rstrip("/")

    @property
    def sources_path(self) -> Path:
        return self.sources_file or self.data_dir / "sources.json"

    @property
    def pages_path(self) -> Path:
        return self.pages_file or self.data_dir / "pages.json"


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()


DEFAULT_SOURCES = {
    # Wiener Linien is first: it is the source every board uses, and tests pin it.
    "sources": [
        {
            "id": "wl",
            "kind": "wienerlinien_ogd",
            "label": "Wiener Linien",
            "options": {"ttl_s": 30, "min_interval_s": 15},
        },
        {
            "id": "oebb",
            "kind": "oebb_hafas",
            "label": "ÖBB / Scotty",
            "options": {"ttl_s": 60, "min_interval_s": 45},
        },
    ],
}


def ensure_default_sources() -> bool:
    """A fresh install (wheel, no data dir) still needs one source to work with."""
    path = settings().sources_path
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(DEFAULT_SOURCES, indent=2) + "\n", encoding="utf-8")
    return True


def allowed_hosts() -> set[str]:
    """Hostnames this deployment answers to (Host header + CSRF origin check)."""
    raw = os.environ.get("PERRON_ALLOWED_HOSTS") or settings().allowed_hosts
    hosts = {h.strip().lower().split(":")[0] for h in raw.split(",") if h.strip()}
    base = settings().base_url
    if "://" in base:
        from urllib.parse import urlsplit

        hostname = (urlsplit(base).hostname or "").lower()
        if hostname:
            hosts.add(hostname)
    return hosts


def load_sources(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or settings().sources_path
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("sources") or data) if isinstance(data, dict) else list(data)


def load_pages(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or settings().pages_path
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("pages") or data) if isinstance(data, dict) else list(data)


def tz():
    from zoneinfo import ZoneInfo

    return ZoneInfo(os.environ.get("PERRON_TIMEZONE", settings().timezone))
