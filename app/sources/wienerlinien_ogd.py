"""Wiener Linien OGD realtime adapter — Wien U-Bahn, tram, bus, nightline.

Verified live on 2026-11-20 (see docs/stops.md):

    GET https://www.wienerlinien.at/ogd_realtime/monitor?stopId=<RBL>[&stopId=…]

`stopId` is the **RBL platform number**, not the DIVA station number. DIVA
returns an empty monitor list. A station = N platforms = N RBLs, which is why
this adapter keys its public `stop_id` on the **station (DIVA)** and expands to
platforms internally — the web UI and the device config then only deal with
stations.

Fair use: one call per station group per 30 s (`ttl_s`), hard floor 15 s.
"""

from __future__ import annotations

import csv
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from app.sources.base import (
    CircuitBreaker,
    Departure,
    Result,
    Source,
    SourceError,
    StopRef,
)
from app.sources.cache import TTLCache

log = logging.getLogger(__name__)

MONITOR_URL = "https://www.wienerlinien.at/ogd_realtime/monitor"
USER_AGENT = "perron/0.1 (+https://board.example.org)"

# OGD "type" -> our canonical mode. Night lines are buses with extra.night.
_TYPE_TO_MODE = {
    "ptMetro": "metro",
    "ptTram": "tram",
    "ptTramWLB": "tram",       # Wiener Lokalbahnen
    "ptBusCity": "bus",
    "ptBusNight": "bus",
    "ptTrainS": "train",       # S-Bahn
    "ptTrain": "train",
}

_TS_RE = re.compile(r"([+-]\d{2})(\d{2})$")


def parse_timestamp(value: str) -> datetime:
    """'2026-11-20T02:14:00.000+0100' -> aware datetime (Python <3.11 style offset)."""
    return datetime.fromisoformat(_TS_RE.sub(r"\1:\2", value))


def mode_for(type_name: str | None) -> str:
    return _TYPE_TO_MODE.get(type_name or "", "other")


def parse_monitor(payload: dict[str, Any], *, source_id: str = "wl") -> list[Departure]:
    """Turn an OGD monitor payload into Departures. Pure: safe to unit-test.

    Empty `monitors` is a valid answer (the line is not running right now), so
    this returns [] and never raises for that case.
    """
    out: list[Departure] = []
    data = payload.get("data") or {}
    for monitor in data.get("monitors") or []:
        for line in monitor.get("lines") or []:
            name = (line.get("name") or "").strip()
            towards = (line.get("towards") or "").strip()
            if not name:
                continue
            type_name = line.get("type")
            for dep in (line.get("departures") or {}).get("departure") or []:
                times = dep.get("departureTime") or {}
                planned_raw = times.get("timePlanned")
                real_raw = times.get("timeReal")
                if not planned_raw and not real_raw:
                    continue
                out.append(
                    Departure(
                        source_id=source_id,
                        line=name,
                        mode=mode_for(type_name),
                        towards=towards,
                        planned=parse_timestamp(planned_raw or real_raw),
                        real=parse_timestamp(real_raw) if real_raw else None,
                        countdown_min=times.get("countdown"),
                        platform=(line.get("platform") or None),
                        cancelled=False,  # this endpoint does not report cancellations
                        extra={
                            "type": type_name,
                            "night": type_name == "ptBusNight",
                            "direction": line.get("direction"),
                            "barrier_free": line.get("barrierFree"),
                            "realtime": bool(line.get("realtimeSupported")),
                        },
                    )
                )
    out.sort(key=lambda d: d.when)
    return out


class StopIndex:
    """DIVA -> platforms(RBL) index built from the OGD haltestellen CSV.

    Cached in memory; `app.tools.sync_stops` (or the API's sync job) writes the
    CSV to `data/cache/`.
    """

    def __init__(self, csv_path: Path) -> None:
        self.csv_path = csv_path
        self._stations: dict[str, dict[str, Any]] | None = None

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._stations is not None:
            return self._stations
        stations: dict[str, dict[str, Any]] = {}
        if not self.csv_path.exists():
            # Do NOT cache this: the file may appear a second later (the app
            # downloads it in the background on first boot), and a cached empty
            # index would break station search until the next restart.
            log.warning("stop index missing: %s (run app.tools.sync_stops)", self.csv_path)
            return stations
        with self.csv_path.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh, delimiter=";"):
                diva = (row.get("DIVA") or "").strip()
                rbl = (row.get("StopID") or "").strip()   # <- RBL, despite the name
                name = (row.get("StopText") or "").strip()
                if not diva or not rbl:
                    continue
                st = stations.setdefault(diva, {"diva": diva, "names": [], "rbls": [],
                                                "lat": None, "lon": None})
                st["rbls"].append(rbl)
                if name and name not in st["names"]:
                    st["names"].append(name)
                if st["lat"] is None and row.get("Latitude"):
                    try:
                        st["lat"] = float(row["Latitude"])
                        st["lon"] = float(row["Longitude"])
                    except (TypeError, ValueError):
                        pass
        for st in stations.values():
            # prefer the short "… U" style name
            st["name"] = min(st["names"], key=lambda n: (len(n), n)) if st["names"] else st["diva"]
            # biggest dropdown-safe form for display
            st["display"] = max(st["names"], key=len) if st["names"] else st["diva"]
        self._stations = stations
        return stations

    def platforms(self, diva: str) -> list[str]:
        st = self._load().get(diva)
        return list(st["rbls"]) if st else ([diva] if diva.isdigit() else [])

    def search(self, query: str, limit: int = 12, *, source_id: str = "wl") -> list[StopRef]:
        q = query.strip().casefold()
        if len(q) < 2:
            return []
        scored: list[tuple[int, dict[str, Any]]] = []
        for st in self._load().values():
            hay = " ".join(st["names"]).casefold()
            if q not in hay:
                continue
            score = 0 if hay.startswith(q) else 1
            if hay == q:
                score = -1
            scored.append((score, st))
        scored.sort(key=lambda t: (t[0], len(t[1]["display"])))
        return [
            StopRef(
                source_id=source_id,
                stop_id=st["diva"],
                name=st["display"],
                station_group=st["diva"],
                detail=f"DIVA {st['diva']} · {len(st['rbls'])} platform(s)",
            )
            for _, st in scored[:limit]
        ]


class WienerLinienOgd:
    """SourceAdapter for kind="wienerlinien_ogd"."""

    kind = "wienerlinien_ogd"

    def __init__(self, source: Source, *, client: httpx.Client | None = None,
                 csv_path: Path | None = None) -> None:
        self.source = source
        self.ttl_s = int(source.options.get("ttl_s", 30))
        self.min_interval_s = int(source.options.get("min_interval_s", 15))
        self.timeout_s = float(source.options.get("timeout_s", 10))
        self._client = client
        self._owns_client = client is None
        self._breaker = CircuitBreaker()
        self._cache: TTLCache[list[Departure]] = TTLCache(
            self.ttl_s, min_interval_s=self.min_interval_s, max_stale_s=3600
        )
        self._index = StopIndex(
            csv_path or Path(source.options.get("stop_csv", "data/cache/haltepunkte.csv"))
        )
        self._last_error: str | None = None
        self._last_ok_at: datetime | None = None

    # ------------------------------------------------------------------ plumbing
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout_s,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                follow_redirects=True,
            )
        return self._client

    def close(self) -> None:
        if self._client is not None and self._owns_client:
            self._client.close()
            self._client = None

    def _fetch(self, rbls: list[str]) -> list[Departure]:
        if self._breaker.is_open:
            raise SourceError(self.source.id, "circuit breaker open")
        params: list[tuple[str, str]] = [("stopId", r) for r in rbls]
        params.append(("activateTrafficInfo", "stoerungshort"))
        try:
            resp = self.client.get(MONITOR_URL, params=params)
            if resp.status_code == 429:
                raise SourceError(self.source.id, "rate limited (429)")
            resp.raise_for_status()
            payload = resp.json()
        except SourceError:
            self._breaker.record_failure()
            self._last_error = "rate limited"
            raise
        except Exception as exc:
            self._breaker.record_failure()
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise SourceError(self.source.id, str(exc)) from exc
        self._breaker.record_success()
        self._last_error = None
        self._last_ok_at = datetime.now().astimezone()
        return parse_monitor(payload, source_id=self.source.id)

    # ------------------------------------------------------------------ protocol
    def departures(self, stops: list[StopRef], *, horizon_min: int = 60,
                   max_rows: int = 20, now: datetime | None = None) -> Result:
        now = now or datetime.now().astimezone()
        rbls: list[str] = []
        for stop in stops:
            for rbl in self._index.platforms(stop.station_group or stop.stop_id):
                if rbl not in rbls:
                    rbls.append(rbl)
        if not rbls:
            return Result(departures=[], ok=False, error="no platforms resolved")

        wanted = {line for stop in stops for line in stop.lines}
        key = ",".join(sorted(rbls)) + "|" + ",".join(sorted(wanted))
        cached = self._cache.get_or_fetch(key, lambda: self._fetch(rbls))

        if cached.value is None:
            return Result(departures=[], ok=False, age_s=cached.age_s(), error=cached.error)

        horizon = now + timedelta(minutes=horizon_min)
        rows = [
            d for d in cached.value
            if d.when <= horizon and (not wanted or d.line in wanted)
        ]
        rows.sort(key=lambda d: d.when)
        return Result(
            departures=rows[:max_rows],
            ok=cached.ok,
            age_s=round(cached.age_s(), 1),
            error=cached.error,
        )

    def search_stops(self, query: str, limit: int = 12) -> list[StopRef]:
        return self._index.search(query, limit, source_id=self.source.id)

    def health(self) -> dict[str, Any]:
        return {
            "ok": self._last_error is None,
            "last_ok_at": self._last_ok_at.isoformat() if self._last_ok_at else None,
            "last_error": self._last_error,
            "breaker_open": self._breaker.is_open,
            "ttl_s": self.ttl_s,
        }
