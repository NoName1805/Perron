# Perron — handoff for the next agent

> Status: **the software is done and tested; the hardware is not built yet.**
> Branch `main`, commit `d5f5e52`, `164 passed`, `ruff` clean.
> This folder is a full working copy of the repository (including `.git`).
> The original checkout was `~/Documents/AI/display-ubahn`.

## What this is

A battery-powered **792 × 272 e-paper departure board** for the wall (Elecrow
CrowPanel 5.79", ESP32-S3). It shows the next Vienna departures and, when a train
must be caught, flips into a **"leave in 7 min"** band. Two boards, two users,
one public backend.

**The decision everything hangs on (D1):** the *server* renders the frame — 26 928
bytes, 1 bit per pixel — and the ESP32 only blits it, then deep-sleeps for as long
as `X-Next-Wake` says. So: real fonts and umlauts, UI changes without reflashing,
one shared transit poll, ~1 100 lines of firmware.

## Run it (5 minutes)

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head                      # SQLite at data/perron.db
.venv/bin/uvicorn app.main:app --port 8099          # web UI + API
.venv/bin/python -m pytest -q                       # 164 tests, no network
.venv/bin/ruff check app tests migrations
```

First run: `/setup` creates the admin (the page disappears afterwards). Then
`/enroll` pairs a board with the 8-character code it shows, `/devices/<id>` is the
page builder, `/plans` is the catch engine.

A demo instance was left running on the author's desktop at `127.0.0.1:8090`
with two seeded boards (`demo@perron.at` / `demo password 123`, throwaway SQLite
at `/tmp/demo.db`). It is **not** part of this folder and must not be treated as
data.

## Where things are

```
README.md          the public front door (screenshots from previews/)
PLAN.md            design record: decisions D1–D18, data model, milestones, §19 changelog
docs/AUDIT.md      18 security findings with the test that proves each fix
docs/SECURITY.md   threat model: sessions, HMAC device signing, throttles
docs/DATA_SOURCES.md  S1 Wien OGD, S2 VAO HAFAS (Salzburg + ÖBB trains), fair use
docs/DEPLOY.md     quadlets on perron-host + haproxy-manager fields
app/               FastAPI: sources, render, models, auth, enrollment, catch engine, routes
  sources/salzburg_svv.py   the reverse-engineered HAFAS client (see below)
  catch.py                  pure phase machine (approach/action/now/missed)
  plans_service.py          band for a device + phase history
  scheduler.py              background sweeper, 20 s
firmware/          PlatformIO, ESP32-S3; runs on unit 01 (frames, ETag, deep sleep)
case/              OpenSCAD + STLs + print guide
deploy/            Containerfile, quadlets, backup timer, install.sh
tests/             164 tests; fixtures include real HAFAS/Wiener Linien payloads
```

## State, honestly

| | |
| --- | --- |
| Backend, web UI, catch engine | ✅ tested (164), ruff clean, `pip-audit` clean |
| Container | ✅ builds; ran with Postgres 17, migrations, live 26 928-byte frames |
| Firmware | ✅ **flashed and running on unit 01** (2026-11-24): panel draws, `epd_test` refresh 1.67 s; see below |
| Case | ✅ STLs ready; dry-fit coupon still to be printed before the 5-hour print |
| Unit 01 hardware | ✅ identified: ESP32-S3R8, 8 MB flash + 8 MB PSRAM, USB-C/CH340C, MAC `b8:1f:3f:xx:xx:xx` — `hardware/UNIT-01.md` |
| Deployment | ✅ **running on perron-host** since 2026-11-24: `http://10.0.0.42:8099`, quadlets `perron-api` + `perron-db`, `/health` ok. ⏳ HAProxy vhost `board.example.org` not set up |
| GitHub | ⏳ no remote configured, push pending |

## Data sources — the two that exist

**S1 · Wiener Linien OGD (`wienerlinien_ogd`)** — realtime departures.
Trap that costs hours: `monitor?stopId=` wants the **RBL platform number**, not the
DIVA station number. `data/seed/nestroyplatz.json` has verified RBLs
(`2395, 4114, 4115` U1; `5708, 5709` N25). TTL 30 s, floor 15 s.

**S2 · VAO HAFAS (`salzburg_svv`)** — Salzburg buses **and ÖBB trains**, one gate:
`POST https://fahrplan.salzburg-verkehr.at/hamm/gate/` with

```json
{"id":"<rand>","ext":"WEBAPP.1","ver":"1.98","lang":"deu",
 "auth":{"type":"AID","aid":"nextgen"},
 "client":{"id":"HAFAS","type":"WEB","name":"vs_svv","l":"vs_svv"},
 "formatted":false,"svcReqL":[{"meth":"StationBoard","id":"1|1|","req":{...}}]}
```

Four traps, all documented in `docs/DATA_SOURCES.md` S2 and pinned by tests:

1. `ext` is an **enum** — the site's own `vs_svv` is rejected, `WEBAPP.1` works.
2. `pt` is an enum: `STD | FRST | LAST | OFF` (not `DEP`).
3. `err == "OK"` means **success**.
4. Stations are `extId` (IBNR-like, e.g. `455080500`), never a hand-built `lid`.

Product category lives in **`prodCtx.catOutL`** (`S-Bahn`, `Zug`, `ICE`, `U-Bahn`,
`Straßenbahn`, `WESTbahn`), *not* top-level `catOut` — that is why S-Bahn/U-Bahn
once came out as "other". WESTbahn hides its line (`"xxx"`, `lineHidden`), so the
printed name `WB 963` is the badge.

Probe it in seconds: `python -m app.tools.svv_probe --board 490134900` (Wien Hbf),
`--trip "Salzburg Hauptbahnhof" "Wien Hauptbahnhof"`, or `"Ferdinand-Hanusch-Platz"`.
Fixtures: `tests/fixtures/svv_hamm.json`, `tests/fixtures/vao_trains.json`.

**Fair use:** TTL 60 s, upstream floor 30 s, one request per stop per minute,
attribution line stays on. Nothing is affiliated with Wiener Linien, Salzburg
Verkehr, VAO or ÖBB.

## Security posture (don't regress it)

Read `docs/AUDIT.md` and `docs/SECURITY.md` first. The non-obvious parts:

- **Two factors per device**: bearer token (stored as SHA-256) **and** an HMAC
  signature over `METHOD\nPATH\nQUERY\nTIME\nNONCE\nsha256(body)`, key derived
  from the token. 300 s skew, 600 s nonce cache. `PERRON_DEVICE_SIGNING=required`
  in production (firmware implements it in `api.cpp`).
- **Default-deny frames.** `PERRON_ALLOW_ANON_FRAMES` is only for the dev preview.
- **`TrustedHostMiddleware`** + `PERRON_ALLOWED_HOSTS`; the CSRF origin check
  compares **hostnames** (an Origin carries the port, the allow-list does not).
- **`uvicorn --workers 1`** — sessions, throttles, nonce cache and the sweeper are
  in-process.
- Production env: `PERRON_SECURE_COOKIES=1`, `PERRON_TRUST_PROXY=1`,
  `PERRON_HEALTH_DETAIL=0`, `PERRON_DEVICE_SIGNING=required`.

## Pitfalls that already bit (each is commented in the code)

1. **SQLAlchemy compares JSON with `==`** — a shallow copy whose shared nested list
   mutates is never persisted. Config edits use `copy.deepcopy` (`routes_web._config`).
2. **Station forms need the widget index.** They once didn't, so editing lines on
   the second transit widget silently edited the first (`tests/test_page_builder.py`).
3. **`Canvas.text_right` is vertically centred (`rm`)** — it used `ra` and every
   right-aligned value sat a few pixels low.
4. **Narrow cells**: `system_status` and `banner` switch to a compact form below
   420 px; the split layout's aside column is 270 px.
5. **Plans are wall-clock**: evaluate in `Europe/Vienna`. Using UTC shifted every
   "go in N min" by an hour.
6. **Wheel packaging**: `templates/`, `static/` and `locales/` must stay in
   `[tool.setuptools.package-data]`, or the installed app 500s. CI asserts it.
7. **Fresh install bootstrap**: the app writes a default `sources.json` and
   downloads the OGD stop list; `StopIndex` must not cache a "file missing" index.
8. **`pkill`/restart chains have timed out here** — use `fuser -k PORT/tcp`.
9. **curl + umlauts** look mojibake in terminals; browsers are fine.

## What is left, in order

1. **Print `case/stl/perron_dryfit.stl`** (~15 min) and run the 5-point checklist in
   `case/README.md` **before** the 5-hour bezel+shell print. If it doesn't drop in,
   adjust `mod_clear` in `case/perron_case.scad`.
2. **Hardware bring-up** (`firmware/README.md` has the checklist): verify the SPI
   pins marked unverified in `firmware/include/config.h`, paste ISRG Root X1 into
   `firmware/src/certs.cpp` (the build *fails* until then), panel, portal, sleep
   current.
3. **Deploy**: `deploy/install.sh` on `perron-host`, then the HAProxy vhost for
   `board.example.org` (fields in `docs/DEPLOY.md`), then pair both boards.
4. **One real restore test** from a `pg_dump`.
5. Optional: `audit_log` / `plan_events` retention job (unbounded today).

## Environment notes

- Local venv here is Python **3.15**; CI targets 3.13; `requires-python >= 3.11`.
- `podman` 6.1 works, but `podman-compose` on this host is **broken** (missing
  module) — validate compose by running the two containers manually, as was done.
- PlatformIO 6.2 is installed in `.venv`; the firmware build needs
  `PLATFORMIO_BUILD_FLAGS=-DPERRON_TLS_INSECURE=1` until the cert is pasted.
- Fonts: the renderer needs **DejaVu Sans Bold**; the container installs
  `fonts-dejavu-core` for exactly that reason.

## Hardware bring-up — 2026-11-24 (unit 01)

The panel is real: `esptool flash-id` over USB-C reports **ESP32-S3 (QFN56) rev
v0.2, 8 MB flash, 8 MB embedded PSRAM**, MAC `b8:1f:3f:xx:xx:xx`, CH340C on
`/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`. So `default_16MB.csv` was
wrong from the start — the build uses `default_8MB.csv` now.

The pin map in the plan was a guess and it was wrong. Elecrow's own 5.79 sources
give the real one, now in `include/config.h`:

```
SCK 12 · MOSI 11 · CS 45 · DC 46 · RES 47 · BUSY 48 · panel power GPIO7
```

`pio run -e epd_test -t upload` paints "Perron / unit 01" and hibernate; first
full refresh took 1.67 s. The main firmware builds for the same target (30.9 %
RAM, 29 % of the 3.19 MB OTA slot) and is what should go on next.

Details, open questions and the battery/ADC caveats: `hardware/UNIT-01.md`.

## 2026-11-24 — edge fixed, Wi-Fi baked in for the bench

- **The 503 was a health-check bug, not the app.** The `ubahn` pool borrowed
  `bin-check` (GET `/`, expect 200 — the app answers 303), then its own monitor
  still failed because its **Host header was empty**, so HAProxy sent
  `Host: be_ubahn` and `TrustedHostMiddleware` answered 400. Fixed in
  haproxy-manager: `GET /health`, expect 200, Host header `board.example.org`,
  `timeout server 30s`. Verified 60 s of steady 200s. The "works for ~10 s then
  503" fingerprint is always a failing check: HAProxy starts servers UP and only
  the first failed check marks them DOWN.
- **Env posture switched to production:** `PERRON_SECURE_COOKIES=1`,
  `PERRON_TRUST_PROXY=1`, `PERRON_BASE_URL=https://board.example.org`.
- **Bench Wi-Fi fallback:** `firmware/include/wifi_dev.h` is a symlink to
  `~/.config/perron/wifi_dev.h` (0600, outside the repo) with
  `PERRON_WIFI_SSID`/`PERRON_WIFI_PASS`; `netcfg::load()` uses it only when NVS
  is empty. NVS wins, so a portal-entered network survives a reflash. Remove the
  symlink for production units.
- **Users:** `admin@example.org` (admin) and `user@example.org` (user,
  created via the app's own `hash_password`, login verified). No change-password
  page exists in the app — a password change means re-hashing in the DB.
- **Devices:** 0. Ownership is decided at `/enroll`, so the account that enters
  the code owns the board. First board is meant for that account.

### Board is live (unit 01)

`https://board.example.org` serves, the board pairs, paints and heartbeats.

Two **firmware** bugs found by watching the live server, both fixed:

1. **First frame after pairing went out unauthenticated.** `main.cpp` called
   `api.begin(cfg.server, cfg.token)` *before* `enroll::run()`, so the `Api`
   object still held the empty pre-pair token. The board paired, saved a good
   token to NVS, then asked for a frame as `Authorization: Bearer ` → **401**.
   Fix: `api.begin(cfg.server, cfg.token)` again after a successful enroll.
2. **One 401 bricked the board.** The `frame.unauthorized` branch wiped the token
   from NVS immediately and the board then looped on `POST /device/enroll` →
   server answers **409 already_claimed** → "Pairing failed · already paired"
   forever, with a perfectly valid token still sitting in the DB. Fix: count
   consecutive 401s in `RTC_DATA_ATTR rtc_unauth`, clear only after three
   (~15 min apart); a single rejection now shows "Not authorised" and retries.

Recovery for an already-bricked board: revoke it in the UI (state → `revoked`,
token hash nulled), the next enroll mints a fresh code, claim it again.

**PSRAM:** the module's 8 MB PSRAM is **octal**. With the default quad setting
every boot logged `E psram: PSRAM ID read error: 0x00ffffff`. Fixed with
`board_build.arduino.memory_type = qio_opi` (implies `BOARD_HAS_PSRAM`, so that
define is gone) — boot log is now clean.

**Measured on the bench:** frame 200 + heartbeat 200 per wake, `last_seen_at`
updates, `last_frame_etag` set, RSSI ≈ −72…−85 dBm. Battery reads **6.1 V** with
no cell attached — the divider floats high without a battery, so ignore it until
the cell is wired and `batcal` is calibrated.

**Open:** `PIN_BTN_A = 0` is the **BOOT strap**, and the 5 s "reopen the portal"
path from the comments was never implemented (only the 10 s factory reset).
Holding GPIO0 through a reset enters the ROM loader instead of the app, so both
hold paths need the real MENU/EXIT GPIOs from Elecrow's schematic before they can
be trusted. Until then, changing Wi-Fi on site means: let the board fail to
connect, reflash with a different `wifi_dev.h`, or re-pair.

## 2026-11-24 (later) — panel fixed, M2b features shipped

### The panel was blank because `epd::blit()` never drew

Two bugs, both invisible from the server (frames were served with 200 throughout):

1. `blit()` never called `power_on()`/`init_once()`, so on any boot that did not
   first paint a message it talked to an unconfigured display object.
2. `writeImage(frame, 0, 0, EPD_W, EPD_H, false, false, false, false)` passes
   **four** bools where GxEPD2 1.6.9 takes **three**. C++ silently picked the
   *two-bitmap* overload: `black=frame, colour=nullptr, x=0, y=792, w=272,
   h=false` — nothing drawn, no error, no warning.

Now it uses the pattern epd_test proved on this panel: `power_on()`,
`setFullWindow()`, `firstPage()` → `fillScreen(WHITE)` + `drawBitmap(…, GxEPD_BLACK)`
→ `nextPage()`. The wire format is 1 = black, so the bitmap draws straight in.
Partial refresh stays unimplemented on purpose: the rail is cut and the panel
hibernates every wake, so the controller has no previous image to diff against.

**Serial diagnostics added** (`[perron] boot/wifi/frame/heartbeat/sleep`): the
firmware was printing nothing at all, which is exactly why both bugs above and
the empty-token bug survived a whole bring-up session.

### M2b: weather, quotes, PWA, passkeys

* **Providers** (`app/providers/`), both **keyless**: Open-Meteo (geocoding +
  forecast, CC BY 4.0) and Yahoo's chart endpoint (best effort, 429-aware).
  `app/fetch.py` had the TODO "providers land in M2b" — that is now closed.
* **No location is compiled in.** The page builder geocodes a name the user
  types (`GET /geo`) and stores `{place, lat, lon, tz}` in the widget; without
  one the widget draws "pick a place". New widget: `weather.days` (2–5 days).
* **PWA**: `manifest.webmanifest`, `sw.js` served from the root (scope `/`),
  generated icons (`python -m app.tools.make_icons`), iOS meta tags, an offline
  card. The service worker caches **only the shell** — never HTML, because every
  page is somebody's board config behind a session cookie.
* **Mobile UI**: bottom tab bar below 760 px, 44 px targets, 16 px inputs (below
  that iOS zooms the page), safe-area insets, sticky header.
* **Passkeys** (`app/passkeys.py`): registration + **usernameless** login
  (empty `allowCredentials`, so the phone offers its passkey without an email),
  challenges in the database (single-use, 5 min), password kept as the fallback.
  Password login is untouched.
* **Housekeeping**: `RetentionJob` (90 d for `audit_log`/`plan_events`, expired
  challenges always), closes the last open item in `docs/AUDIT.md`.
* **`deploy/install.sh` fixed**: it called `systemctl --user start` on a running
  unit, so re-running after a rebuild kept the old image. It now **restarts** the
  API (the DB is only started).

Verified live on `https://board.example.org`: manifest/SW/icons 200, passkey options
return `rp.id = board.example.org`, geocoder answers, 185 tests pass.

### The bug that cost the whole battery story: HTTPClient drops unregistered headers

Symptom: the board slept **120 s** on a page the server said should be 60 s, and
every wake was a **200** — never a 304 — so it downloaded 26 928 bytes and
repainted every single time.

Cause: ESP32's `HTTPClient` parses every response header but **only stores the
ones registered with `collectHeaders()`** (it keeps `Location`, `Set-Cookie` and
`Transfer-Encoding` for itself). `http.header("ETag")` and
`http.header("X-Next-Wake")` therefore always returned `""`:

* `X-Next-Wake` fell back to `SLEEP_FALLBACK_S` (120 s) — wrong wake interval;
* `ETag` was never stored, so `If-None-Match` was never sent and the design's
  whole "a 27 KB download becomes a 304" optimisation (PLAN.md §9) never ran;
* `X-Frame-Kind` was always empty, so `full_refresh` was always false.

Fix: `collect_response_headers()` in `app/... firmware/src/api.cpp` registers
`ETag`, `X-Next-Wake`, `X-Frame-Kind`, `X-Frame-Bytes`, `X-Frame-Etag`,
`X-Server-Time` on both clients (frame + heartbeat). Verified on the panel:
`sleep=60s`, etag round-trips, and `scripts/check_device_api.py` proves the
server answers **304 with 0 bytes** on `If-None-Match`.

Also fixed in the same pass: the boot log printed the etag *before* storing it
(always empty), and the 304 branch now says so explicitly.

### Unit 01 now shows the weather

Its page was switched from `board` (2 slots) to `split` — departures left,
weather/forecast/status right — with the U1-only filter preserved:

* `aside1` `weather.now`, `aside2` `weather.days` (3 days), both at Wien
  (geocoded, not hardcoded), `aside3` `system.status`.
* `config_version` 2 → 3; the board re-fetched on its next heartbeat.
* The previous config is saved at `~/.config/perron/backups/unit01-config-*.json`
  and `scripts/` has `reconfigure_unit01.py` if it has to be re-applied.

Small renderer fixes that came out of looking at real frames: the place line in a
narrow weather cell is left-aligned, `weather.days` shows the rain chance instead
of a condition word that cannot fit 90 px, and `system.status` prints a bare
`16:35` in narrow cells so the station name is not truncated to "Nestro…".

`scripts/check_device_api.py` is the new end-to-end smoke test (enrol → claim →
signed frame → 304 → unsigned 401). Run it after any deploy that touches auth.

### Backup + restore test (first real one)

`perron-backup` had never run (the timer is armed for 03:15 and the service was
created in the afternoon), so there was no dump at all. Ran it by hand: 29 kB
`perron-2026-11-24.dump` plus `health-2026-11-24.json`. Restored it into a
scratch `perron_restore_test` database and compared counts table by table —
users 2, devices 1, sessions 13, audit_log 23, plans/plan_events/passkeys 0 — all
identical. Scratch DB dropped. **The backup is proven, not just scheduled.**

### Buttons: the real pins, from Elecrow's schematic

The firmware assumed `PIN_BTN_A = 0` / `PIN_BTN_B = 14` — a guess. GPIO0 is the
**BOOT strap**, so the documented hold-to-reset could never have worked: holding
it through a reset enters the ROM loader instead of the app.

Read out of the Eagle schematic in Elecrow's repo (net → pin → pull-up):

| MENU | EXIT | UP | DOWN | BOOT | RESET |
| --- | --- | --- | --- | --- | --- |
| GPIO **2** | GPIO **1** | 6 | 4 | 0 (strap) | hardware |

All four are active-LOW with 4.7 kΩ pull-ups. Measured idle on unit 01:
`[perron] buttons MENU=1 EXIT=1` — HIGH, as expected, so an untouched or
half-built board cannot trigger a wipe.

Now implemented properly: one measured hold, two thresholds — **5 s** reopens the
captive portal and keeps the token (the on-site way to join a new Wi-Fi network,
no re-pairing), **10 s** wipes NVS. Press-test still to do.

## 2026-11-25 — rotation, partial refresh, footer, home + leave-by, 6 widgets

**Partial refresh works; the black flash is gone.** Measured on unit 01:
`full refresh 4301 ms` vs `partial refresh 863 ms`. Three pieces were needed:
`display.init(initial=false)` so the controller keeps its image, a
`setPartialWindow` refresh, and — the part that is easy to miss — **holding GPIO7
through deep sleep** (`gpio_hold_en` + `gpio_deep_sleep_hold_en`), otherwise the
rail sags and the controller loses the image. The server decides: `epd_partial`
in the heartbeat is true only when `schedule.power == "usb"` (on battery the
panel's idle current all night is not worth it). Every 20th frame is a full
refresh (`EPD_PARTIAL_LIMIT`) to clear ghosting, and a cold boot always is.

**Page rotation is server-side and stateless**: `page = (epoch // dwell) % n`.
No per-device state, survives restarts, and `X-Next-Wake` is capped to the time
left in the current slot so a page switch happens on the dot. Enabled in the
device page ("Seiten rotieren"), 30/60/120/300 s.

**Layouts**: `split` gained the footer it was missing (battery/RSSI came back) and
there is a new `tiles` layout (2×2 + footer). Hairline slot guides are drawn
*before* the widgets, so text-only tiles no longer read as one jumble while the
plan band still fills its slot black.

**Home location** (`app/providers/geocode.py`): address → ÖBB HAFAS `LocMatch`
(the only keyless service that resolves house numbers) → nearest stop from the
OGD list → walk time (distance × 1.25 detour at 4.8 km/h). **The stop probe
matters**: the OGD list mixes platform RBLs with one station pseudo-RBL per DIVA,
and Praterstern's pseudo-RBL (5707) answers with an empty monitor — so the
candidate platforms are probed once at save time and only a live one is stored
(4112 = Praterstern, U1 towards Alaudagasse, for Afrikanergasse 7).

**`plan.leave`** — "when must I walk out of the door": the last departure that
still arrives before a deadline you cannot miss (e.g. the last train to St.
Pölten), minus the walk. Deadline is interpreted as the *next* occurrence, which
is why it first came out permanently "missed".

**New widgets**: `transit.next` (hero card), `weather.air` (European AQI + pollen,
Open-Meteo air-quality API), `sun.times`, `countdown`, `battery.big`, `plan.leave`.

**Data sources verified live 2026-11-25**: Wiener Linien OGD ✅ (departures +
stop search), Salzburg SVV ✅ (search + departures). **ÖBB**: `LocMatch` works
(`ver 1.80`, `ext OEBB.1`), but `TripSearch` rejects every `dep` shape I tried
(`PARSE ... req(dep)`) — a journey planner for the long-distance leg needs the
real request schema from Scotty's bundle. Until then `plan.leave` takes the
deadline as input, which covers the actual question.

Unit 01 now has two pages (split "Abfahrten", tiles "Kurz") with rotation at 60 s,
home = Afrikanergasse 7 → Praterstern 4112 (4 min).

## 2026-11-25 (later) — passkey bug, ghosting, easter egg, case v2

**Passkey login was broken by my own filter.** `_take_challenge()` filtered the
login challenge by `user_id`, but a usernameless login stores it with `user_id =
NULL` (the server does not know who is coming until the assertion names a
credential). Nothing matched → every sign-in answered `challenge_expired`
("Die Anfrage ist abgelaufen"). The filter now applies to `register` only.
Regression test in `tests/test_m2b_features.py`.

**Ghosting on page switch.** With rotation on, a partial refresh painted the new
page over the old page's pixels (visible as a shadow). The frame response now
carries `X-Frame-Page`; the firmware remembers the page it painted last
(`rtc_page`) and forces a **full** refresh when it changes. Partial stays for
same-page updates, which is where the 5× win is.

**Easter egg widget `egg`** — options `chance` (0–100, default 15). Deterministic
per hour (so the ETag stays stable inside a minute and the 304 path survives): it
draws either a drawn-by-rectangles U-Bahn or one of a few wisdoms, in de/en.

**Case v2** — `case/perron_case_v2.scad`: no stand, no wall mount, **no screws**
(bezel slides into rails with a friction detent), USB-C opening **with an
overmold relief** and a separate battery cut-out plus cable pocket, side buttons
reachable through a 1.2 mm wall with a 45° lead-in, back-button tappets removed.
**Not rendered yet** — OpenSCAD is not installed on this machine, so `case/stl/`
still holds v0.3. Print the `dryfit` part first. Bambu A1 (256³) fits; an A1 mini
does not at that orientation.

**ÖBB / Scotty**: `LocMatch` works, `TripSearch` still rejects every `dep` shape
(`PARSE … req(dep)`). The next step is pulling Scotty's JS bundle and reading the
actual request builder — that is a session of its own.

### TODO before publishing (asked for 2026-11-25)

- `git init` + `.gitignore` (`.venv`, `.pio`, `data/*.db`, `wifi_dev.h`,
  `~/.config/perron/**`), then a first commit and a push to the GitHub page.
- Strip host-specific bits: `deploy/perron.env.example` is already generic, but
  `firmware/include/wifi_dev.h` is a symlink to a *personal* file — make sure it
  is not copied (it is excluded from the vault mirror, not from git).
- Check `docs/` for anything mentioning `perron-host`, `10.0.0.x`,
  `board.example.org` — the code is generic, the docs are not.
- Decide on the licence header (MIT is already in `pyproject.toml`).

## 2026-11-25 (evening) — button paging, ÖBB adapter, case rendered

**Button → next page.** A tap on MENU or EXIT (any hold shorter than the 5 s
portal threshold) bumps `rtc_skip` in RTC memory, which the board sends as
`?skip=N` on every frame request. The server adds it to the stateless rotation
index: `index = (epoch // dwell + skip) % n`. No per-device rotation state, the
press survives a server restart (the firmware keeps resending it), and a long
hold still means portal/reset.

**ÖBB now has a real adapter** (`app/sources/oebb_hafas.py`, kind `oebb_hafas`,
registered and shipped in `DEFAULT_SOURCES`): all Austrian rail + bus, live, with
platforms and realtime flags. `Transit.monitor` / `transit.next` / `plan.leave`
can all point at it (source `oebb`, stop ids are HAFAS `extId`s, e.g. Wien Hbf
`8100008`, St. Pölten Hbf `8100008`… use `/api/stops?source=oebb&q=…`).

Protocol notes that cost the session (also in the module docstring):

* `ver` must be **1.80**, `ext` an OEBB schema (`OEBB.1`); `vs_webapp` → `VERSION`.
* **`TripSearch` is unusable without its real schema**: empty `req` answers OK,
  every location field name I tried (`dep`, `arr`, `depLoc`, `arrLoc`, `depLocL`,
  `from`, `to`, `orig`, `dest`, `via`, …) → `Parser error … req(dep)`. Only `numF`
  was accepted. A journey planner needs Scotty's JS bundle read — future work.
* **`StationBoard` works** and is what the adapter uses. The response is
  index-based: `jnyL[i].prodX` → `common.prodL[prodX]`, `jnyL[i].stbStop` carries
  `dTimeS/R`, `dPltfS/R.txt`, `dProgType == "PROGNOSED"`, and `dirTxt` is the
  destination. The printable line is `nameS` ("REX 3"); `name` is
  "REX 3 (Zug-Nr. 22751)".

**Bug found by that work:** `/api/stops` had been answering `null` since the
security pass — a stray `@app.get("/api/stops")` had been left on the rate-limit
helper instead of the handler. Regression test added. Wiener Linien search works
again.

**Case v2 rendered** with OpenSCAD 2021.01: `case/stl_v2/{tray,bezel,dryfit}.stl`.
Measured: tray 173.8 × 62.8 × 14.9 mm, bezel 174.4 × 62.8 × 3.5 mm — fits a Bambu
A1 and an A1 mini.
