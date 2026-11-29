"""Salzburg Verkehr — HAFAS "HAMM" gate (reverse engineered 2026-11-23).

The public planner at <https://fahrplan.salzburg-verkehr.at> is an Angular app
that talks to a single JSON endpoint:

    POST https://fahrplan.salzburg-verkehr.at/hamm/gate/

with a HAMM envelope (found in `webcomponent/config/webapp.config.json` and the
request builder in the bundle):

    {
      "id": "<random>", "ext": "WEBAPP.1", "ver": "1.98", "lang": "deu",
      "auth": {"type": "AID", "aid": "nextgen"},
      "client": {"id": "HAFAS", "type": "WEB", "name": "vs_svv", "l": "vs_svv"},
      "formatted": false,
      "svcReqL": [{"meth": "StationBoard", "id": "1|1|", "req": {...}}]
    }

Notes that cost time to find:

* `ext` is an **enum**: the site's own `vs_svv` is rejected, `WEBAPP.1` is
  accepted. `pt` is an enum too: `STD | FRST | LAST | OFF`, not `DEP`.
* `err` is `"OK"` on success — only a different value (or `hammError`) is an
  error.
* A station is identified by `extId` (the HAFAS/IBNR-like number) or by the
  opaque `lid` string `A=1@O=…@X=…@Y=…@L=…@`. LocMatch gives you both; never
  build a `lid` by hand.
* Times come back as `HHMMSS` plus the journey's `YYYYMMDD`; `dTimeS` is the
  planned time, `dTimeR` the realtime one, `dProgType="PROGNOSED"` says the
  prediction is live.

Fair use: this is somebody else's production gate. TTL 60 s, upstream floor
30 s, one request per stop per minute, and the attribution line stays on.

Nothing here is affiliated with Salzburg Verkehr / VAO.
"""

from __future__ import annotations

import logging
import random
import string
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

HAMM_URL = "https://fahrplan.salzburg-verkehr.at/hamm/gate/"
HCI_EXT = "WEBAPP.1"
HCI_VER = "1.98"
HCI_AID = "nextgen"
HCI_CLIENT = {"id": "HAFAS", "type": "WEB", "name": "vs_svv", "l": "vs_svv"}
USER_AGENT = "perron/0.9 (+self-hosted departure board; low rate)"
TZ = ZoneInfo("Europe/Vienna")

_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"})


def fold(text: str) -> str:
    return (text or "").casefold().translate(_UMLAUTS)


#: The authoritative category lives in `prodCtx.catOutL` ("Zug", "S-Bahn",
#: "U-Bahn", "Obus", "Stadtbus", "Regionalbus", "Straßenbahn", "WESTbahn", …).
#: The top-level `catOut` is often absent in a StationBoard response — looking
#: only there is why S-Bahn and U-Bahn used to fall through to "other".
_CAT_MODES: dict[str, str] = {
    "u-bahn": "metro",
    "ubahn": "metro",
    "metro": "metro",
    "s-bahn": "train",
    "sbahn": "train",
    "zug": "train",
    "ice": "train",
    "ec": "train",
    "ic": "train",
    "railjet": "train",
    "rj": "train",
    "rex": "train",
    "westbahn": "train",
    "nightjet": "train",
    "d-zug": "train",
    "straßenbahn": "tram",
    "strassenbahn": "tram",
    "tram": "tram",
    "obus": "bus",            # trolleybus, shown as a bus on our board
    "stadtbus": "bus",
    "regionalbus": "bus",
    "bus": "bus",
    "schiff": "other",
    "ast": "other",
}

#: Fallback when the category is missing: hints in the product name.
_MODE_HINTS: tuple[tuple[str, str], ...] = (
    ("railjet", "train"),
    ("nightjet", "train"),
    ("westbahn", "train"),
    ("s-bahn", "train"),
    ("u-bahn", "metro"),
    ("rex", "train"),
    ("ice", "train"),
    ("eurocity", "train"),
    ("intercity", "train"),
    ("zug", "train"),
    ("straßenbahn", "tram"),
    ("strassenbahn", "tram"),
    ("tram", "tram"),
    ("obus", "bus"),
    ("stadtbus", "bus"),
    ("regionalbus", "bus"),
    ("bus", "bus"),
)


def _category(product: dict[str, Any]) -> str:
    ctx = product.get("prodCtx") or {}
    for value in (ctx.get("catOutL"), ctx.get("catOut"),
                  product.get("catOutL"), product.get("catOut")):
        if value:
            return fold(str(value))
    return ""


def mode_for(product: dict[str, Any]) -> str:
    """Map a HAFAS product to one of `MODES` (metro/tram/bus/train/other)."""
    category = _category(product)
    if category in _CAT_MODES:
        return _CAT_MODES[category]
    haystack = category or fold(str(product.get("name") or ""))
    for hint, mode in _MODE_HINTS:
        if hint in haystack:
            return mode
    return "other"


def line_for(product: dict[str, Any]) -> str:
    """The badge text: "S3", "REX21", "4", "WB 963".

    `prodCtx.line` is the operator's line name; WESTbahn hides it
    (`line: "xxx"`, `lineHidden: true`) and the printed name is the only usable
    value, so fall back to `name` and then `number`.
    """
    ctx = product.get("prodCtx") or {}
    line = str(ctx.get("line") or "").strip()
    if line and line.casefold() not in ("xxx", "x") and not ctx.get("lineHidden"):
        return line
    return str(product.get("name") or product.get("number") or "?").strip()


def _dt(day: str | None, hhmmss: str | None, tz: ZoneInfo = TZ) -> datetime | None:
    """`20261123` + `103100` → aware datetime."""
    if not day or not hhmmss or len(day) != 8 or len(hhmmss) not in (4, 6):
        return None
    try:
        return datetime(
            int(day[0:4]), int(day[4:6]), int(day[6:8]),
            int(hhmmss[0:2]), int(hhmmss[2:4]),
            int(hhmmss[4:6]) if len(hhmmss) == 6 else 0, tzinfo=tz,
        )
    except ValueError:
        return None


def _is_live(stop: dict[str, Any]) -> bool:
    return str(stop.get("dProgType") or "") in {"PROGNOSED", "CALCULATED", "REPORTED"}


def _is_cancelled(stop: dict[str, Any], journey: dict[str, Any]) -> bool:
    return str(stop.get("dProgType") or "") == "CANCELLED" or bool(stop.get("isCancelled")) \
        or str(journey.get("status") or "") == "CANCELLED"


# --------------------------------------------------------------------- parsing
def parse_station_board(res: dict[str, Any], *, source_id: str,
                        tz: ZoneInfo = TZ) -> list[Departure]:
    """`svcResL[i].res` of a StationBoard call → our Departure list."""
    common = res.get("common") or {}
    products = common.get("prodL") or []
    out: list[Departure] = []
    for journey in res.get("jnyL") or []:
        stop = journey.get("stbStop") or {}
        prod_ref = (journey.get("prodL") or [{}])[0]
        index = prod_ref.get("prodX")
        product = products[index] if isinstance(index, int) and index < len(products) else {}
        planned = _dt(journey.get("date"), stop.get("dTimeS"), tz)
        if planned is None:
            continue
        real = _dt(journey.get("date"), stop.get("dTimeR"), tz) if _is_live(stop) else None
        platform = (stop.get("dPltfS") or {}).get("txt") or None
        out.append(
            Departure(
                source_id=source_id,
                line=line_for(product) or "?",
                mode=mode_for(product),
                towards=str(journey.get("dirTxt") or ""),
                planned=planned,
                real=real,
                platform=platform,
                cancelled=_is_cancelled(stop, journey),
                extra={
                    "product": product.get("name"),
                    "cat": (product.get("prodCtx") or {}).get("catOutL"),
                    "realtime": real is not None,
                    "jid": journey.get("jid"),
                },
            )
        )
    out.sort(key=lambda d: d.when)
    return out


def parse_locations(res: dict[str, Any], *, source_id: str) -> list[StopRef]:
    """`svcResL[i].res` of a LocMatch call → StopRef list."""
    stops: list[StopRef] = []
    for loc in (res.get("match") or {}).get("locL") or []:
        if loc.get("type") not in ("S", None):
            continue  # addresses, POIs, coordinates: not board material
        ext = loc.get("extId") or loc.get("id")
        if not ext:
            continue
        stops.append(
            StopRef(
                source_id=source_id,
                stop_id=str(ext),
                name=str(loc.get("name") or ""),
                lines=(),
                station_group=None,
                detail=f"IBNR {ext}",
            )
        )
    return stops


# --------------------------------------------------------------------- adapter
def _random_id() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))


class SalzburgSvv:
    """SourceAdapter for kind="salzburg_svv" (HAFAS HAMM)."""

    kind = "salzburg_svv"

    def __init__(self, source: Source, *, client: httpx.Client | None = None) -> None:
        self.source = source
        self.url = str(source.options.get("endpoint") or HAMM_URL)
        self.ext = str(source.options.get("ext") or HCI_EXT)
        self.aid = str(source.options.get("aid") or HCI_AID)
        self.timeout_s = float(source.options.get("timeout_s", 15))
        self.ttl_s = int(source.options.get("ttl_s", 60))
        self.min_interval_s = int(source.options.get("min_interval_s", 30))
        self._client = client
        self._owns_client = client is None
        self._breaker = CircuitBreaker()
        self._cache: TTLCache[list[Departure]] = TTLCache(
            self.ttl_s, min_interval_s=self.min_interval_s, max_stale_s=900
        )
        self._loc_cache: TTLCache[list[StopRef]] = TTLCache(300, min_interval_s=5, max_stale_s=1800)
        self._last_error: str | None = None
        self._last_ok_at: datetime | None = None

    # ------------------------------------------------------------------ plumbing
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout_s,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            )
        return self._client

    def close(self) -> None:
        if self._client is not None and self._owns_client:
            self._client.close()
            self._client = None

    def _call(self, frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """One HAMM round trip. Raises SourceError; never returns a gate error."""
        if self._breaker.is_open:
            raise SourceError(self.source.id, "circuit breaker open")
        body = {
            "id": _random_id(),
            "ext": self.ext,
            "ver": HCI_VER,
            "lang": "deu",
            "auth": {"type": "AID", "aid": self.aid},
            "client": HCI_CLIENT,
            "formatted": False,
            "svcReqL": frames,
        }
        try:
            resp = self.client.post(self.url, json=body)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            self._breaker.record_failure()
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise SourceError(self.source.id, str(exc)) from exc

        err = payload.get("err")
        if err not in (None, "OK"):
            self._breaker.record_failure()
            self._last_error = str(payload.get("hammError") or err)[:200]
            raise SourceError(self.source.id, f"gate error: {self._last_error}", retryable=False)

        self._breaker.record_success()
        self._last_error = None
        self._last_ok_at = datetime.now(TZ)
        return list(payload.get("svcResL") or [])

    # ------------------------------------------------------------------ protocol
    def search_stops(self, query: str, limit: int = 12) -> list[StopRef]:
        text = query.strip()
        if len(text) < 2:
            return []
        key = f"{text.casefold()}|{limit}"

        def fetch() -> list[StopRef]:
            res = self._call([
                {
                    "meth": "LocMatch",
                    "id": "1|1|",
                    "req": {"input": {"field": "S", "loc": {"name": text, "type": "S"},
                                      "maxLoc": max(1, limit)}},
                }
            ])[0].get("res") or {}
            return parse_locations(res, source_id=self.source.id)

        cached = self._loc_cache.get_or_fetch(key, fetch)
        if cached.value is None:
            log.warning("SVV stop search failed: %s", cached.error)
            return []
        return list(cached.value)[:limit]

    def departures(self, stops: list[StopRef], *, horizon_min: int = 60,
                   max_rows: int = 20, now: datetime | None = None) -> Result:
        now = (now or datetime.now(TZ)).astimezone(TZ)
        if not stops:
            return Result(departures=[], ok=False, error="no stops")

        collected: list[Departure] = []
        stale = False
        error: str | None = None
        # the board window doubles as "which lines serve this stop": ask for as
        # many journeys as the horizon needs, capped so a discovery call stays cheap
        dur_min = min(max(horizon_min, 60), 360)
        max_jny = min(max(max_rows * 2, 40), 120)
        for stop in stops:
            ext = stop.station_group or stop.stop_id
            key = f"{ext}|{now:%Y%m%d%H%M}|{dur_min}|{max_jny}"
            cached = self._cache.get_or_fetch(
                key, lambda ext=ext: self._fetch_board(ext, now, dur_min, max_jny)
            )
            if cached.value is None:
                stale = True
                error = cached.error or "no data"
                continue
            stale = stale or not cached.ok
            collected.extend(cached.value)

        wanted = {line.strip().casefold() for stop in stops for line in stop.lines}
        horizon = now + timedelta(minutes=horizon_min)
        rows = [
            d for d in collected
            if d.when <= horizon and (not wanted or d.line.casefold() in wanted)
        ]
        rows.sort(key=lambda d: d.when)
        return Result(departures=rows[:max_rows], ok=not stale, error=error)

    def _fetch_board(self, ext_id: str, now: datetime, dur_min: int = 120,
                     max_jny: int = 40) -> list[Departure]:
        res = self._call([
            {
                "meth": "StationBoard",
                "id": "1|1|",
                "req": {
                    "type": "DEP",
                    "stbLoc": {"extId": str(ext_id)},
                    "date": f"{now:%Y%m%d}",
                    "time": f"{now:%H%M%S}",
                    "dur": dur_min,
                    "maxJny": max_jny,
                },
            }
        ])[0].get("res") or {}
        return parse_station_board(res, source_id=self.source.id)

    def health(self) -> dict[str, Any]:
        return {
            "ok": self._last_error is None,
            "last_ok_at": self._last_ok_at.isoformat() if self._last_ok_at else None,
            "last_error": self._last_error,
            "breaker_open": self._breaker.is_open,
            "ttl_s": self.ttl_s,
            "endpoint": self.url,
        }
