# Data sources — Vienna U-Bahn/tram, Salzburg buses, ÖBB trains

> **Shipping today:** **S1 · Wiener Linien** (OGD realtime) and **S2 · VAO
> HAFAS**, which is Salzburg's buses *and* ÖBB trains (reverse engineered
> 2026-11-23). The extension recipe lives in **`docs/EXTENDING.md`**.

This document is the contract the backend talks to, so a source can be added or
replaced without touching the renderer or the firmware.

## The short version

| Display need | Source | Realtime? | Official? | Refresh |
| --- | --- | --- | --- | --- |
| **v1** · Wien: U1 (and any U-Bahn, tram, bus) | **Wiener Linien OGD realtime** | ✅ countdown + real time | ✅ documented, fair-use policy | 30 s |
| **S2** · ÖBB trains (Wien Hbf, Salzburg Hbf, …) | **same VAO HAFAS gate** | ✅ delay + platform | ⚠️ unofficial endpoint, static GTFS is official | 60 s |
| **S2** · Salzburg buses (Obus, city + regional) | **Salzburg Verkehr HAFAS HAMM** | ✅ planned + realtime + platform | ⚠️ unofficial, public planner endpoint | 60 s |
| Stop names / scheduled times / search | Wiener Linien OGD CSV · ÖBB GTFS · SVV GTFS (via MVO) | — | ✅ CC BY 4.0 | weekly sync |

**Why one adapter for v1 and not four:** Wiener Linien has a clean,
purpose-built realtime API, so v1 uses it. Everything else in Austria sits on
the national HAFAS backend that ÖBB's "Scotty" planner already runs — but
**pyhafas 0.6.1 has no ÖBB profile**, so "one adapter for ÖBB + Salzburg" is a
v2 decision, not a given. Four options with costs are in `docs/EXTENDING.md`.

## Source catalogue

### S1 · Wiener Linien OGD realtime — `kind: "wienerlinien_ogd"`

```
GET https://www.wienerlinien.at/ogd_realtime/monitor
        ?stopId=<id>[&stopId=<id>…]&activateTrafficInfo=stoerungshort
→ {"data": {"monitors": [ … ]},
   "message": {"value": "OK", "serverTime": "2026-11-20T00:32:31+0100"}}
```

* One call covers **all modes at a stop**: U-Bahn, tram, bus, night line.
  `stopId` is the DIVA number of a *platform*, so a single station needs several
  ids (one per platform/direction) — the UI does that for you.
* Fields used: `lines[].name`, `lines[].towards`, `lines[].departures[].
  departureTime.countdown`, `.timeReal`, `.timePlanned`, plus
  `data.trafficInfos[]` for the disruption ticker.
* Limits: **≥ 15 s between calls** (fair use), we use a **30 s** TTL with
  single-flight and stale-serving. Empty `monitors` at night is normal, not an
  error.
* Stop list: `wienerlinien-ogd-haltepunkte.csv` (5 125 stops) and
  `wienerlinien-ogd-steige.csv` for platforms, from the same OGD download area.
* Licence: OGD Austria / CC BY 4.0-ish — attribution "Datenquelle: Stadt Wien –
  data.wien.gv.at", shown in the web UI footer.

### S2 · VAO HAFAS (Salzburg + ÖBB trains) — `kind: "salzburg_svv"`

Reverse engineered from the public planner on 2026-11-23. Everything below was
verified against the live gate (responses recorded in
`tests/fixtures/svv_hamm.json`); `python -m app.tools.svv_probe` re-checks it in
seconds.

```
POST https://fahrplan.salzburg-verkehr.at/hamm/gate/
content-type: application/json

{
  "id": "<random>", "ext": "WEBAPP.1", "ver": "1.98", "lang": "deu",
  "auth": {"type": "AID", "aid": "nextgen"},
  "client": {"id": "HAFAS", "type": "WEB", "name": "vs_svv", "l": "vs_svv"},
  "formatted": false,
  "svcReqL": [{"meth": "StationBoard", "id": "1|1|", "req": {...}}]
}
```

Four traps, in the order they cost time:

1. **`ext` is an enum.** The site's own config (`webcomponent/config/webapp.config.json`)
   names `vs_svv`, but the gate rejects it — the accepted value is `WEBAPP.1`.
2. **`pt` is an enum** for TripSearch: `STD | FRST | LAST | OFF`. `DEP` is
   rejected with a helpful ClassCastException.
3. **`err` is `"OK"` on success.** Treat `None` and `"OK"` as fine; only other
   values (with `hammError`) are failures.
4. **A station is `extId`, not a name.** `LocMatch` returns both the numeric
   `extId` (IBNR-like, e.g. `455080500`) and an opaque `lid`
   `A=1@O=…@X=…@Y=…@L=…@`. Never build a `lid` by hand; pass `extId` to
   `StationBoard`.

StationBoard request and the fields we use:

```
{"meth": "StationBoard", "req": {"type": "DEP", "stbLoc": {"extId": "455080500"},
 "date": "20261123", "time": "103500", "dur": 120, "maxJny": 40}}

res.common.prodL[prodX]   → {"name": "Obus 4", "number": "4", "catOutL": "Obus"}
jnyL[]                    → {"dirTxt": "Liefering", "date": "20261123",
                             "prodL": [{"prodX": 12}],
                             "stbStop": {"dTimeS": "105200", "dTimeR": "105100",
                                         "dPltfS": {"txt": "A"},
                                         "dProgType": "PROGNOSED"}}
```

* `dTimeS` planned, `dTimeR` realtime (only when `dProgType` is `PROGNOSED`),
  both `HHMMSS` plus `jnyL[].date`
* `catOutL` → mode: `Obus`/`Stadtbus`/`Regionalbus` → `bus`, `Straßenbahn` →
  `tram`, `S-Bahn`/`Zug` → `train`
* `dPltfS.txt` is the platform letter (A/B/C/…)

**Trains**: the product category is not at the top level — it lives in
`prodCtx.catOutL`:

```
{"prodCtx": {"catOutL": "S-Bahn", "line": "S3",  ...}, "name": "S3"}
{"prodCtx": {"catOutL": "Zug",    "line": "REX21"},    "name": "REX21"}
{"prodCtx": {"catOutL": "ICE",    "line": "ICE 1214",  ...}}
{"prodCtx": {"catOutL": "U-Bahn", "line": "U1"}}
{"prodCtx": {"catOutL": "WESTbahn", "line": "xxx", "lineHidden": true}, "name": "WB 963"}
```

Mapping: `U-Bahn` → metro, `S-Bahn` / `Zug` / `ICE` / `IC` / `EC` / `Railjet` /
`WESTbahn` → train, `Straßenbahn` → tram, `Obus` / `Stadtbus` / `Regionalbus` →
bus. Reading only the top-level `catOut` (which is usually absent here) is why
S-Bahn and U-Bahn used to be classified as "other".

WESTbahn hides its line (`line: "xxx"`, `lineHidden: true`), so the printed
`name` ("WB 963") is the badge text. Platforms can be ranges: `"9B-C"`,
`"11C-E"`.

**Fair use** (mirrors the Wiener Linien rules): TTL 60 s, upstream floor 30 s,
at most one request per stop per minute, no bulk crawling, attribution stays on.
Nothing here is affiliated with Salzburg Verkehr, VAO or ÖBB.

---

### S3 · HAFAS `oebb` — `kind: "hafas_oebb"` — *not needed any more*

> **Blocker found 2026-11-20:** pyhafas 0.6.1 ships no ÖBB profile (DB, KVB,
> NASA, NVV, RKRP, VSN, VVV only), and ÖBB publishes **static GTFS only** — no
> GTFS-RT. This section documents the intended design, not working code. See
> `docs/EXTENDING.md` for the four options.

```
client = pyhafas.PyHafas(client="oebb")
departures = client.get_departures(lid, date, time, max_trips, duration)
locations  = client.get_locations(search_term)
```

* pyhafas speaks the mgate protocol to `fahrplan.oebb.at` with the `oebb`
  profile; that backend is the national planner, so it returns **ÖBB trains and
  regional operators** (Salzburg AG Obus, etc.) with realtime delays.
* What we take from it: line name, direction/towards, planned time, realtime
  time, platform, and cancellations.
* **Risk, stated plainly:** this is an undocumented endpoint. Mitigation:
  (a) every HAFAS call is wrapped by our provider with a circuit breaker,
  (b) the frame falls back to `timePlanned` + a `sched.` marker,
  (c) provider is swappable per source id in config — if ÖBB blocks it we move
  Salzburg to S3 and ÖBB to S4 without touching anything else,
  (d) poll gently: **90 s TTL**, one call per station, only while a page that
  uses it is active, `User-Agent: perron/<version> (+contact)`.
* Optional later: register for the **Verkehrsauskunft Österreich (VAO)** API,
  which is the sanctioned route to the same data.

### S4 · SVV GTFS (Salzburg) — `kind: "gtfs_svv"` — *only if S2 disappoints*

* Static GTFS for the Salzburger Verkehrsverbund is published through
  **Mobilitätsverbünde Österreich** (`data.mobilitaetsverbuende.at`, download
  API + NeTEx/GTFS docs) and listed on the national access point
  `mobilitydata.gv.at`.
* Add later if needed: an EFA adapter (`XML_DM_REQUEST` against the SVV EFA
  instance) or GTFS-RT if SVV starts publishing it. Both slot into the same
  provider interface.

### S5 · ÖBB GTFS static — `kind: "gtfs_oebb"` — stop names + fallback

* `data.oebb.at` → "GTFS Fahrplan ÖBB 2026", ZIP, CC BY 4.0, updated yearly
  (plan period 14.12.2025 – 12.12.2026), download requires accepting the terms
  once (we store the zip locally, not in git).
* Used for: station search when HAFAS search fails, platform names, and
  scheduled departures when realtime is down.

## Unified model (what every adapter returns)

```python
@dataclass(frozen=True)
class Source:            # configured per deployment, referenced by device pages
    id: str              # "wl" | "oebb" | "svv"
    kind: str            # adapter id, see table above
    label: str           # shown in the UI: "Wiener Linien", "ÖBB", "Salzburg"

@dataclass(frozen=True)
class StopRef:
    source_id: str
    stop_id: str         # adapter-local id, opaque to the rest of the app
    name: str
    lines: tuple[str, ...]   # for the search UI, may be empty

@dataclass(frozen=True)
class Departure:
    source_id: str
    line: str            # "U1", "D", "S3", "REX 2", "Obus 3"
    mode: str            # metro | tram | bus | train | other   ← drives the icon
    towards: str
    planned: datetime
    real: datetime | None    # None ⇒ no realtime data available
    countdown_min: int | None  # from the API if it gives one (Wiener Linien does)
    platform: str | None
    cancelled: bool = False
    extra: dict = field(default_factory=dict)
```

Adapter contract (`app/sources/base.py`):

```python
class SourceAdapter(Protocol):
    kind: str
    def search_stops(self, q: str, limit: int = 12) -> list[StopRef]: ...
    def departures(self, stops: list[StopRef], horizon_min: int = 60,
                   max_rows: int = 20) -> list[Departure]: ...
    ttl_s: int                     # 30 / 90 …
    def health(self) -> dict: ...  # last ok, age, error
```

Everything downstream — plans, rendering, `X-Next-Wake` — only ever sees
`Departure`. Adding a source is: one adapter file + one registry entry + tests
with a recorded fixture.

## Refresh & budget

| | TTL | Why |
| --- | --- | --- |
| Wiener Linien | 30 s | documented floor is 15 s; countdown granularity is 1 min |
| HAFAS (ÖBB/Salzburg) | 90 s | unofficial endpoint → be polite; train delays change slowly |
| Weather (Open-Meteo) | 10 min | a nowcast does not change faster; geocoding cached 24 h |
| Stocks (Yahoo chart) | 5 min, 60 s floor | best effort — the edge 429s on bursts, stale served up to 12 h |
| Clock | local | no request at all |

`X-Next-Wake` = min(remaining TTL of every provider the **current page** uses,
next minute boundary if a countdown is on screen, next plan phase, local
midnight). A page with only a clock and the weather wakes once every 10 minutes;
the transit page every 30 s.

## Non-transit providers (keyless)

Two things on a board are not departures, and neither should cost the user an
account. Both live in `app/providers/` and need **no API key at all**, so a fresh
install works the moment it starts.

### Weather — Open-Meteo

| | |
| --- | --- |
| Geocoding | `https://geocoding-api.open-meteo.com/v1/search?name=<q>&count=8` |
| Forecast | `https://api.open-meteo.com/v1/forecast?latitude=&longitude=&current=…&daily=…&timezone=auto` |
| Key | none |
| Licence | **CC BY 4.0** — attribution in the web UI footer (`base.html`), keep it |
| Fair use | 10 000 calls/day; we cache 10 min per location, so a board wakes ~144×/day |

**No location is compiled in.** The user types a town in the page builder, the
server geocodes it, and `{place, lat, lon, tz}` is stored in the widget options.
A widget with no place draws “pick a place” instead of an empty cell.

WMO weather codes are mapped to short German/English text in
`app/providers/weather.py`. The **glyphs are carried in the data but never
drawn**: whether ☀/☂/❄ exist depends on which bold face the host has (Noto and
DejaVu differ), and a missing one renders as a tofu box — unacceptable at three
metres. Widgets use the words and numbers only.

### Shares — Yahoo Finance chart endpoint

`https://query1.finance.yahoo.com/v8/finance/chart/<symbol>?range=1d&interval=1d`
returns price, previous close and change percent in `chart.result[0].meta`.

Measured 2026-11-24: Stooq's CSV endpoint (the old plan) now 404s, and Yahoo
answers **429 “Edge: Too Many Requests”** to any request without a User-Agent and
to short bursts. So the provider sends a browser UA, spaces symbols 1.5 s apart,
retries twice with backoff, caches 5 min and serves stale for 12 h. Quotes are
delayed and **not investment advice**.

## Device config with several sources

> `sources` is deployment-level (managed in `/admin`, one row per network); it is
> shown inside the device example only so both halves are visible at once. Pages
> reference a source by `id`.

```json
{
  "sources": [
    {"id": "wl",   "kind": "wienerlinien_ogd", "label": "Wiener Linien"},
    {"id": "oebb", "kind": "hafas_oebb",       "label": "ÖBB"},
    {"id": "svv",  "kind": "hafas_oebb",       "label": "Salzburg"}
  ],
  "pages": [
    {"id": "wien", "name": "Wien", "layout": "board", "widgets": [
      {"slot": "main", "type": "transit.monitor", "options": {"watch": [
        {"source": "wl", "stop_id": "<U1 platform>",  "lines": ["U1"], "rows": 2},
        {"source": "wl", "stop_id": "<tram platform>", "lines": ["D", "1", "2"], "rows": 2}
      ]}}
    ]},
    {"id": "zug", "name": "Zug", "layout": "board", "widgets": [
      {"slot": "main", "type": "transit.monitor", "options": {"watch": [
        {"source": "oebb", "stop_id": "<Wien Hbf>", "lines": ["RJ", "RJX", "S3", "S7"]}
      ]}}
    ]},
    {"id": "sbz", "name": "Salzburg", "layout": "board", "widgets": [
      {"slot": "main", "type": "transit.monitor", "options": {"watch": [
        {"source": "svv", "stop_id": "<Salzburg stop>", "lines": ["1", "3", "25"]}
      ]}}
    ]}
  ]
}
```

Two `sources` entries can share one adapter (`kind`) — that is how ÖBB and
Salzburg both run on `hafas_oebb` while staying separately configurable,
throttled and diagnostic-able.

## Verification checklist (run in daytime, ~20 min)

**v1 — Wien only:**

- [x] **V1** Wiener Linien: `monitor?stopId=` for one U1 platform returns ≥ 1
      departure with `countdown` — record the id in `docs/stops.md`.
      *Verified 2026-11-29: Nestroyplatz U1 platform `4112`, 10 departures, realtime present.*
- [x] **V2** Wiener Linien: same for a tram platform (e.g. "D" at Oper).
      *Verified 2026-11-29: Oper/Karlsplatz `60200975` → lines `D 1 2 71` as `tram`,
      `59A` as `bus`, `WLB` as `tram`, all with a realtime time.*
- [x] **V5** Confirm the source answers with a polite `User-Agent` and no cookie
      jar; note any 403/429 behaviour.
      *Verified: the adapter sends `perron/0.10 (…)` and uses an `httpx.Client`
      without a cookie jar; no 403/429 seen in weeks of 30 s polls.*
- [x] **V6** Write the attribution line into the web UI footer (licence hygiene).
      *Done: `app/templates/base.html` footer, plus `system.status` `attribution`
      option on the board itself.*

**v2 — only when a network is actually added:**

- [x] **V3** HAFAS `oebb`: departures at Wien Hbf return long-distance trains
      with a realtime delay field.
      *Verified: `StationBoard type DEP` at `8100008` returns RJX/REX/RJ with
      `dTimeR` and `dProgType = PROGNOSED`.*
- [x] **V4** HAFAS `oebb`: departures at a Salzburg city stop return Obus lines
      (if this fails → switch Salzburg to S4/GTFS).
      *Verified: the SVV adapter returns Obus/Stadtbus/Straßenbahn lines from
      `fahrplan.salzburg-verkehr.at` (recorded fixture `tests/fixtures/svv_hamm.json`).*

## Deliberate non-goals

* No scraping of the ÖBB app or the WienMobil app (black-box, hostile).
* No GTFS-RT ingestion in v1 (nothing useful to ingest for ÖBB; Wien has a
  better native API).
* No journey planning / routing — this is a departure board, not a router.

### ÖBB / Scotty — `oebb_hafas` (implemented 2026-11-25)

`POST https://fahrplan.oebb.at/bin/mgate.exe`, `ver 1.80`, `ext OEBB.1`, auth
`{"type":"AID","aid":"OWDL4fE4ixNiPBBm"}`. All Austrian rail and bus.

* **`StationBoard` is the working method** (this is what the adapter uses):
  `req = {type:"DEP", stbLoc:{extId}, date, time, dur, maxJny}`. The response is
  index-based — resolve `jnyL[i].prodX` through `common.prodL`, and read timing
  from `jnyL[i].stbStop` (`dTimeS/dTimeR`, `dPltfS/R.txt`, `dProgType`).
  The printable line name is `nameS` ("REX 3"), not `name`.
* **`TripSearch` is not solved**: empty `req` → OK, but every location field name
  tried (`dep`, `arr`, `depLoc`, `arrLoc`, `depLocL`, `from`, `to`, …) fails with
  `Parser error: root.svcReqL.svcReqL.req(dep)`; only `numF` is accepted. A real
  journey planner needs the schema from Scotty's JS bundle.
* Stop ids are HAFAS `extId`s (Wien Hbf is `1290401` for the U-Bahn part,
  St. Pölten Hbf `8100008`). `GET /api/stops?source=oebb&q=Wien%20Hbf` resolves them.
* Fair use: one board request per stop per minute, TTL 60 s, 45 s floor, breaker
  after 3 failures. Attribution stays on. Not affiliated with ÖBB.
