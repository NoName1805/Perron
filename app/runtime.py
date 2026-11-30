"""Process-wide runtime: adapters, pages, fetcher.

Kept separate from `main.py` so routers (web, device) can import it without
importing the app object and creating a cycle.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from app.config import load_pages, load_sources, settings
from app.fetch import make_fetcher
from app.render.page import render_page, validate_page
from app.sources.base import Source, SourceAdapter
from app.sources.registry import build

log = logging.getLogger(__name__)


class Runtime:
    def __init__(self) -> None:
        self.adapters: dict[str, SourceAdapter] = {}
        self.pages: list[dict[str, Any]] = []
        self.sources_configured: list[Source] = []

    def load(self) -> None:
        self.adapters.clear()
        self.sources_configured.clear()
        for raw in load_sources():
            source = Source(
                id=raw["id"],
                kind=raw["kind"],
                options=raw.get("options") or {},
                label=raw.get("label") or raw["id"],
            )
            self.sources_configured.append(source)
            try:
                self.adapters[source.id] = build(source)
            except ValueError as exc:  # unknown adapter kind: skip, keep serving
                log.warning("skipping source %s: %s", source.id, exc)
        self.pages = load_pages()
        for page in self.pages:
            problems = validate_page(page)
            if problems:
                log.warning("page %s has problems: %s", page.get("id"), problems)
        log.info("runtime loaded: %d adapters, %d pages", len(self.adapters), len(self.pages))

    def close(self) -> None:
        for adapter in self.adapters.values():
            close = getattr(adapter, "close", None)
            if callable(close):
                close()

    def fetcher(self):
        return make_fetcher(self.adapters)

    def now(self) -> datetime:
        return datetime.now(tz()).replace(microsecond=0)

    def page(self, key: str | None) -> dict[str, Any] | None:
        pages = self.pages
        if not pages:
            return None
        if key is None:
            return pages[0]
        for page in pages:
            if str(page.get("id")) == key:
                return page
        if key.isdigit() and int(key) < len(pages):
            return pages[int(key)]
        return None

    def render(
        self,
        page: dict[str, Any],
        *,
        locale: str | None = None,
        system: dict | None = None,
        band: dict | None = None,
        theme=None,
    ):
        return render_page(
            page,
            fetch=self.fetcher(),
            system=system or {},
            now=self.now(),
            locale=locale or page.get("locale") or settings().default_locale,
            band=band,
            theme=theme,
        )


runtime = Runtime()


def tz():
    from zoneinfo import ZoneInfo

    return ZoneInfo(settings().timezone)
