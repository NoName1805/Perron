# Extending Perron — adding a network, a widget, a page

**v1 ships one network: Wiener Linien.** Everything below is the seam that makes
the next network a plugin instead of a rewrite. Nothing in the renderer, the
device API or the firmware knows the word "Wiener Linien" — they only know
`SourceAdapter`.

## Why the seam exists (and what would break it)

The contract is `app/sources/base.py`:

```python
class SourceAdapter(Protocol):
    kind: str
    def departures(self, stops, *, horizon_min=60, now=None) -> Result: ...
    def search_stops(self, query, limit=12) -> list[StopRef]: ...
    def health(self) -> dict: ...
    def close(self) -> None: ...
```

Everything downstream consumes `Departure` (line, towards, when, realtime flag,
platform, mode, extra). So the rules for staying extensible are:

1. **No adapter-specific fields in the renderer.** If a new network needs a new
   fact, it goes into `Departure.extra` (a dict) — never into a new column that
   only one adapter fills.
2. **No `if source == "wl"` anywhere.** The config carries the source id; the
   code only sees the adapter.
3. **No network knowledge in the firmware.** The device asks for page 0 and
   blits bytes. A new network is invisible to it.
4. **Failures are data, not exceptions.** An adapter returns `Result(ok=False,
   error=...)`; the page renders stale content with a `sched.` marker.

## Adding a network in 4 steps

### 1. Write the adapter

`app/sources/<kind>.py` — subclass nothing, just satisfy the protocol. Copy
`wienerlinien_ogd.py` as the template; it shows the three things every adapter
needs: a TTL cache, a breaker, and `Result` instead of raising.

```python
class MyNetwork:
    kind = "my_network"

    def __init__(self, source: Source) -> None: ...
    def departures(self, stops, *, horizon_min=60, now=None) -> Result: ...
    def search_stops(self, query, limit=12) -> list[StopRef]: ...
    def health(self) -> dict: ...
    def close(self) -> None: ...
```

### 2. Register the kind

One line in `app/sources/registry.py`:

```python
_FACTORIES = {
    WienerLinienOgd.kind: WienerLinienOgd,
    "my_network": MyNetwork,          # <-- this
}
```

### 3. Add the source to the deployment config

`data/sources.json` (or the `/admin` page once M3 lands):

```json
{"id": "mynet", "kind": "my_network", "label": "My Network",
 "options": {"ttl_s": 90}}
```

Two entries may share one `kind` — that is how ÖBB and Salzburg would both run
on `hafas_oebb` while staying separately throttled and separately diagnosable.

### 4. Point a page at it

In the web UI (or `data/pages.json`): a `transit.monitor` widget whose `watch`
entries carry `"source": "mynet"`. Done — the device picks it up on its next
heartbeat, no reflash.

## Tests to write with a new adapter

* **Parse a recorded payload** (like `tests/fixtures/wl_nestroyplatz_night.json`)
  — not a hand-written JSON. Real payloads catch real field names.
* **Upstream failure** returns `ok=False` and no exception.
* **Empty answer is valid** (`{"monitors": []}` at 02:00 is not an error).
* **Cache**: two calls inside the TTL hit upstream once.
* **Registry**: `build()` works and `/health` lists it.

`tests/test_registry.py` already locks the "unknown kind is skipped, not fatal"
behaviour and asserts that every kind in `data/sources.json` is registered — so
a typo in the config fails the test suite instead of silently blanking a board.

## v2 decision record — ÖBB trains and Salzburg buses

Status: **deferred** (2026-11-20, your call: ship Wien only in v1).

What we know for certain:

* **ÖBB publishes static GTFS only** — one ZIP per timetable period, yearly,
  CC BY 4.0, on `data.oebb.at`. There is **no GTFS-RT** feed. Verified twice.
* **pyhafas 0.6.1 has no ÖBB profile.** Installed and inspected: it ships DB,
  KVB, NASA, NVV, RKRP, VSN, VVV — no `OEBBProfile`. The "one adapter for ÖBB
  and Salzburg" plan from PLAN.md v0.4 does not work as written.
* Salzburg's regional operators are on the same national HAFAS backend that
  ÖBB's "Scotty" planner uses, so *if* a HAFAS client works, it covers both.

The four options, cheapest first:

| # | Option | Realtime? | Effort | Risk |
| --- | --- | --- | --- | --- |
| 1 | **Hand-rolled mgate client** against `fahrplan.oebb.at` | ✅ delay + platform | ~2 h spike, ~200 lines | unofficial, can break silently; needs a breaker + `sched.` fallback |
| 2 | **GTFS static only** (ÖBB + SVV via Mobilitätsverbünde Österreich) | ❌ scheduled times | ~4 h (ingest + weekly sync) | officially stable; "leave in 7 min" becomes "planned" only |
| 3 | **Node sidecar** with `hafas-client` (has a maintained ÖBB profile) | ✅ | ~6 h + a second runtime in the compose | someone else maintains the scraping; operational complexity |
| 4 | **Stay Wien-only** | — | 0 | a board that only does U-Bahn/tram |

**Update 2026-11-23:** option 1 was done, and it solved both networks at once.
Salzburg's planner is a Mentz HAFAS "HAMM" gate (`POST /hamm/gate/`) over the
**VAO national dataset** — verified to return ÖBB trains too (Wien Hbf: U-Bahn,
tram, S-Bahn, REX, IC, ICE, WESTbahn). The adapter is
`app/sources/salzburg_svv.py`; protocol, enums and fixtures are in
`docs/DATA_SOURCES.md` S2. A separate ÖBB adapter is no longer needed for
departure boards; option 2 (GTFS) stays useful only for stop names and as a
fallback if the gate closes.

Recommended when v2 starts: **spike option 1 for two hours, fall back to
option 2.** Realtime is the point of the catch feature, so it is worth one
time-boxed attempt; option 2 always leaves a useful board behind.

When v2 starts, the checklist is:

- [ ] Pick the option above and record the decision in PLAN.md §16.
- [ ] Write the adapter against a **recorded** payload (see "Tests" above).
- [ ] Register the kind, add the source to `data/sources.json`.
- [ ] Add a page that mixes Wien and the new network — that is the real test of
      the seam, since it forces per-row source handling.
- [ ] Update `docs/DATA_SOURCES.md` (licence + attribution line).

## Adding a widget (same idea, different seam)

A widget is a function `(ctx: Ctx) -> None` in `app/render/widgets.py`, added to
`REGISTRY` in `app/render/page.py`, plus a branch in `app/fetch.py` that fills
its data. It draws only inside `ctx.rect` and reads only its options — it never
touches the network or the database. A widget that needs data with a different
refresh cost should get its own provider TTL, because `X-Next-Wake` is the
minimum over the page's active providers.

## Adding a layout

A layout is a dict of named rectangles in `app/render/page.py`. Adding one does
not touch any widget; widgets clip themselves to whatever rect they are given.
