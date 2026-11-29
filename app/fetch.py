"""Page data composer: turns a widget definition into the data a widget draws.

This is the only place that knows about adapters *and* widgets, which keeps both
sides independent (decision D13/D14). It is also what computes the honest
`next_wake` from the sources a page actually uses.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from app.providers import activities, stocks, weather
from app.render.page import transit_data
from app.sources.base import SourceAdapter, StopRef

log = logging.getLogger(__name__)


def providers_default_locale() -> str:
    """Locale for provider text when the page does not pin one."""
    from app.config import settings

    return settings().default_locale

Fetcher = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


def watch_stop(watch: dict[str, Any], source_id: str) -> StopRef:
    """A watch entry from the device config -> StopRef."""
    stop_id = str(watch.get("stop_id") or watch.get("stopId") or "")
    return StopRef(
        source_id=source_id,
        stop_id=stop_id,
        name=str(watch.get("label") or ""),
        lines=tuple(watch.get("lines") or ()),
        station_group=str(watch.get("station_group") or stop_id or "") or None,
        detail=str(watch.get("detail") or ""),
    )


def location(opts: dict[str, Any]) -> dict[str, Any] | None:
    """The place a weather widget points at, or None when it has not been chosen.

    The board ships with **no default location** on purpose: a hardcoded city is
    wrong for everyone but its author. The web UI geocodes a name the user types
    and stores `{place, lat, lon, tz}` in the widget options.
    """
    try:
        lat = float(opts.get("lat"))
        lon = float(opts.get("lon"))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {
        "lat": lat,
        "lon": lon,
        "place": str(opts.get("place") or ""),
        "tz": str(opts.get("tz") or ""),
    }


def _weather(opts: dict[str, Any], lang: str) -> dict[str, Any]:
    spot = location(opts)
    kind = str(opts.get("type") or "weather.now")
    if spot is None:
        # no place chosen yet: the widget draws its placeholder, which is a much
        # better hint than an empty cell that looks like a bug
        return {"place": "", "needs_location": True}
    place = spot["place"]
    if kind == "weather.air":
        return weather.air(spot["lat"], spot["lon"], place=place, lang=lang)
    if kind == "sun.times":
        data = weather.observe(spot["lat"], spot["lon"], place=place, lang=lang)
        return data  # sunrise/sunset ride along with the current conditions
    if kind == "weather.days" or opts.get("days"):
        count = int(opts.get("days") or 3)
        return weather.days(spot["lat"], spot["lon"], place=place, lang=lang, count=count)
    return weather.observe(spot["lat"], spot["lon"], place=place, lang=lang)


def make_fetcher(adapters: dict[str, SourceAdapter]) -> Fetcher:
    def fetch(widget: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
        wtype = str(widget.get("type", ""))
        opts = dict(widget.get("options") or {})
        page_locale = str(page.get("locale") or providers_default_locale())
        opts["type"] = wtype
        now: datetime | None = opts.pop("_now", None)

        if wtype == "transit.monitor":
            return _transit(adapters, opts, now)
        if wtype == "transit.next":
            data = _transit(adapters, opts, now)
            candidates = [d for deps in (data.get("upcoming") or {}).values() for d in deps]
            data["next"] = min(candidates, key=lambda d: d.when) if candidates else None
            return data
        if wtype == "activity.today":
            return activities.today(
                now,
                offset=int(opts.get("offset") or 0),
                tag=opts.get("tag") or "",
                area=opts.get("area") or "",
            )
        if wtype == "plan.leave":
            # the device's home location is a fallback for stop and walk time, so
            # a plan does not have to repeat "I live here" on every page
            home = (page or {}).get("_home") or {}
            if home and not opts.get("stop_id"):
                opts["stop_id"] = home.get("stop_id")
                opts["label"] = opts.get("label") or home.get("stop_name")
                if not opts.get("walk_min"):
                    opts["walk_min"] = home.get("walk_min")
            return _plan_leave(adapters, opts, now)
        if wtype == "system.status":
            return {"label": opts.get("label", "")}
        if wtype in {"weather.now", "weather.days", "weather.air", "sun.times"}:
            return _weather(opts, page_locale)
        if wtype == "stocks.quote":
            return stocks.quotes(list(opts.get("symbols") or []), lang=page_locale)
        if wtype in {"clock.time", "text.static", "banner", "plan.catch", "egg"}:
            return {"text": opts.get("text", "")}
        return {}

    return fetch


def _hhmm(value: str) -> int | None:
    """'23:04' / '23.04' -> minutes after midnight."""
    text = str(value or "").strip().replace(".", ":")
    if ":" not in text:
        return None
    try:
        hours, minutes = text.split(":", 1)
        h, m = int(hours), int(minutes)
    except ValueError:
        return None
    if not (0 <= h <= 47 and 0 <= m < 60):
        return None
    return h * 60 + m


def _plan_leave(
    adapters: dict[str, SourceAdapter], opts: dict[str, Any], now: datetime | None
) -> dict[str, Any]:
    """The "when must I walk out of the door" card.

    Config: `stop_id`, `source`, `walk_min` (door → platform), `ride_min` (that
    station → where you actually have to be), `need_by` ("HH:MM" — the thing you
    cannot miss, e.g. the last train out of Hbf), optional `towards` filter.

    It answers the question the board exists for: *which departure is the last one
    that still gets me there in time,* and then subtracts the walk. No journey
    planner needed for that — the deadline is the only external fact, and the user
    is the one who knows it.
    """
    source_id = str(opts.get("source") or "wl")
    adapter = adapters.get(source_id)
    empty = {"plan": {}, "phase": "idle"}
    if adapter is None:
        return empty
    deadline_minutes = _hhmm(str(opts.get("need_by") or ""))
    if deadline_minutes is None:
        return {"plan": {"title": ""}, "phase": "idle", "needs_setup": "need_by"}

    stop = watch_stop(opts, source_id)
    walk = max(0, int(opts.get("walk_min") or 0))
    ride = max(0, int(opts.get("ride_min") or 0))
    reference = now or datetime.now().astimezone()
    midnight = reference.replace(hour=0, minute=0, second=0, microsecond=0)

    # "be there by 00:12" means the *next* 00:12, not today's — the last train
    # leaves after midnight. Comparing clock-as-minutes-since-midnight against a
    # departure later today is how this first came out as a permanent "missed".
    deadline = midnight + timedelta(minutes=deadline_minutes)
    while deadline <= reference:
        deadline += timedelta(days=1)

    result = adapter.departures([stop], horizon_min=240, max_rows=40, now=reference)
    direction = str(opts.get("towards") or "").strip().casefold()
    departures = list(result.departures)
    if direction:
        departures = [d for d in departures if direction in d.towards.casefold()]

    feasible = []
    for dep in departures:
        arrive = dep.when + timedelta(minutes=ride)
        if arrive <= deadline and dep.when >= reference - timedelta(minutes=1):
            feasible.append(dep)
    if not feasible:
        return {"plan": {"title": "", "target": str(opts.get("label") or "")},
                "phase": "missed", "stale": not result.ok}

    chosen = max(feasible, key=lambda d: d.when)
    leave_at = chosen.when - timedelta(minutes=walk)
    minutes_to_leave = (leave_at - reference).total_seconds() / 60
    plan = {
        "title": f"{chosen.line} {chosen.towards}".strip(),
        "target": str(opts.get("label") or ""),
        "go_minutes": max(0, round(minutes_to_leave)),
        "line": chosen.line,
        "direction": chosen.towards,
        "leave_at": leave_at.strftime("%H:%M"),
        "departs_at": chosen.when.strftime("%H:%M"),
    }
    phase = "action" if minutes_to_leave <= 0 else "approach"
    return {"plan": plan, "phase": phase, "stale": not result.ok}


def _transit(
    adapters: dict[str, SourceAdapter], opts: dict[str, Any], now: datetime | None
) -> dict[str, Any]:
    watch = list(opts.get("watch") or [])
    default_rows = int(opts.get("rows", 4))
    horizon = int(opts.get("horizon_min", 120))
    collected: list = []
    label = ""
    stale = False
    rows = default_rows

    for entry in watch:
        source_id = str(entry.get("source") or "wl")
        adapter = adapters.get(source_id)
        if adapter is None:
            log.warning("page references unknown source %r", source_id)
            continue
        stop = watch_stop(entry, source_id)
        rows = max(rows, int(entry.get("rows") or 0))
        result = adapter.departures([stop], horizon_min=horizon, max_rows=rows * 3, now=now)
        departures = list(result.departures)
        # a per-station direction filter: "Oberlaa" keeps only trains towards Oberlaa
        direction = str(entry.get("direction") or "").strip().casefold()
        if direction:
            departures = [d for d in departures if direction in d.towards.casefold()]
        stale = stale or not result.ok
        collected.extend(departures)
        label = label or stop.name

    data = transit_data(collected, max_rows=rows, label=label, now=now)
    data["stale"] = stale
    return data
