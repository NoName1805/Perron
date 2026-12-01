"""Addresses → coordinates → the stop you actually walk to.

Three small jobs, all offline except the first:

* **address lookup** — ÖBB's HAFAS `LocMatch`, which is the only keyless service
  I found that resolves a *house number* in Austria ("Afrikanergasse 7, Wien" →
  `1020 Wien, Afrikanergasse 7/1`). Open-Meteo's geocoder only knows city names,
  and Nominatim's usage policy makes it a poor fit for a box that polls.
* **nearest stop** — the OGD stop list (`data/cache/haltepunkte.csv`, which already
  carries longitude/latitude) via haversine. No network.
* **walking time** — distance × 1.25 detour, at 4.8 km/h, rounded up to a minute.

Nothing here is affiliated with ÖBB; the endpoint is the public one the Scotty
web app uses, called once when the user saves an address, never per frame.
"""

from __future__ import annotations

import csv
import logging
import math
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

MGATE_URL = "https://fahrplan.oebb.at/bin/mgate.exe"
AID = "OWDL4fE4ixNiPBBm"          # Scotty's public app id, as used by the web app
HCI_VER = "1.80"
HCI_EXT = "OEBB.1"
USER_AGENT = "perron/0.11 (+self-hosted departure board; one lookup per save)"
LIVE_MONITOR_URL = "https://www.wienerlinien.at/ogd_realtime/monitor"
WALK_M_PER_MIN = 80.0              # 4.8 km/h
DETOUR = 1.25                      # streets are not straight lines


@dataclass(frozen=True)
class Place:
    name: str
    detail: str
    lat: float
    lon: float
    kind: str = "address"          # address | stop | place

    @property
    def label(self) -> str:
        return f"{self.name} ({self.detail})" if self.detail else self.name


# ------------------------------------------------------------------ haversine
def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def walk_minutes(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    metres = distance_m(lat1, lon1, lat2, lon2) * DETOUR
    return max(1, math.ceil(metres / WALK_M_PER_MIN))


# ------------------------------------------------------------------- geocoding
def _mgate(req: dict[str, Any]) -> dict[str, Any]:
    body = {
        "auth": {"type": "AID", "aid": AID},
        "client": {"id": "OEBB", "type": "WEB", "name": "oebb", "l": "vs_webapp"},
        "ext": HCI_EXT,
        "ver": HCI_VER,
        "lang": "deu",
        "formatted": False,
        "svcReqL": [req],
    }
    with httpx.Client(timeout=httpx.Timeout(10.0, connect=5.0),
                      headers={"User-Agent": USER_AGENT}) as client:
        resp = client.post(MGATE_URL, json=body)
        resp.raise_for_status()
        payload = resp.json()
    if payload.get("err") != "OK":
        raise RuntimeError(f"hafas: {payload.get('err')} {payload.get('errTxt') or ''}".strip())
    services = payload.get("svcResL") or [{}]
    service = services[0]
    if service.get("err") not in (None, "OK"):
        raise RuntimeError(f"hafas service: {service.get('err')}")
    return service.get("res") or {}


def addresses(query: str, *, limit: int = 6) -> list[Place]:
    """Address/stop suggestions for what the user typed. Empty list on failure."""
    text = (query or "").strip()
    if len(text) < 3:
        return []
    try:
        result = _mgate({
            "id": "1|1|",
            "meth": "LocMatch",
            "req": {"input": {"field": "S", "loc": {"name": text, "type": "ALL"},
                              "maxLoc": max(1, min(10, limit))}},
        })
    except Exception as exc:
        log.info("address lookup %r failed: %s", text, exc)
        return []

    out: list[Place] = []
    for loc in ((result.get("match") or {}).get("locL") or []):
        try:
            lat = int(loc.get("crd", {}).get("y", 0)) / 1_000_000.0
            lon = int(loc.get("crd", {}).get("x", 0)) / 1_000_000.0
        except (TypeError, ValueError):
            continue
        if not (lat and lon):
            continue
        name = str(loc.get("name") or "").strip()
        if not name:
            continue
        kind = {"A": "address", "S": "stop", "P": "place"}.get(str(loc.get("type")), "place")
        out.append(Place(name=name, detail=tidy_detail(name), lat=lat, lon=lon, kind=kind))
    return out[:limit]


def tidy_detail(name: str) -> str:
    """HAFAS names embed the address twice: '1020 Wien, Afrikanergasse 7/1'."""
    if "," in name:
        district, _, street = name.partition(",")
        return f"{district.strip()} · {street.strip()}"
    return ""


# ----------------------------------------------------------------- stop lookup
@lru_cache(maxsize=1)
def _stops() -> tuple[tuple[str, str, float, float], ...]:
    """(rbl, name, lat, lon) from the OGD list. Cached for the process."""
    path = Path("data/cache/haltepunkte.csv")
    if not path.exists():
        return ()
    rows: list[tuple[str, str, float, float]] = []
    seen: set[str] = set()
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh, delimiter=";"):
            rbl = (row.get("StopID") or "").strip()
            if not rbl or rbl in seen:
                continue
            try:
                lat = float(row.get("Latitude") or 0)
                lon = float(row.get("Longitude") or 0)
            except ValueError:
                continue
            if not (lat and lon):
                continue
            seen.add(rbl)
            rows.append((rbl, (row.get("StopText") or "").strip(), lat, lon))
    return tuple(rows)


def _fold(text: str) -> str:
    """Lowercase, strip accents and punctuation — "Schönbrunn" == "schoenbrunn"."""
    folded = unicodedata.normalize("NFKD", str(text).casefold())
    plain = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return " ".join("".join(ch if ch.isalnum() else " " for ch in plain).split())


def stops() -> tuple[tuple[str, str, float, float], ...]:
    """The stop list the other lookups use (RBL, name, lat, lon)."""
    return _stops()


def stop_by_id(stop_id: str) -> dict[str, Any] | None:
    """A platform by its RBL/DIVA id, or None."""
    wanted = str(stop_id or "").strip()
    if not wanted:
        return None
    for rbl, name, lat, lon in _stops():
        if rbl == wanted:
            return {"stop_id": rbl, "name": name, "lat": lat, "lon": lon}
    return None


def suggest_stops(text: str, *, limit: int = 3) -> list[dict[str, Any]]:
    """Close matches for an error message ("meintest du …?")."""
    needle = _fold(text)
    if not needle:
        return []
    hits = [(rbl, name, lat, lon) for rbl, name, lat, lon in _stops()
            if needle in _fold(name)]
    hits.sort(key=lambda row: (not _fold(row[1]).startswith(needle), len(row[1])))
    return [{"stop_id": rbl, "name": name, "lat": lat, "lon": lon}
            for rbl, name, lat, lon in hits[:limit]]


def find_stop(text: str) -> dict[str, Any] | None:
    """A stop by name, if the name is unambiguous.

    Exact folded name wins; a single substring match is accepted; two or more
    candidates return None so the caller can ask instead of guessing.
    """
    needle = _fold(text)
    if not needle:
        return None
    rows = _stops()
    for rbl, name, lat, lon in rows:
        if _fold(name) == needle:
            return {"stop_id": rbl, "name": name, "lat": lat, "lon": lon}
    hits = [(rbl, name, lat, lon) for rbl, name, lat, lon in rows
            if needle in _fold(name)]
    if len(hits) == 1:
        rbl, name, lat, lon = hits[0]
        return {"stop_id": rbl, "name": name, "lat": lat, "lon": lon}
    return None


def nearest_stops(lat: float, lon: float, *, limit: int = 3) -> list[dict[str, Any]]:
    """The closest Wiener Linien platforms, nearest first."""
    rows = _stops()
    if not rows:
        return []
    scored = sorted(rows, key=lambda row: distance_m(lat, lon, row[2], row[3]))[:limit]
    return [
        {
            "stop_id": rbl,
            "name": name,
            "lat": rlat,
            "lon": rlon,
            "distance_m": round(distance_m(lat, lon, rlat, rlon)),
            "walk_min": walk_minutes(lat, lon, rlat, rlon),
        }
        for rbl, name, rlat, rlon in scored
    ]


def nearest_live_stop(
    lat: float, lon: float, *, candidates: int = 5
) -> dict[str, Any] | None:
    """The nearest platform that the realtime API actually answers for.

    The OGD list mixes real platform RBLs with one station-level pseudo-RBL per
    DIVA (Praterstern is listed as 3450/4112/4117/4260/4263 **and** 5707 — and
    5707 returns an empty monitor). Picking by geometry alone therefore hands the
    board a stop that never has departures. One request with several ids settles
    it; if the probe fails we fall back to the geometric answer.
    """
    near = nearest_stops(lat, lon, limit=max(1, min(8, candidates)))
    if not near:
        return None
    ids = [row["stop_id"] for row in near]
    params = [("stopId", stop) for stop in ids]
    alive: set[str] = set()
    try:
        with httpx.Client(timeout=httpx.Timeout(8.0, connect=4.0),
                          headers={"User-Agent": USER_AGENT}) as client:
            resp = client.get(LIVE_MONITOR_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
        for monitor in (payload.get("data") or {}).get("monitors") or []:
            attributes = (((monitor.get("locationStop") or {}).get("properties") or {})
                          .get("attributes") or {})
            try:
                alive.add(str(int(attributes.get("rbl"))))
            except (TypeError, ValueError):
                continue
    except Exception as exc:
        log.info("stop probe failed (%s) — using geometry", exc)
        return near[0]

    for row in near:  # nearest first
        if row["stop_id"] in alive:
            return {**row, "probed": True}
    log.info("no live platform among %s — using geometry", ids)
    return near[0]


__all__ = [
    "Place",
    "addresses",
    "distance_m",
    "nearest_live_stop",
    "nearest_stops",
    "walk_minutes",
]
