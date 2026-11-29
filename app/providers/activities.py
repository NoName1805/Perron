"""Free group activities in Vienna — one per day, from a curated list.

Why a curated file and not an API: there is no open, keyless feed of "what is
free in Vienna today". Eventbrite wants a key, wien.gv.at has no events endpoint,
the aggregator sites are listicles whose links rot. The honest alternative is a
small, editable catalog (`data/activities.json`) of activities that are *free and
repeat* — parks, free museum entry, hikes, markets, library, free tours — filtered
by weekday and season, with the choice rotating deterministically.

Consequences that are deliberately accepted:

* no "tonight only" events; this cannot know about them,
* the texts are written once and checked by a human, not scraped,
* a wrong entry is fixed by editing JSON, not by redeploying code.

The rotation is a function of the date, so the whole fleet shows the same idea on
the same day — and the frame's ETag stays stable within that day.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

CATALOG = Path("data/activities.json")
REQUIRED = ("id", "title", "detail", "area")


def _catalog_path(custom: str | None = None) -> Path:
    return Path(custom) if custom else CATALOG


def load(path: str | None = None) -> list[dict[str, Any]]:
    """Read and validate the catalog. Bad entries are skipped, not fatal."""
    file = _catalog_path(path)
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("activity catalog missing at %s", file)
        return []
    except json.JSONDecodeError as exc:
        log.warning("activity catalog is not valid JSON (%s): %s", file, exc)
        return []

    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("activities") or []:
        if not isinstance(item, dict):
            continue
        if any(not str(item.get(key) or "").strip() for key in REQUIRED):
            log.warning("activity without %s: %r", "/".join(REQUIRED), item.get("id"))
            continue
        name = str(item["id"])
        if name in seen:
            log.warning("duplicate activity id %r — skipped", name)
            continue
        seen.add(name)
        entries.append(item)
    return entries


def fits(item: dict[str, Any], when: datetime) -> bool:
    """Does this activity belong to `when`? Weekday 0 = Monday."""
    rule = item.get("when") or {}
    weekdays = rule.get("weekdays")
    if weekdays and when.weekday() not in [int(day) % 7 for day in weekdays]:
        return False
    months = rule.get("months")
    return not (months and when.month not in [int(month) for month in months])


def matches_filters(item: dict[str, Any], opts: dict[str, Any]) -> bool:
    """Optional narrowing by area text or tag (both case-insensitive substrings)."""
    area = str(opts.get("area") or "").strip().casefold()
    if area and area not in str(item.get("area") or "").casefold():
        return False
    tag = str(opts.get("tag") or "").strip().casefold()
    if tag:
        tags = [str(t).casefold() for t in item.get("tags") or []]
        if not any(tag in candidate for candidate in tags):
            return False
    return True


def today(
    now: datetime | None = None,
    *,
    offset: int = 0,
    path: str | None = None,
    **opts: Any,
) -> dict[str, Any]:
    """The activity for today (or an empty dict when nothing fits).

    `offset` shifts the pick, so two boards in the same flat can show different
    ideas instead of the same one — and a "another idea" button has something to
    do. The pick is stable for the whole day.
    """
    when = now or datetime.now().astimezone()
    everything = [item for item in load(path) if fits(item, when)]
    entries = [item for item in everything if matches_filters(item, opts)]
    filtered_out = False
    if not entries:
        # A filter that matches nothing today (a hike on a rainy Friday in
        # November) should not leave the widget saying "no idea" — better to show
        # something free than nothing, and say the filter was not applied.
        entries, filtered_out = everything, bool(everything)
    if not entries:
        return {}
    index = (when.date().toordinal() + max(0, int(offset))) % len(entries)
    item = entries[index]
    return {
        "activity": item,
        "title": item.get("title", ""),
        "detail": item.get("detail", ""),
        "area": item.get("area", ""),
        "tags": list(item.get("tags") or []),
        "link": item.get("link", ""),
        "count": len(entries),
        "filtered_out": filtered_out,
    }


__all__ = ["fits", "load", "today"]
