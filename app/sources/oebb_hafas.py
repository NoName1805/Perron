"""ÖBB / Scotty — HAFAS `mgate` station board, all of Austria.

Reverse engineered 2026-11-25 from `fahrplan.oebb.at`. The public planner posts to

    POST https://fahrplan.oebb.at/bin/mgate.exe

with the same HCI envelope Salzburg uses, but this gate rejects the schema that
Salzburg accepts, and the findings cost most of the session — record them:

* `ver` must be **1.80** and `ext` must be an OEBB schema (`OEBB.1`, `OEBB.2`).
  `vs_webapp` is rejected with `VERSION`, and `ver 2.30` with the same error.
* **`TripSearch` is not usable**: an empty `req` answers `OK`, but every location
  field name I could think of (`dep`, `arr`, `depLoc`, `arrLoc`, `depLocL`,
  `from`, `to`, `orig`, `dest`, `via`, …) fails with
  `Parser error: root.svcReqL.svcReqL.req(dep)`, i.e. unknown field. Only `numF`
  was accepted. A journey planner for this gate needs its real schema, which means
  reading Scotty's JS bundle — do that before trying `TripSearch` again.
* **`StationBoard` works** and that is what this adapter uses. Its response is
  index-based: journeys reference `common.prodL[prodX]` and `common.locL[locX]`,
  and the board stop carries the timing:

      jnyL[i].prodX            -> common.prodL[prodX].prodCtx.catOut ("RJX"), .number
      jnyL[i].dirTxt           -> "Wien Hbf" (the destination, in words)
      jnyL[i].stbStop.dTimeS/R -> "HHMMSS" plus jnyL[i].date
      jnyL[i].stbStop.dPltfS/R.txt
      jnyL[i].stbStop.dProgType == "PROGNOSED" -> the time is predicted, not planned

Nothing here is affiliated with ÖBB. Fair use: one request per stop per minute,
TTL 60 s, attribution stays on. This is somebody else's production gate.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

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

MGATE_URL = "https://fahrplan.oebb.at/bin/mgate.exe"
AID = "OWDL4fE4ixNiPBBm"
HCI_VER = "1.80"
HCI_EXT = "OEBB.1"
USER_AGENT = "perron/0.11 (+self-hosted departure board; one board request per minute)"
TZ = ZoneInfo("Europe/Vienna")

#: `catOut` arrives padded ("RJX     ") and `name` is the cramped form ("RJX13483")
_CAT_MODES = {
    "RJX": "train", "RJ": "train", "IC": "train", "EC": "train", "ICE": "train",
    "REX": "train", "R": "train", "S": "train", "RE": "train", "WB": "train",
    "NJ": "train", "D": "train", "BUS": "bus", "T": "tram", "U": "metro",
}


class OebbHafas:
    """SourceAdapter for kind="oebb_hafas" (HAFAS mgate, OEBB.1)."""

    kind = "oebb_hafas"

    source: Source
    ttl_s: int

    def __init__(self, source: Source) -> None:
        self.source = source
        self.ttl_s = int(source.options.get("ttl_s") or 60)
        self._min_interval = float(source.options.get("min_interval_s") or 45)
        self._client: httpx.Client | None = None
        self._breaker = CircuitBreaker(threshold=3, cooldown_s=180)
        self._cache: TTLCache[list[Departure]] = TTLCache(
            self.ttl_s, min_interval_s=self._min_interval, max_stale_s=900
        )
        # LocMatch is typed one keystroke at a time (350 ms debounce), so the
        # same prefix is asked again and again; a ten-minute cache keeps the
        # gate out of the loop without hiding a genuinely new search.
        self._loc_cache: TTLCache[list[StopRef]] = TTLCache(
            600, min_interval_s=5, max_stale_s=1800
        )
        self._last_error: str | None = None
        self._last_ok: datetime | None = None

    # ------------------------------------------------------------------ plumbing
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=httpx.Timeout(12.0, connect=6.0),
                headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def _call(self, services: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self._breaker.is_open:
            raise SourceError("oebb: circuit open")
        body = {
            "auth": {"type": "AID", "aid": AID},
            "client": {"id": "OEBB", "type": "WEB", "name": "oebb", "l": "vs_webapp"},
            "ext": HCI_EXT,
            "ver": HCI_VER,
            "lang": "deu",
            "formatted": False,
            "svcReqL": services,
        }
        try:
            resp = self.client.post(MGATE_URL, json=body)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            self._breaker.record_failure()
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise SourceError(self._last_error) from exc

        if payload.get("err") != "OK":
            self._breaker.record_failure()
            self._last_error = f"hafas {payload.get('err')}: {payload.get('errTxt') or ''}".strip()
            raise SourceError(self._last_error)

        results = payload.get("svcResL") or []
        for service in results:
            if service.get("err") not in (None, "OK"):
                self._breaker.record_failure()
                self._last_error = f"hafas service: {service.get('err')}"
                raise SourceError(self._last_error)
        self._breaker.record_success()
        self._last_ok = datetime.now(TZ)
        self._last_error = None
        return results

    # ------------------------------------------------------------------- parse
    @staticmethod
    def _parse(res: dict[str, Any], source_id: str, now: datetime,
               horizon_min: int) -> list[Departure]:
        common = res.get("common") or {}
        products = common.get("prodL") or []

        out: list[Departure] = []
        for journey in res.get("jnyL") or []:
            stop = journey.get("stbStop") or {}
            date = str(journey.get("date") or f"{now:%Y%m%d}")
            try:
                day = datetime.strptime(date, "%Y%m%d").replace(tzinfo=TZ)
            except ValueError:
                continue

            def at(field: str, stop: dict = stop, day: datetime = day) -> datetime | None:
                raw = str(stop.get(field) or "")
                if len(raw) < 4:
                    return None
                try:
                    return day.replace(hour=int(raw[0:2]), minute=int(raw[2:4]),
                                       second=int(raw[4:6] or 0))
                except ValueError:
                    return None

            planned = at("dTimeS")
            real = at("dTimeR")
            if planned is None and real is None:
                continue
            when = real or planned
            if when < now or when > now + timedelta(minutes=horizon_min):
                continue

            index = int(journey.get("prodX") or 0)
            product = products[index] if 0 <= index < len(products) else {}
            context = product.get("prodCtx") or {}
            cat = str(context.get("catOut") or context.get("catOutS") or "").strip()
            # `name` is "REX 7 (Zug-Nr. 22751)"; `nameS` is the short form a board
            # prints ("REX 7"), and `line` is just "7". Prefer nameS, then the part
            # of name before the parenthesis, then category + line.
            short = str(product.get("nameS") or "").strip()
            long_name = str(product.get("name") or "").split(" (")[0].strip()
            fallback = f"{cat} {str(context.get('line') or '').strip()}".strip()
            line = short or long_name or fallback or "?"

            platform = (stop.get("dPltfR") or {}).get("txt") or (
                stop.get("dPltfS") or {}
            ).get("txt")
            out.append(
                Departure(
                    source_id=source_id,
                    line=line,
                    mode=_CAT_MODES.get(cat.upper(), "train"),
                    towards=str(journey.get("dirTxt") or (stop.get("name") or "")).strip(),
                    planned=planned or when,
                    real=real if stop.get("dProgType") == "PROGNOSED" else None,
                    platform=str(platform) if platform else None,
                )
            )
        out.sort(key=lambda d: d.when)
        return out

    # --------------------------------------------------------------------- api
    def departures(self, stops: list[StopRef], *, horizon_min: int = 60,
                   max_rows: int = 20, now: datetime | None = None) -> Result:
        now = (now or datetime.now(TZ)).astimezone(TZ)
        if not stops:
            return Result(departures=[], ok=False, error="no stops")

        collected: list[Departure] = []
        stale = False
        for stop in stops[:4]:
            ext_id = (stop.stop_id or "").strip()
            if not ext_id:
                continue

            def fetch(ext_id: str = ext_id) -> list[Departure]:
                results = self._call([{
                    "id": "1|1|",
                    "meth": "StationBoard",
                    "req": {
                        "type": "DEP",
                        "stbLoc": {"extId": ext_id},
                        "date": f"{now:%Y%m%d}",
                        "time": f"{now:%H%M%S}",
                        "dur": max(30, min(240, horizon_min)),
                        "maxJny": max(10, min(80, max_rows * 4)),
                    },
                }])
                return self._parse(results[0].get("res") or {}, self.source.id, now, horizon_min)

            cached = self._cache.get_or_fetch(ext_id, fetch)
            if cached.value:
                collected.extend(cached.value)
            stale = stale or not cached.ok

        collected.sort(key=lambda d: d.when)
        return Result(departures=collected[:max_rows], ok=not stale,
                      error=None if not stale else (self._last_error or "stale"))

    def search_stops(self, query: str, limit: int = 12) -> list[StopRef]:
        text = (query or "").strip()
        if len(text) < 2:
            return []
        key = f"{text.casefold()}|{limit}"

        def fetch() -> list[StopRef]:
            results = self._call([{
                "id": "1|1|",
                "meth": "LocMatch",
                "req": {"input": {"field": "S", "loc": {"name": text, "type": "S"},
                                  "maxLoc": max(1, min(20, limit))}},
            }])
            refs: list[StopRef] = []
            for loc in ((results[0].get("res") or {}).get("match") or {}).get("locL") or []:
                ext_id = str(loc.get("extId") or "").strip()
                if not ext_id:
                    continue
                refs.append(StopRef(source_id=self.source.id, stop_id=ext_id,
                                    name=str(loc.get("name") or "").strip()))
            return refs

        cached = self._loc_cache.get_or_fetch(key, fetch)
        if cached.value is None:
            log.warning("OEBB stop search failed: %s", cached.error)
            return []
        return list(cached.value)[:limit]

    def health(self) -> dict[str, Any]:
        return {
            "ok": self._last_error is None,
            "last_ok_at": self._last_ok.isoformat() if self._last_ok else None,
            "last_error": self._last_error,
            "breaker_open": self._breaker.is_open,
            "ttl_s": self.ttl_s,
            "endpoint": MGATE_URL,
        }


__all__ = ["OebbHafas"]
