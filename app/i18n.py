"""Tiny i18n layer (decision D17): English + German, no hard-coded strings.

    from app.i18n import t
    t("leave_in", "de", n=7)   -> "in 7 Min. losgehen"

Missing keys fall back to English, then to the key itself (never raises — a
broken translation must not blank the display).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

CATALOG_DIR = Path(__file__).parent / "locales"
DEFAULT_LOCALE = "en"
LOCALES = ("en", "de")


@lru_cache(maxsize=8)
def catalog(locale: str) -> dict[str, str]:
    path = CATALOG_DIR / f"{locale}.json"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def t(key: str, locale: str = DEFAULT_LOCALE, **params: object) -> str:
    text = catalog(locale).get(key) or catalog(DEFAULT_LOCALE).get(key) or key
    if params:
        try:
            return text.format(**params)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def normalize_locale(value: str | None) -> str:
    """'de-AT' / 'DE' / None -> 'de' | 'en'."""
    if not value:
        return DEFAULT_LOCALE
    base = value.replace("_", "-").split("-")[0].lower()
    return base if base in LOCALES else DEFAULT_LOCALE


def keys() -> set[str]:
    return set(catalog(DEFAULT_LOCALE))


def missing(locale: str) -> set[str]:
    """Keys present in English but not in `locale` — used by the CI test."""
    return keys() - set(catalog(locale))
