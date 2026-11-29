# Perron — Live U-Bahn Board · Master Plan

**Version:** v0.17 — the changelog at the bottom is the authoritative history
(supersedes `u_bahn_e_ink_display_build_plan.md` v0.1 and this plan's v0.2/v0.3)
**Date:** 2026-11-20
**Owner:** klol  ·  **Fleet:** 2 devices, 2 users
**Status:** built and running — this document is the design record, not a to-do
list. Live status: `README.md` § Status.
**Host:** `board.example.org` · quadlet on `perron-host`

> **Codename "Perron"** — Viennese for *platform*. Working name, rename freely.

---

## 1. What we are building

A battery-powered, ultra-wide e-ink board that hangs on a wall and answers two
questions at a glance:

1. **"What's next?"** — live departures for the station(s)/line(s) you care about.
2. **"Do I have to run?"** — for a *planned* train you must catch
   ("Sunday 21:12, U3 → Simmering, be there at 21:05"), the board flips into
   a countdown that tells you *when to leave*, not when the train is.

Supporting requirements that drive the architecture:

| Requirement | Consequence |
| --- | --- |
| Two devices, two independent users | multi-user backend, per-device pairing, no data bleed |
| Publicly reachable backend | HTTPS, rate limiting, invite-only accounts, hardened device auth |
| Configure Wi-Fi **and** server URL before pairing | captive-portal provisioning with an advanced server field |
| "Match device to user" | claim-code handshake (device shows code, user approves in web UI) |
| Plan timers / special events for a specific U-Bahn | `CatchPlan` entity + scheduler + event-aware rendering |
| **Switch stations/lines in the web app, not on the device** | device config is data (`config_version` bump → next wake picks up the new frame) |
| **Leave room for other content: time, weather, stocks, …** | renderer is a **page → widgets** composition system (§8), not a fixed transit layout |
| Nice 3D-printable case, movable: desk · wall · on cable · on battery | `case/` — bezel + shell + tappets + desk stand, USB-C accessible in every orientation |
| Bambu Lab printer | parts exported as STL + a ready-to-slice guide (`case/README.md`, Bambu Studio/X1/P1/A1 settings) |

Non-goals for v1: photos/colour, touch input, iOS/Android app, GTFS-RT
ingestion, on-device UI editing, video/streaming data sources.

---

## 2. System overview

```
                          ┌──────────────────────────────────────────────┐
                          │  Wiener Linien OGD Realtime (HTTPS JSON)     │
                          └───────────────────▲──────────────────────────┘
                                              │ 1 fetch / stop-group / 30 s (shared)
┌─────────────────┐                    ┌──────┴────────────────────────────────────┐
│ Device A (you)  │  GET frame (+ETag) │  Perron backend  (FastAPI + uvicorn)      │
│ ESP32-S3 e-ink  │◄──────────────────►│  ├ /api/v1/device/*   (device token auth) │
│ 792×272 1-bit   │  X-Next-Wake hdr   │  ├ /api/v1/*          (session cookie UI)  │
└─────────────────┘                    │  ├ renderer (Pillow, 1-bit, server-side)  │
┌─────────────────┐                    │  ├ scheduler (APScheduler, in-process)    │
│ Device B (friend)│◄─────────────────►│  └ feed cache (in-mem + Redis optional)   │
└─────────────────┘                    └──────┬────────────────────────────────────┘
                                              │
                          ┌───────────────────┴──────────────┐
   you / friend ◄──HTTPS──►│ HAProxy edge (edge-01/02)     │
   browser                 │ TLS + cert (haproxy-manager)     │
                           └───────────────────┬──────────────┘
                                               │
                                  ┌────────────┴─────────────┐
                                  │ PostgreSQL 16 (podman)   │
                                  └──────────────────────────┘
```

**The single most important architectural decision: the device does not render,
it only paints.** The backend renders a 792×272 1-bit frame and the ESP32 blits
it into the panel framebuffer. Justification in §3 (D1).

### Component list

| # | Component | Tech | Runs on |
| --- | --- | --- | --- |
| C1 | `perron-api` | Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, Pillow, httpx, APScheduler | container (podman quadlet) |
| C2 | `perron-web` | Jinja2 + HTMX + Pico.css (no SPA build step) | same container |
| C3 | `perron-db` | PostgreSQL 16 | container |
| C4 | `perron-cache` | Redis 7 — **optional**, only if in-process cache proves insufficient | container |
| C5 | `perron-edge` | HAProxy (existing) + new vhost/cert via haproxy-manager | edge-01/02 |
| C6 | firmware | PlatformIO / Arduino-ESP32, GxEPD2 | 2 × CrowPanel |
| C7 | `case/` | Parametric OpenSCAD → STL | your printer |

---

## 3. Key decisions

| ID | Decision | Rationale | Rejected alternative |
| --- | --- | --- | --- |
| **D1** | **Server renders the frame** (1-bit raw bitmap), device only blits | UI/typography changes without reflashing; real fonts incl. umlauts and `ö/ü`; transit caching shared between devices; plan logic lives where the data is; firmware shrinks to ~600 lines | device-side rendering (v0.1 plan): every layout tweak = OTA, duplicate API clients, 2× API load, complex text layout on MCU |
| **D2** | **Server dictates the next wake interval** (`X-Next-Wake` header + config) | lets us poll every 30 s in the 40 min before a planned train and sleep 10 min otherwise — this is what makes a 1000 mAh cell viable | fixed 60 s sleep in firmware (wastes battery, can't react to events) |
| **D3** | **`If-None-Match`/304 skip-render** | if the frame is byte-identical, device refreshes nothing → no ghosting, no e-ink wear, less power | always refresh (ghosting, 15-cycle full-flash rule needed) |
| **D4** | **FastAPI + Postgres + server-rendered HTML (HTMX)** | you already run podman quadlets + Postgres-shaped work; Python gives Pillow (rendering) and clean OGD parsing; no npm/SPA build to maintain for 2 users | Node/NestJS (fine, but no Pillow), Go (fast but slower to iterate) |
| **D5** | **SoftAP captive portal + 8-char claim code** | works with iOS *and* Android with zero app; the e-ink screen itself is the pairing display — no stickers, no serial lookup | BLE/Web-Bluetooth (flaky on iOS), USB-serial config (needs a laptop every time), pre-flashed per-device secrets (no re-pairing) |
| **D6** | **Per-device bearer token + HTTPS + timestamp replay guard** | proportionate for a hobby deployment; revocable per device; no PKI to maintain | mTLS (more work, ~no extra value at 2 devices), JWT (harder revocation) |
| **D7** | **Invite-only accounts, Argon2id, server-side sessions** | backend is public; registration must not be open | open signup, magic links only |
| **D8** | **TLS terminated at HAProxy**, backend speaks plain HTTP on the internal net | reuses haproxy-manager's acme.sh cert automation and the existing VIP pair; backend stays a boring HTTP service | Caddy/Traefik in front (second TLS stack), TLS in uvicorn (cert reload pain) |
| **D9** | **Single container, 2 processes max** (api + db) | 2 users. Don't build a microservice fleet | k8s, Celery+beat, separate worker service |
| **D10** | **`ogd_realtime/monitor` polled at 30 s TTL, floor 20 s** | respectful to Wiener Linien, still "live" (countdown granularity is 1 min anyway) | per-device polling (2× load, plus a third device later = 3×) |
| **D11** | **Raw 1-bit transfer (26 928 B), MSB-first, row-aligned** | 792/8 = 99 bytes exactly, no padding; ~27 KB per fetch; no image decoder on MCU | PNG (needs decoder + more RAM), BMP (44-byte header, no benefit), RLE (negligible gain) |
| **D12** | **Case = front bezel + back shell + 4 × M3, no supports** | printable on a 220×220 bed, 2 main parts, serviceable, USB-C reachable from every orientation | snap-fit only (fatigue), one-piece shell (can't insert the module), resin (too big) |
| **D13** | **Renderer = pages → widgets, not a fixed transit layout** | "show weather on the right" must be a config change, not a firmware release; a new widget = one Python module + one template; device stays dumb | hard-coded departure layout (every idea = an OTA) |
| **D14** | **Widget data comes from provider modules with their own TTL** (transit 30 s, weather 10 min, stocks 60 s, clock local) | each source has a totally different refresh cost and failure mode; the frame's `X-Next-Wake` = the min over the providers that the current page actually uses | one global poll interval (either burns quota on stocks or starves transit) |
| **D15** | **v1 ships one source: Wiener Linien OGD (Wien U-Bahn/tram/bus). ÖBB trains and Salzburg buses are deferred to v2 behind the same adapter protocol** | your call (2026-11-20): ship Wien only, keep the seam. The registry already skips unknown kinds without taking the app down, so a v2 network is **one adapter module + one registry entry + one config line** — no renderer, API or firmware change. ÖBB publishes **static GTFS only** (yearly, CC BY 4.0), no GTFS-RT, and **pyhafas 0.6.1 has no ÖBB profile** — so v2 has a real decision to make, documented in `docs/EXTENDING.md` | building four networks in v1 (3× the code, an unofficial endpoint, and a spike before a single frame is served) |
| **D16b** | **Weather GeoSphere Austria, stocks Stooq** (both keyless) | no API-key babysitting for a 2-user box | OpenWeatherMap/Alpha Vantage (key + rate limits) |
| **D17** | **i18n from day one: English + German, per-user and per-device locale** | "English and German as optional" means every string lives in `i18n/{en,de}.json` from the first commit; retrofitting gettext into a UI built with hard-coded strings is miserable. The Viennese `2'` countdown notation stays in both locales (it is the format, not a word) | hard-coded English + big-bang translation later |
| **D18** | **Self-contained backup: nightly `pg_dump -Fc` + config export on `perron-host`, 14 daily / 8 weekly, restore test documented** | the existing `Pipeline/010` pull-backup was never finished, and a 2-user Postgres with no backup is exactly how you lose a project. Self-contained now; PBS or the pull-backup can consume the same directory later | "we'll do backups later" |
| **D16** | **Battery: keep the bought 902545 (1000 mAh); USB-powered mode is a first-class config** | cell is already paid for; the case + software make "plugged in, refresh every 20 s" and "on battery, refresh every 2 min" both possible | buying a bigger cell now |

---

## 4. Data model

Postgres, `snake_case`, UUID primary keys (except `stops`, which uses OGD ids).

```
users
  id uuid pk · email citext unique · password_hash (argon2id) · display_name
  role enum(admin,user) · totp_secret nullable · is_active bool · created_at · last_login_at

invites
  id uuid pk · code text unique (24 B base32) · created_by fk users
  email nullable · role default user · expires_at · used_at · used_by fk users

sessions
  id uuid pk · user_id fk · token_hash (sha256) · created_at · last_seen_at
  expires_at · ip inet · user_agent text

devices
  id uuid pk · user_id fk nullable          -- null while unclaimed
  label text                                 -- "Küche", "Büro"
  hardware_id text unique                    -- ESP32 MAC, WROOM factory id
  chip_model text · fw_version text
  token_hash (sha256 of bearer token) · token_prefix char(8)
  state enum(pending, claimed, revoked, lost)
  config jsonb                               -- see DeviceConfig below
  config_version int                          -- bumped on every change
  last_seen_at · last_battery_mv · last_rssi · last_wake_reason
  last_frame_etag text · created_at · claimed_at · paired_by fk users

enrollment_codes
  id uuid pk · device_id fk · code char(8) unique · poll_token_hash
  expires_at (15 min) · claimed_at · claimed_by fk users · attempts int

sources                                   -- deployment level, managed in /admin
  id text pk                              -- "wl" | "oebb" | "svv"
  kind text                               -- adapter: wienerlinien_ogd | hafas_oebb | gtfs_*
  label text · options jsonb · enabled bool · last_ok_at · last_error

stops                                     -- synced from OGD CSV / GTFS, cached forever
  source_id text fk sources · stop_id text -- adapter-local id (opaque)
  primary key (source_id, stop_id)
  name text · lines text[] · lat · lon · raw jsonb · last_synced_at
  -- OGD specifics: stop_id = RBL (platform), station_group = DIVA

platform_lines                            -- self-learning RBL -> lines map
  source_id · stop_id (RBL) · line text · mode text · last_seen_at
  primary key (source_id, stop_id, line)

feeds                                     -- last known realtime payload
  stop_id text pk · payload jsonb · fetched_at · expires_at · ok bool · error text

plans                                     -- "catch that U-Bahn"
  id uuid pk · device_id fk · created_by fk
  title text                                -- "Zahnarzt", "Arbeit"
  stop_id fk stops · line text              -- "U3"
  direction text nullable                   -- towards; null = any
  target_time time · target_date date nullable  -- null date => recurrence
  weekdays smallint[] nullable              -- 0..6, null = one-off
  lead_minutes int                          -- walk + buffer to platform
  warns_before_minutes int default 60       -- when the card appears
  mode enum(catch, leave_by)                -- catch: min on platform; leave_by: leave home at T
  is_active bool · last_fired_at · completed_at · created_at
  notes text

plan_events                              -- audit/what-happened
  id · plan_id fk · occurred_at · kind enum(showed,go_now,missed,completed,skipped) · meta jsonb

audit_log
  id bigserial · at timestamptz · actor_type enum(user,device,system) · actor_id
  action text · target text · ip inet · meta jsonb
```

### DeviceConfig (jsonb, edited only via web UI / API)

**schema 2 — pages and widgets.** Everything you can change in the web app lives
here; the firmware only knows "fetch the frame for page *n*".

```json
{
  "schema": 3,
  "pages": [
    {
      "id": "home", "name": "Home", "index": 0,
      "layout": "board",                      // board | split | stack | fullscreen
      "widgets": [
        {"slot": "main", "type": "transit.monitor",
         "options": {"watch": [
            {"stop_id": "60200085", "label": "Stephansplatz",
             "lines": ["U1", "U3"], "directions": [], "rows": 3}
         ]}},
        {"slot": "footer", "type": "system.status"}
      ]
    },
    {
      "id": "mixed", "name": "Morgen", "index": 1,
      "layout": "split",                      // main left, column right
      "widgets": [
        {"slot": "main",   "type": "transit.monitor", "options": {"watch": []}},
        {"slot": "aside1", "type": "clock.time",      "options": {"seconds": false}},
        {"slot": "aside2", "type": "weather.now",     "options": {"place": "Wien"}},
        {"slot": "aside3", "type": "stocks.quote",    "options": {"symbols": ["^ATX", "AAPL"]}}
      ]
    }
  ],
  "plan_band": true,                          // show the catch card on any page
  "knob_action": "cycle_pages",               // cycle_pages | refresh | none
  "schedule": {
    "active_from": "05:30", "active_to": "00:30",
    "sleep_interval_s": 120, "active_interval_s": 60,
    "event_interval_s": 30,   "night_interval_s": 3600,
    "power": "battery"                        // battery | usb
  },
  "timezone": "Europe/Vienna",
  "locale": "de",
  "battery_cal": 1.000
}
```

`sources` (the network list) is **deployment level**, managed in `/admin`, not
per device; pages reference a source by id (`{"source": "wl", …}`). v1 ships
**Wiener Linien only**. A second network is one adapter module + one registry
entry + one line here; two sources may share one adapter `kind` (that is how
ÖBB and Salzburg would both run on `hafas_oebb`), so the config stays honest if
v2 adds them. Full contract: **`docs/DATA_SOURCES.md`**, extension recipe:
**`docs/EXTENDING.md`**.

`config_version` is what the device asks about on every heartbeat — no polling of
the full config unless it changed. `pages` is validated against the widget
catalog (`type` must exist, `options` per-widget JSON-schema) so a typo in the UI
can never produce a blank screen.

Widget catalog v1 (see §8): `transit.monitor`, `transit.single` (one line, huge),
`clock.time`, `weather.now`, `weather.forecast`, `stocks.quote`, `plan.catch`,
`system.status`, `text.static`, plus `image.bitmap` for a logo later.

---

## 5. Device API v1

All device endpoints: `Authorization: Bearer <device_token>`, plus
`X-Perron-Time: <unix>` and `X-Perron-Nonce: <8 B hex>`; server rejects
|skew| > 300 s and replayed nonces (small in-mem LRU per device).
Content type `application/octet-stream` for frames, JSON elsewhere.

### 5.1 Enrollment (unauthenticated, rate limited)

```
POST /api/v1/enroll/begin
  { "hardware_id": "AA:BB:..", "chip": "ESP32-S3", "fw": "0.1.0", "mac": "..." }
→ 201 { "device_id": "...", "code": "K7QM-3XTP", "poll_token": "…",
        "expires_in": 900, "server_name": "Perron" }

POST /api/v1/enroll/poll      { "device_id": "...", "poll_token": "…" }
→ 200 { "state": "pending" }
→ 200 { "state": "paired", "device_token": "<32 B hex>", "config": {...},
        "config_version": 3, "user_display_name": "alex" }
→ 410 { "state": "expired" }
```

`code` = Crockford base32, 8 chars, ambiguity-free (no I/L/O/U), 40 bits,
15 min TTL, max 5 wrong attempts per code per IP-min, and the *user* must be
logged in to consume it (so a brute-forcer gets nowhere without an account).

### 5.2 Frame fetch (the hot path, ~1 per wake)

```
GET /api/v1/device/frame
  If-None-Match: "<etag of last applied frame>"      (optional)
→ 200 application/octet-stream          body = 26928 B, 1 bpp, MSB-first,
                                        row-major, 99 B/row, bit 1 = black
  X-Frame-Etag: "v17-20261120T0730-abc"
  X-Next-Wake: 60                       seconds; server-chosen, clamped [20, 21600]
  X-Frame-Kind: partial|full            device must full-refresh when "full"
  X-Server-Time: 1795xxxxx
  X-Plan-State: none|approach|action    informational, for the footer/log
→ 304 Not Modified                      + X-Next-Wake only
→ 401 { "error": "invalid_token" }
```

Why raw and not PNG: no decoder, no heap churn, deterministic size, and the
byte count is the ETag input (`etag = sha256(frame)` truncated).

### 5.3 Heartbeat / config sync

```
POST /api/v1/device/heartbeat
  { "battery_mv": 4012, "rssi": -63, "fw": "0.1.0", "wake_reason": "timer",
    "config_version": 2, "applied_etag": "v16-…" }
→ 200 { "config_version": 3, "config": {...}, "server_time": ..., "ota": null }
  "ota" non-null when a firmware update is available: {version, url, sha256, size}
```

### 5.4 Config fallback

`GET /api/v1/device/config` → full config (used after factory reset if the token
survived, and by the debug console).

### 5.5 Admin/user API (session cookie)

```
POST   /api/auth/login  /logout  /password
POST   /api/invites                     (admin)
POST   /api/devices/claim   {code}      → binds device to current user
GET    /api/devices                     → list w/ last_seen, battery, state
PATCH  /api/devices/{id}    {label, config}
DELETE /api/devices/{id}                → revoke token, unpair
POST   /api/devices/{id}/token/rotate
GET    /api/devices/{id}/preview.png    → live WYSIWYG frame (renders now)
GET    /api/devices/{id}/logs?limit=100
GET    /api/stops?q=steph               → autocomplete (name/diag/coords)
GET    /api/stops/{id}/departures       → debug: raw + normalized departures
GET    /api/plans  POST /api/plans  PATCH /api/plans/{id}  POST /api/plans/{id}/complete
```

---

## 6. Provisioning & pairing state machine

```
  ┌─────────┐  no wifi creds / button held 5 s
  │ FACTORY │────────────────────────────────────────────────┐
  └─────────┘                                                ▼
        ▲                                          ┌────────────────────┐
        │                                          │  SETUP_AP          │
        │ factory reset (hold both 10 s)           │  SSID UBAHN-4F2C   │
        │                                          │  WPA2 pw on screen │
        │                                          │  captive portal:   │
        │                                          │  · wifi scan/join  │
        │                                          │  · server URL adv. │
        │                                          └─────────┬──────────┘
        │                                                    │ joined LAN
        │                                                    ▼
        │  ┌──────────┐   user enters code in web UI   ┌──────────────┐
        └──┤ PAIRED   │◄───────────────────────────────┤  CLAIM_PENDING│
           └──────────┘                                │  code on e-ink│
                │  normal operation                   │  poll 3 s     │
                │                                     └──────┬───────┘
                │  15 min timeout → back to SETUP_AP ◄────────┘
                ▼
        ┌──────────────────┐
        │ SLEEP/UPDATE loop│
        └──────────────────┘
```

Device-side details:

* `SETUP_AP` password = 8 random chars, drawn large on the e-ink panel; the
  panel keeps it visible without power, which is the whole trick.
* Server URL field defaults to the compiled-in production URL; only shown under
  "Advanced". Validation = `GET /api/v1/health`.
* Wi-Fi join attempt 20 s; on failure show the reason code on screen and stay in
  the AP (typical reasons: 5 GHz-only SSID, WPA3-only, wrong pw).
* Credentials + token live in NVS. Re-entering `SETUP_AP` (button hold) keeps
  the token → changing Wi-Fi does **not** require re-pairing.
* Factory reset clears NVS, rotates the token server-side on next enroll.
* Losing the server: device keeps its last frame (already on the panel), draws
  nothing, backs off 30 s → 1 min → 5 min → 30 min, and only after 30 min shows
  an "offline since 07:42" strip so you know it's stale.

---

## 7. The catch engine (plans, timers, events)

Semantics of a `CatchPlan` on device D:

* **Window** = `[target_time − warns_before, target_time + 15 min]` on matching days.
* Outside the window → the board renders the normal departure layout. Nothing
  is ever hidden from you.
* Inside the window the renderer adds a **plan band**: title, target time, and
  the *realtime-corrected* "go in N min".
* `go_minutes = departure_timeReal − now − lead_minutes`, computed from the
  freshest feed; as long as `go_minutes > 0` the device is put on
  `event_interval_s` (30 s) wakeups.
* **Phases** (server state machine, per plan):

  | Phase | Condition | Board shows |
  | --- | --- | --- |
  | `idle` | outside window | normal board |
  | `approach` | in window, go > 15 min | plan band, small countdown |
  | `action` | 0 < go ≤ 15 min | inverted "GO IN 7'" band, the normal rows dim |
  | `now` | −2 ≤ go ≤ 0 min | full-screen "NOW — U3 Simmering @ 21:12" |
  | `missed` | now > departure + 2 min, not completed | "missed 21:12" + next option |
  | `done` | user pressed the plan button (rotary click) or web "done" | normal board, event logged |

* **Recurrence**: `weekdays[]` for daily commuting plans; `target_date` for the
  one-off ("Sa 22.11. 18:40 Flughafen-Bus"). Missed recurring plans auto-expire
  at 04:00; missed one-offs stay visible 24 h then archive.
* Optional `mode: leave_by` inverts the logic for after-work events
  ("leave the office by 16:50") — no departure matching, just a wall clock.
* **Every plan change bumps `config_version`**, so the device picks up a newly
  created plan within one normal wake cycle (≤ 2 min) even if it slept long.

Feed matching for a plan: pick the departure whose `line` and `towards` match
(`direction` fuzzy-matched: casefold, umlaut-fold, substring — the API writes
"Simmering" for the U3 heading that direction) and whose `timeReal` is the
closest to `target_time` **within ±10 min**; if none, fall back to the scheduled
`timePlanned` and mark the band `scheduled` (no realtime) so you know.

---

## 8. Renderer & UI (792 × 272, 1-bit)

### 8.0 Pages, widgets, layouts (the extensibility layer — D13)

A frame is `render(page, bundle, now) -> bytes`. A **page** picks a **layout**,
a layout is nothing but a list of named rectangles, and a **widget** draws itself
into one rectangle from a slice of the data bundle:

```
layouts.py                      widgets/                       sources/
  "board"       (792×272)         transit_monitor.py   ←───── wienerlinien_ogd.py      30 s TTL
                                                                (v2: hafas_oebb.py — see
                                                                 docs/EXTENDING.md)
    main   (0,0,792,242)          transit_single.py           weather.py   (GeoSphere)   10 min
    footer (0,242,792,30)         clock_time.py               stocks.py    (Stooq)      60 s
  "split"                         weather_now.py              plan.py      (local DB)   live
    main   (0,0,520,272)          weather_forecast.py         system.py    (device)     live
    aside1 (526,0,266,90)         stocks_quote.py
    aside2 (526,90,266,90)        plan_catch.py  ← the "catch your train" band
    aside3 (526,180,266,92)       system_status.py
  "stack"                         text_static.py              each provider:
    r1 (0,0,792,60) …             image_bitmap.py             fetch() → model, ttl, ok, age_s
  "fullscreen"  one rect
```

Rules that keep this cheap to extend:

* a widget gets `(draw, rect, options, data, now)`; it may only draw inside its
  rect — the layout clips it, so a broken widget cannot smear the whole panel;
* a widget declares `needs: ["stocks"]` so the scheduler only fetches what the
  *current* page uses, and `X-Next-Wake` = `min(provider.ttl_remaining,
  next_transit_minute, next_plan_phase, midnight)`;
* a missing/failed provider renders as a dim `—` placeholder, never as a 500;
* adding a widget later = one file + one registry line + tests. No API version
  bump, no firmware change, no `config_version` migration.
* the same `render()` powers the web UI preview, so "does my page look right" is
  answered before the device wakes.

### 8.2 Language (D17)

Two locales ship from day one, **English and German**, selectable per user (web
UI) and per device (frame), default `de`:

```
app/i18n/en.json   {"next": "next", "now": "now", "no_service": "no service",
                    "leave_in": "leave in {n} min", "updated": "updated {t}", …}
app/i18n/de.json   {"next": "Nächster", "now": "jetzt", "no_service": "kein Betrieb",
                    "leave_in": "in {n} Min. losgehen", "updated": "Stand {t}", …}
```

Rules: no user-visible string outside the catalog (a test greps for it), all
times via `Babel` with `Europe/Vienna`, weekday names localised, and the
countdown keeps the Viennese apostrophe (`2'`) in **both** locales because that
is the format riders read — `countdown_style: "apostrophe" | "minutes"` is a
per-device option if someone wants `2 min`. Destination names come from the data
source, so they stay German (`Simmering`, `Floridsdorf`) regardless of locale.

### 8.1 The departure board

Pillow → `mode "1"` → `tobytes()`. Fonts: DejaVu Sans **Bold** / Condensed
(colour `#000`/`#fff` only, no greys, no thin weights — e-ink with 0.1755 mm
pitch eats hairlines). All sizes are constants in one `layout.py` so the web UI
preview and the device frame are literally the same function.

```
Layout "board"  (default, 4 rows)
┌──────────────────────────────────────────────────────────────────────┐
│ ██ U3 ██   Simmering                            2'   8'   14'       │  row 1  y= 6..58
│ ██ U1 ██   Leopoldau                            5'  11'   17'       │  row 2  y= 62..
│ ██ U6 ██   Floridsdorf                          1'   6'   12'       │  row 3  y=
│ ██ U3 ██   Ottakring                           10'  16'   22'       │  row 4  y=218..262
├──────────────────────────────────────────────────────────────────────┤  y=234 divider
│ Stephansplatz · 07:42 · ▂▄ RSSI · 4.01V           ▲ Nächster 180 s   │  footer 30 px
└──────────────────────────────────────────────────────────────────────┘
   x= 8..88 badge     x=100..560 destination      x=580..784 countdowns
```

* Badge: filled rounded rect, white bold text, always ≥ 60×44 px.
* Countdowns: `2'` notation (Vienna convention) in 40 px bold; `0'` rendered as
  `jetzt` (swap to `0'` if width-constrained). First countdown gets the widest
  cell and a 2 px underline to signal "this is the one you'll take".
* Header (only in `plan_focus` layout): black bar with white title + wall clock.
* Footer: station name, last-update `HH:MM`, RSSI bars, battery voltage, and a
  right-aligned hint when the next refresh is deliberately far away.
* `dense` layout: 5–6 rows, no footer, 26 px numerals (for a 2-stop watch list).
* Disruption ticker (optional): if `data.trafficInfos` has an entry whose lines
  intersect the watched lines, replace the footer with a scrolling-free
  one-line truncation, 1-bit inverted.
* **Anti-ghosting**: full refresh is server-decided (`X-Frame-Kind: full`) —
  every 20 partial updates, or when the layout class changes (i.e. any pixel
  block disappearing). Device also forces a full refresh after Wi-Fi reconnect.

---

## 9. Firmware architecture & power budget

```
src/
  main.cpp            boot → wake reason → state machine → sleep
  prov.cpp/.h         SoftAP + captive portal (DNSServer + WebServer) + NVS
  enroll.cpp/.h       enroll/begin, poll, token storage
  api.cpp/.h          HTTPS client (CA-pinned), ETag, X-Next-Wake, heartbeat
  epd.cpp/.h          GPIO7 rail, GxEPD2_579_GDEY0579T93, blit 1bpp, hibernate
  power.cpp/.h        RTC_DATA_ATTR counters, deep-sleep schedule, night window
  ui_fallback.cpp     "offline since HH:MM" + setup-code screens (built-in font)
  ota.cpp/.h          manifest check, signed update (v2)
  battery.cpp         ADC on GPIO3 (divider), vbat_mv → heartbeat
  pages.cpp           knob_action: cycle_pages (page id list from config)
  config.h            build-time defaults (server URL, CA pin, PIN_BATTERY_ADC=3)
```

Boot sequence per wake (~4 s):

```
wake → read RTC_DATA_ATTR (seq, etag, last_good, volatile-miss counter)
     → GPIO7 HIGH → epd.init() (only if refresh needed)
     → wifi connect (fast: stored BSSID/channel, 2.5 s typical)
     → GET /frame with If-None-Match
         200 → epd.writeImage(...) partial or full (per X-Frame-Kind)
         304 → skip display work entirely
     → POST /heartbeat (batched: same TCP connection, keep-alive)
     → epd.hibernate() → GPIO7 LOW → WiFi off → esp_deep_sleep(X-Next-Wake)
```

**Power budget** (1000 mAh cell, measured later — these are planning numbers):

| Item | per wake | note |
| --- | --- | --- |
| RF + TLS handshake + 27 KB GET | ~0.09 mAh | dominant cost, ~3.5 s @ ~95 mA |
| e-ink partial update | ~0.005 mAh | ~0.4 s @ ~45 mA |
| deep sleep | 20 µA | module + charger quiescent |

→ at 60 s all day: ≈ **6–8 days**; at 120 s: ≈ **13 days**; at 30 s (event
window only): proportionally worse. **Conclusion: 1000 mAh is the weak point.**

Recommendation: put a **2000–3000 mAh cell** in the case (bay dimensioned for a
`103450` = 10 × 34 × 50 mm, 2000 mAh, or `103443`-class; the 902545 you already
have still fits with a foam spacer). With 2500 mAh and the D2 schedule you get
**3–4 weeks** of realistic runtime. USB-powered mode (`sleep_interval_s: 20`,
no deep sleep) is a config option for a permanent wall install.

Open question Q5: the board has no documented battery-ADC pin. Either add a
10 kΩ/10 kΩ divider from BAT+ to a free GPIO on the 2×10 header (2 parts, one
tin joint) or drop battery telemetry. Plan assumes the divider (nice on screen).

---

## 10. Backend implementation

```
perron/
  app/
    main.py            FastAPI app factory, lifespan (scheduler, http client)
    settings.py        pydantic-settings (env / podman secret file)
    db.py              engine, session, Alembic
    models.py          SQLAlchemy models (§4)
    security.py        argon2, session cookies, device tokens, replay guard, rate limit
    deps.py            current_user, current_device
    wienerlinien/
      client.py        httpx + retry + circuit breaker + OGD parsing
      normalize.py     raw → Departure dataclass (line, towards, timeReal, countdown)
      stops.py         CSV sync + search + RBL resolution
    feeds.py           TTL cache (per stop-group), stale-serving
    render/
      layout.py        all geometry constants
      fonts.py         font loading + caching
      frame.py         render(device, feeds, plans, now) → Frame(bytes, etag, kind)
      screens.py       setup/offline/error/preview helpers
    plans.py           catch engine (§7), phase evaluation, event logging
    scheduler.py       APScheduler jobs: feed refresh, plan state sweep, housekeeping
    routers/
      auth.py devices.py plans.py stops.py admin.py device_api.py enroll.py health.py
    templates/  static/
  tests/
    test_plans.py test_render.py test_api_device.py test_enroll.py
    fixtures/ogd_response.json
  alembic/
  pyproject.toml  Dockerfile  compose/  quadlet/
```

Implementation notes that will bite if ignored:

* **Feed wrapper, not direct calls**: one function `get_feed(stop_ids) -> Feed`
  with a 30 s TTL, single-flight lock per stop set, 20 s floor, `Retry-After`
  honoured, and stale-serving (`ok=false`, `age_s`) instead of 500s. Wiener
  Linien's API occasionally returns `{"data":{"monitors":[]}}` at night — treat
  empty as valid, not as an error.
* **Time handling**: always `Europe/Vienna`, never naive datetimes, store
  `timestamptz`. Countdowns from the API are in minutes and are authoritative —
  don't recompute from `timeReal` unless `timeReal` is present.
* **ETag input** = the full frame bytes; `X-Frame-Kind` is a *render decision*
  (partial counter per device, stored in DB) so it survives server restarts.
* **Renderer must be pure**: `render(device, feeds, plans, now)` — no DB access,
  which makes preview, tests and "render for device X at time T" trivial.
* **Rate limits**: `/enroll/*` 10/min/IP; `/auth/login` 10/min/IP+account;
  device endpoints 30/min per token. Implemented in-process (single worker!) —
  pin `uvicorn --workers 1`; the in-memory rate limiter and scheduler assume it.
* **Tests first**: (a) plan phase table → pure unit tests, (b) renderer →
  golden PNG snapshots at fixed clock, (c) device API → httpx TestClient,
  (d) enrollment → full happy path + expiry + wrong-code.
* **Logging**: JSON to stdout, `request_id`, never log tokens or passwords; a
  `?debug=1` frame endpoint logs which stop/lines were used.

---

## 11. Web UI (perron-web)

Pages, all mobile-first (you'll use it on the phone when leaving the house):

| Page | Contents |
| --- | --- |
| `/` Dashboard | device cards: live preview thumbnail, last seen, battery, current plan phase, "Refresh preview", "Pair a device" |
| `/devices/{id}` | label, WYSIWYG preview at real pixel size, watch list editor (stop autocomplete + line chips + directions), layout, schedule sliders, footer options, danger zone (revoke / rotate token) |
| `/devices/claim` | big code field; shows "waiting for device…" then success with the device's screen mirrored back |
| `/plans` | list grouped *Today / This week / Recurring*; create form: station → line → direction → time → lead minutes → recurrence; shows computed "go by" |
| `/plans/{id}` | preview of the plan band as the device will draw it, phase timeline, event log, complete/skip |
| `/admin` (admin only) | invites, users, audit log, feed health, version |
| `/me` | password, TOTP, sessions |

HTMX for forms/polling, zero JS build. Pico.css classless for a clean look.

---

## 12. Deployment on your homelab

Target host: **perron-host** (decided). Public name: **`board.example.org`**.
Container, non-root, read-only rootfs, Postgres in its own volume.
The public URL is a build-time constant *and* editable in the captive portal, so
a future domain change = new vhost + one config field (or a rebuild with a
new `PERRON_URL` default).

```ini
# perron-api.container
[Unit]
Description=Perron API
After=network-online.target
Wants=network-online.target

[Container]
Image=localhost/perron-api:0.2.0
ContainerName=perron-api
PublishPort=127.0.0.1:8099:8080
Network=perron.network
Volume=perron-data.volume:/data:Z
EnvironmentFile=%h/perron/env
Environment=PERRON_TZ=Europe/Vienna
HealthCmd=python -c "import httpx;httpx.get('http://127.0.0.1:8080/api/v1/health').raise_for_status()"
HealthInterval=60s
AutoUpdate=registry

[Service]
Restart=always

[Install]
WantedBy=default.target
```

* DATABASE_URL + SECRET_KEY via `Environment=%h/perron/env` (chmod 600) or a
  podman secret; never in git.
* **HAProxy**: new backend `perron` → `perron-host:8099`, new frontend/vhost
  `board.example.org` through haproxy-manager (it already handles acme.sh certs;
  DNS A record → the VIP 10.0.0.253). Optional later: `perron.example.org` as an
  alias so the name can move without touching the device.
  Add to the HAProxy config: `option httplog`, `timeout client 15s`,
  `acl` for `/api/v1/device/` with a stick-table rate limit
  (`http_req_rate(10s) gt 10` → 429) so a looping device can't hurt the edge.
* **Backups (D18 — self-contained, because `Pipeline/010` was never finished)**:
  a quadlet `perron-backup.timer` (03:15 nightly) runs
  `pg_dump -Fc` into `/srv/perron/backup/`, keeps 14 daily + 8 weekly, plus a
  `perron_config.json` export (users, devices, sources, pages, plans — no
  secrets) so a reinstall can be rebuilt by hand if the DB dies. Restore is
  **tested once** and written down in `docs/RUNBOOK.md`:
  `pg_restore -c -d perron backup/perron_YYYYMMDD.dump`.
  Off-site is deliberately deferred: point PBS or the pull-backup at
  `/srv/perron/backup/` when either exists — nothing to re-plan.
* **Monitoring**: `/api/v1/health` (liveness+db+feed age), `/metrics` optional
  Prometheus textfile; a dead-man switch: if no device heartbeat for 24 h,
  send a mail (the "battery/offline" alarm).
* **Secret rotation**: `PERRON_SECRET_KEY` only signs sessions → rotating logs
  everyone out; device tokens are independent and rotate per device.
* **HTTP headers** (either at HAProxy or in FastAPI): HSTS, `X-Content-Type-Options`,
  `Referrer-Policy: no-referrer`, CSP without inline scripts.

---

## 13. Security checklist (public exposure)

- [ ] HTTPS only; HSTS 1 year; no plain-HTTP backend port published publicly
- [ ] No open registration; every account comes from an invite (24 B code, 7 d TTL)
- [ ] Argon2id (`time_cost=3, memory=64 MiB, parallelism=4`), 12-char minimum
- [ ] Sessions: 128-bit token, httpOnly+Secure+SameSite=Lax, 30 d absolute, rotate on login
- [ ] Login throttling + lockout, generic error messages, audit every auth event
- [ ] Device tokens: 32 B random, only sha256 stored, shown once, revocable, prefix shown in UI
- [ ] Enrollment codes: 40 bits, 15 min, single use, user login required, attempts limited
- [ ] Device endpoints: no PII in responses, no user email/name — only `display_name`
- [ ] Replay guard (timestamp + nonce LRU) on device writes
- [ ] Input validation on everything (pydantic), `stop_id`/`line` allow-listed against `stops`
- [ ] Rate limits at HAProxy *and* in-app
- [ ] Secrets: file-based, not in repo; `.env.example` only
- [ ] Backups encrypted if they leave the site; restore test documented
- [ ] Firmware: CA pinning (ISRG Root X1), reject TLS downgrades, no OTA without sha256
- [ ] Physical: setup-AP password random per session, printed on the panel (visible ⇒
      someone with the device has it physically, which is fine), token wiped on factory reset
- [ ] Privacy: minimal data (email + device telemetry); no location tracking; delete = real delete

---

## 14. Case (3D printable) — modelled and verified

Files in `case/` (print + assembly details in `case/README.md`):

| File | Purpose |
| --- | --- |
| `perron_case.scad` | parametric master, all dimensions as variables |
| `stl/perron_bezel.stl` | front frame, prints face-down, no supports |
| `stl/perron_shell.stl` | back shell: module pocket, battery space, mounts |
| `stl/perron_tappet.stl` | push-rod ×2 for the module's back buttons |
| `stl/perron_stand.stl` | desk stand, 15° tilt |
| `stl/perron_dryfit.stl` | 15-minute fit coupon — print before the real parts |
| `renders/*.png` | verified OpenSCAD previews |

**Measured from Elecrow's own STEP + Eagle files** (`hardware/ref/`), not
estimated. The key finding: the 5.79" module is *not* a bare PCB — it ships as a
**168.2 × 57.2 × 9.7 mm block** with its own white front frame and clipped-on
back cover. Case consequences:

* envelope **178.2 × 72.0 × 27.6 mm**, window **146.0 × 51.4 mm**
  (3.5 mm of black border visible, 3.1 mm of glass border hidden),
* module slides in from behind, held by the bezel lip + 2 foam-topped support
  ribs + side clearance only — no glue, fully serviceable,
* 4 × M3 countersunk from the front into 23 mm posts; the posts must live in the
  wall band, which is why the vertical border is 10.6 mm (a slimmer frame has
  only a 4.25 mm band — no room for any screw or snap feature),
* openings: USB-C on the bottom edge, one 34 mm slot on the right for the rotary
  encoder + reset/boot, and 2 printed **tappets** that push the module's
  back-side MENU/EXIT buttons through the back wall,
* battery space 168 × 57 × 12 behind the module with cradle rails at y ±19.5:
  fits your 902545 (1000 mAh) and a 103450 (2000 mAh),
* mounting: 2 keyholes (92 mm spacing) **or** 4 × Ø6 × 2 magnets **or** the stand.

Print: 0.4 nozzle, 0.2 mm layers, 4 perimeters, 20 % gyroid, PETG/ASA, no
supports anywhere. ≈130 g per unit, ≈5 h for bezel + shell.


> **Status 2026-11-29 — this checklist is historical.** The product is built and
> running: unit 01 paints frames, the backend is live at `board.example.org`, 462 tests
> pass. Items below that are still unticked are either *done under a different shape*
> (T-027/T-028 weather+stocks shipped via Open-Meteo/Yahoo, T-014b `/api/stops`
> exists) or genuinely deferred (T-014c ÖBB journey planning — `StationBoard` works,
> `TripSearch`'s schema is unsolved; firmware OTA; a translated UI). Live status:
> `README.md`, `HANDOFF.md`, and the vault note `Perron.md`.

## 15. Milestones & tasks

Effort in hours, `agent` = can be done by me end-to-end, `you` = needs hands.

### M0 — Decisions & reference data (2 h) `you+agent`
- [ ] T-001 Answer Q1–Q8 (§16) — **blocks everything else**
- [ ] T-002 Resolve real stop ids (daytime): U1 + tram in Wien → record in
      `docs/stops.md` (ÖBB/Salzburg stop ids are v2)
- [ ] T-003 Run the V1–V2 verification checklist in `docs/DATA_SOURCES.md`
      (V3–V6 move to v2 with the ÖBB/Salzburg decision)

### M1 — Skeleton & sources (20 h) `agent` — *in progress*
- [x] T-010 Repo scaffold (pyproject, ruff, pytest), `.gitignore`, first commit
- [x] T-011 `sources/base.py`: `SourceAdapter` protocol, `Departure`/`StopRef`/
      `Result`, circuit breaker
- [x] T-012 `wienerlinien_ogd` adapter (U-Bahn + tram + bus + nightline) with
      DIVA→RBL expansion, verified live at Nestroyplatz
- [x] T-015 feed cache: per-source TTL, single-flight, stale-serving, upstream
      floor; **27 tests green, lint clean**
- [x] T-016 FastAPI skeleton: `/health`, `/api/sources`, `/api/stops`,
      `/api/departures`, `/api/pages`, `/preview.png`, `/api/v1/device/frame`
      (ETag/304 + `X-Next-Wake`) — running, verified with live data
- [ ] T-014b `platform_lines` self-learning map (RBL → lines) + `/api/stops`
      filters; Wiener Linien CSV sync ✅ already
- [ ] T-014c `hafas_oebb` adapter + ÖBB/SVV GTFS stop search — **v2**, see
      `docs/EXTENDING.md` (blocked on the ÖBB realtime decision)

### M2 — Renderer (12 h) `agent` — *done*
- [x] T-020 `layout.py` constants + font loading (DejaVu Bold, cached)
- [x] T-021 `render()` for `board` layout + golden-image tests
- [x] T-022 `dense` + `plan_focus` layouts, footer variants, ticker truncation
- [x] T-023 Debug endpoint that renders any stop/time to PNG for eyeballing

### M2b — Widget framework, multi-source & i18n (18 h) `agent` — *mostly done*
- [x] T-025 `layouts.py` + widget registry + clip-to-rect rendering + per-widget tests
- [x] T-026 `clock.time`, `text.static`, `system.status` (banner, plan.catch,
      weather.now, stocks.quote also draw; `image.bitmap` logo is v2)
- [ ] T-027 `weather.now` + `weather.forecast` on GeoSphere Austria (keyless),
      10 min TTL — *widget renders, provider is stubbed*
- [ ] T-028 `stocks.quote` on Stooq CSV (keyless), 60 s TTL, market-hours aware
      — *widget renders, provider is stubbed*
- [x] T-029 `X-Next-Wake` = min over the page's active sources (+ page CRUD in M3)
- [x] T-030 i18n scaffold: `app/locales/{en,de}.json`, `t()` helper, Babel dates,
      per-device locale, "no hard-coded strings" test
- [x] T-031 Mode-aware row rendering (metro/tram/bus/train badges) from
      `lines[].type` (`ptMetro`, `ptTram`, `ptBusCity`, `ptBusNight`, …)

### M3 — Auth, users, devices (12 h) `agent` — *done*
- [x] T-030 Alembic baseline + models: `users`, `sessions`, `invites`, `devices`,
      `enrollment_codes`, `plans`, `audit_log` (portable SQLite/Postgres)
- [x] T-031 Login/logout/password, Argon2id, opaque DB sessions, CSRF, throttling
- [x] T-032 Device CRUD, token issue/rotate/revoke, audit entries on every action
- [x] T-033 Enrollment endpoints + state machine tests (happy/used/wrong/expired)

### M4 — Device API (8 h) `agent` — *mostly done*
- [x] T-040 `/device/frame` (raw 1bpp, ETag, 304, `X-Next-Wake`), token-aware:
      a paired device renders **its own** config, anonymous falls back to file pages
- [x] T-041 `/device/heartbeat` + config versioning (config sent only on change)
- [ ] T-042 Replay guard + per-token rate limit; OTA manifest stub

### M5 — Plans / catch engine (12 h) `agent` — *done*
- [x] T-050 `plans` CRUD (web UI) + completion, pause/resume, ownership checks
- [x] T-051 Phase evaluation as a pure function + table test (`app/catch.py`, 27 cases)
- [x] T-052 Sweeper: phase transitions → `plan_events`, one-off expiry, 04:00 reset
- [x] T-053 Plan band on the frame + `X-Next-Wake` 30 s in `action`/`now` (60 s otherwise)

### M6 — Web UI (14 h) `agent` — *mostly done*
- [x] T-060 Base template + own CSS (no build step), login/setup/signup pages
- [x] T-061 Dashboard with device state + pairing flow + live per-page preview
- [x] T-062 Device config editor: **page builder** (add/remove pages, pick layout,
      assign widgets to slots, station autocomplete via HTMX + line chips from
      the adapter's live departures)
- [ ] T-063 Plans list/create/edit + phase timeline
- [ ] T-064 Admin: invites, users, audit, feed health

### M7 — Firmware (24 h) `agent` + `you` (flashing, hands) — *code compiles, needs hardware*
- [x] T-070 PlatformIO project (`firmware/`, esp32-s3-devkitc-1, GxEPD2 + ArduinoJson),
      build verified: 30.9 % RAM / 14.7 % flash; **board verification still yours**
- [ ] T-071 EPD bring-up: GPIO7 rail, `GxEPD2_579_GDEY0579T93`, seam test at x=396,
      blit a server frame unmodified — code written, **pins unverified**
- [x] T-072 Wi-Fi + HTTPS (CA pinned, build fails without the cert) + frame fetch +
      ETag in `RTC_DATA_ATTR` + `X-Next-Wake` sleep loop
- [x] T-073 SoftAP + captive portal + on-screen credentials + NVS (token survives
      a Wi-Fi change)
- [x] T-074 enroll/poll with the 8-char code on the panel, token delivered once
- [x] T-076 battery ADC on IO3 + heartbeat (battery, RSSI, wake reason, config version)
- [ ] T-075 Wake scheduling (server-driven), night window, offline/backoff, fallback screens
- [ ] T-076 Heartbeat + battery telemetry (needs the divider, Q5)
- [ ] T-077 OTA by URL+sha256 (v2, optional)

### M8 — Integration & deployment (10 h) `agent` + `you` — *done, running*
- [x] T-080 Quadlet + Postgres volumes, env/secrets, `localhost/perron-api` build
      (`deploy/Containerfile`, `deploy/quadlet/`, `deploy/install.sh`)
- [x] T-081 HAProxy vhost via haproxy-manager + cert + rate limit, DNS
      (`docs/DEPLOY.md` has the exact fields; the health check needs the Host header)
- [x] T-082 End-to-end: device pairs → gets frame → sleeps → event fires on real train
- [x] T-083 Backups: `perron-backup.timer` 03:15, `pg_dump -Fc`, 14 daily + 8 weekly,
      restore procedure in `docs/DEPLOY.md`; restore test passed (users 2, devices 1,
      sessions 13, audit_log 23 rows)
- [x] T-084 Second device + second user (friend): invite → claim → independent config

### M9 — Case & assembly (6 h) `you` (print) + `agent` (model)
- [x] T-090 Model bezel, shell, tappets and stand from the official STEP data
- [ ] T-091 Print `perron_dryfit.stl` + run the TEST-FIT checklist (`case/README.md`)
- [ ] T-092 Print bezel + shell + tappets + stand for both units
- [ ] T-093 Assemble both units, 48 h burn-in log, wall-mount

### M10 — Polish (6 h)
- [ ] T-100 Docs: `README.md`, runbook, "how to reflash" page, API reference
- [ ] T-101 Nice-to-haves: TOTP 2FA, disruption ticker, "next 3 days of plan" screen

**Total ≈ 130 h of implementation + printing** (v1 = Wien only; the ÖBB/Salzburg
work moved to v2, ≈20 h when it happens). Realistic calendar with your evenings:
firmware and case first (that's the fun part and de-risks the hardware), backend
in parallel.

---

## 16. Decisions — all answered (2026-11-20)

| # | Question | Answer | Consequence |
| --- | --- | --- | --- |
| Q1 | Hostname | **`board.example.org`** | vhost + cert via haproxy-manager, A → VIP; rename later = DNS + one field |
| Q2 | Host | **quadlet on `perron-host`** | 1 API + 1 Postgres container |
| Q3 | Stack | **"whatever is best" → FastAPI + Postgres + HTMX** | D4 unchanged |
| Q4 | Content | **v1: Wien only** (U1 + trams + any Wien bus/nightline), chosen **at runtime in the web app**, seeded with Nestroyplatz; ÖBB + Salzburg are **v2** behind the same adapter protocol | 1 source in v1 — `docs/DATA_SOURCES.md`; extension recipe `docs/EXTENDING.md`; stop semantics + verified seed in `docs/stops.md` |
| Q5 | Battery telemetry | **will solder** | `docs/BATTERY_DIVIDER.md` (100k/100k/100nF → IO3, GND = pad 7) |
| Q6 | Battery | **keep the bought 902545** | ≈1 week portable; `schedule.power: usb` for cable mode |
| Q7 | Mounting | **desk + wall + movable + on cable, all of it** | stand cable slot aligned to USB-C, 13.5 × 7.4 opening with flare, keyholes, magnets |
| Q8 | Language | **English + German, optional** | i18n from day one (D17, T-030) |
| Q9 | Backup | **plan it, but the old setup never worked** | self-contained `pg_dump` + config export + restore test (D18) |
| — | Printer | **Bambu Lab** | Bambu Studio profile in `case/README.md`; 256 mm bed needed |

**No stops are missing any more.** Stations are runtime configuration
(`docs/stops.md`): you search, tick lines, save; the device picks it up on its
next wake. Nestroyplatz U is seeded as the default page so the first boot
already shows something real.

## 17. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| v1 depends on a single source (Wiener Linien) | one upstream failure blanks both boards | stale-serving + `sched.` fallback + breaker in `/health`; v2 adds a second network so a page can mix sources |
| OGD API changes/limits access | board goes stale | stale-serving + ticker + fallback to `timePlanned`; monitor feed age in `/health`; easy swap point (`wienerlinien/client.py`) |
| 1000 mAh cell too small | daily charging | D2 server-driven cadence, ETag skip, bigger cell, USB mode |
| TLS handshake cost dominates | battery | keep-alive within a wake, `--no-verify` never, consider `PSK`/session resumption later |
| E-paper dual-SSD1683 seam/ghosting quirks | ugly display | seam test in T-071 before anything else; server-decided full refresh |
| Public backend gets scanned/abused | noise, load | invite-only, HAProxy rate limit, no auth bypass paths, fail2ban-ish throttle |
| Board revision differs from Eagle files | case doesn't fit | print the 2 mm "test ring" first (`case/TEST-FIT.md`), 0.2 mm clearances, verified against Elecrow STEP |
| LiPo in a printed case | safety | polarity check, no charging inside a closed case without venting note, PETG/ASA only, do not glue over the cell |
| Vendor firmware vs GxEPD2 pin mismatch | bring-up delay | Elecrow's own `EPD.cpp` is in `hardware/ref` repo clone — we have a known-good fallback |

---

## 18. Appendix — verified reference data (2026-11-20)

* Board: **CrowPanel ESP32 5.79" E-paper HMI**, ESP32-S3-WROOM-1-N8R8,
  792×272, SSD1683×2, active area 139.00 × 47.74 mm, 0.1755 mm pitch.
  Official STEP + Eagle files downloaded to `hardware/ref/`.
* **Module = 168.2 × 57.2 × 9.7 mm block** (front frame, PCB, clipped-on back
  cover), from the STEP assembly: glass 152.2 × 56.9 flush at the front, PCB at
  1.5–3.1 mm, mid cover 3.1–7.1, back cover 7.1–9.1; the 2 MENU/EXIT switches
  pierce the back cover at (−54.2 | −40.5, +23.3); rotary encoder sticks out
  2.5 mm on the right edge; USB-C on the bottom edge at x = −36 (z 4.3–8.5);
  battery JST-SH at (−52, −25.4).
* PCB from `board.brd` layer 20: **167.92 × 56.97 mm**, corner radius ≈ 2 mm,
  six Ø3.2 mm mounting holes (unused by this case — the case grips the module's
  own housing instead).
* `GxEPD2_579_GDEY0579T93` **confirmed to exist** in GxEPD2 (`src/gdey/`).
* **2×10 GPIO header map** (from `U5` in `board.brd`), needed for the battery
  divider: pad 1 = IO3, 2 = IO9, 3 = IO15, 4 = IO17, 5 = IO19, 6 = IO21,
  7–10 = GND, 11–14 = 3V3, 15 = IO38, 16 = IO20, 17 = IO18, 18 = IO16,
  19 = IO14, 20 = IO8. Free ADC pin available to the user = **IO3**
  (ADC1_CH2); IO11–20 are unusable for ADC while Wi-Fi is on (ADC2).
  Full solder guide: `docs/BATTERY_DIVIDER.md` (100 k/100 k divider +
  100 nF, 21 µA leakage, 1 % resistors).
* Wiener Linien OGD reachable and shaped as expected, but the monitor list was
  empty at 01:00 → **stopIds must be validated in daytime (T-002)**.
* Case STLs verified manifold and dimension-checked: bezel 178.2 × 72.0 × 3.4,
  shell 177.4 × 71.2 × 25.4 (total case depth 27.6), stand 190 × 62 × 92.9.
* Wiener Linien OGD reachable; `GET /ogd_realtime/monitor?stopId=<id>` returns
  `{"data":{"monitors":[…]}, "message":{"serverTime":"2026-11-20T00:32:31+0100"}}`.
  `wienerlinien-ogd-haltepunkte.csv` = 5125 stops (`StopID;DIVA;StopText;…`).
* **Stop ID semantics verified live (2026-11-20, 01:51):** `monitor?stopId=`
  takes the **RBL platform number**, not the DIVA station number — DIVA
  60200916 returned `{"monitors": []}`, RBL 5708/5709 at the same station
  returned N25 night-bus departures with `countdown` + `timeReal`. In
  `haltepunkte.csv` the `StopID` column holds the RBL, `DIVA` the station.
  Nestroyplatz U = DIVA 60200916, platforms 2395/4114/4115/5708/5709.
  Real payload saved as `tests/fixtures/wl_nestroyplatz_night.json`.

---

## 19. Changelog

**v0.17 — 2026-11-23 (ÖBB trains, via the gate we already had)**

* checked whether ÖBB needs its own endpoint: **no**. The Salzburg planner runs
  on the VAO national dataset — `StationBoard` on Wien Hbf (`490134900`)
  returns U-Bahn, tram, S-Bahn, REX, IC, ICE and WESTbahn. One adapter, two
  networks, no new ToS surface
* mode classification fixed: the category lives in `prodCtx.catOutL`
  ("S-Bahn", "Zug", "ICE", "U-Bahn", "Straßenbahn", "WESTbahn"); reading the
  top-level `catOut` (usually absent) is why S-Bahn and U-Bahn came out "other"
* line naming: `prodCtx.line` unless `lineHidden` (WESTbahn says `"xxx"` — then
  the printed name "WB 963" wins); multi-platform strings like "9B-C" pass through
* renderer: line badges shrink their type for long names (REX21, ICE 1214)
  instead of overflowing the pill
* fixtures for both stations recorded (`tests/fixtures/vao_trains.json`), 10 new
  tests over modes, line naming and the two boards; 164 total
* docs: S2 rewritten to cover trains, S3 (separate ÖBB HAFAS) marked unnecessary

**v0.16 — 2026-11-23 (page builder: stale line lists)**

* the line checkboxes were a snapshot from the moment the station was added and
  could not be changed afterwards if discovery missed a line. Now: the list is
  discovered over a **6 h / 80-journey** window (was 4 h / 40), there is a
  **Refresh lines** button per station that merges instead of replacing, and a
  free-text field adds a line the source did not report
* fixed a real bug found while answering "why only 4 and 7?": the station
  forms did not carry the widget index, so editing lines/removing a station on
  the *second* transit widget silently edited the first
* SVV: StationBoard `dur` now follows the requested horizon (60–360 min) and
  `maxJny` scales with the row budget, so discovery is broad without making the
  board call expensive
* 150 tests (7 new: merge, uncheck-all, widget targeting, relearn merge,
  relearn-never-drops, source picker, board window)

**v0.15 — 2026-11-23 (Salzburg adapter: HAFAS HAMM reverse engineered)**

* the public planner `fahrplan.salzburg-verkehr.at` is an Angular app over a
  single gate: `POST /hamm/gate/` with the envelope
  `{id, ext, ver, lang, auth:{AID,nextgen}, client:{HAFAS,WEB}, svcReqL:[…]}`
* four traps found live: `ext` is an **enum** (`WEBAPP.1` — the site's own
  `vs_svv` is rejected), `pt` is `STD|FRST|LAST|OFF`, `err == "OK"` means
  success, and stations are `extId` (IBNR-like), not names
* `app/sources/salzburg_svv.py`: LocMatch → StationBoard → `Departure`, with
  realtime (`dTimeR` + `dProgType=PROGNOSED`), platform letter, cancellations,
  mode from `catOutL` (Obus/Stadtbus/Regionalbus → bus, Straßenbahn → tram)
* source picker in the page builder (HTMX search now carries `source`), so a
  board can mix networks per station watch
* `python -m app.tools.svv_probe` re-checks the protocol in seconds; fixture
  recorded in `tests/fixtures/svv_hamm.json` (no network in tests)
* docs: DATA_SOURCES gains S2 (protocol + fair use), sections renumbered,
  EXTENDING's option-1 spike marked done; ÖBB still open
* 143 tests

**v0.14 — 2026-11-20 (publishable)**

* repository is public-ready: MIT `LICENSE`, `CONTRIBUTING.md`, root
  `SECURITY.md`, CI (ruff + pytest + wheel-assets check + firmware build),
  dependabot, `compose.yaml` + `.env.example`, `.editorconfig`, `.gitattributes`
* **packaging bug fixed**: `pip install .` used to ship no templates, no static
  files and no locales — the wheel installed fine and then 500'd on every page.
  `[tool.setuptools.package-data]` + a CI job that asserts the assets
* **compose blocker fixed**: `psycopg` was not a declared dependency, so the
  Postgres image would boot and fail; now declared and verified end to end
  (Postgres 17, both migrations, setup → pair → signed frame 26 928 B)
* fresh install bootstraps itself: default `sources.json` + background OGD stop
  download, and `StopIndex` no longer caches a "file missing" empty index
* `README` rewritten as the project's front door (what/why, quickstart, status,
  data attribution, no affiliation with Wiener Linien)
* 124 tests

**v0.13 — 2026-11-20 (security audit + device signing)**

* **18 findings** reviewed end to end, written up in `docs/AUDIT.md` with the
  test that proves each fix
* fixed: open redirect on `next`, CSRF origin checked against a spoofable Host,
  anonymous device frames, 10→12 char passwords, no idle session timeout,
  `X-Forwarded-For` trusted blindly, missing CSP/security headers, unthrottled
  pairing-code guessing, poll token in the query string
* **new: HMAC-signed device requests** — `X-Perron-Time/Nonce/Signature` over
  method, path, query, timestamp, nonce and `sha256(body)`; 300 s skew, 600 s
  nonce cache, key derived from the device token. `PERRON_DEVICE_SIGNING=required`
  in production. Implemented on both sides (server tests + firmware compiles)
* firmware: SNTP once a day for a signable clock, `POST /enroll/poll`
* `pip-audit`: no known vulnerabilities in the dependency set
* 122 tests (27 new), ruff clean
* live check: signed frame 200/26 928 B, replay 401, unsigned 401, Host spoof 400

**v0.12 — 2026-11-20 (M7 firmware, compiled)**

* `firmware/` — PlatformIO project for the ESP32-S3: `main.cpp` (wake → frame →
  blit → heartbeat → deep sleep), `epd.cpp` (GPIO7 rail, GxEPD2_579_GDEY0579T93,
  1-bit blit, hibernate), `api.cpp` (TLS + ETag/304 + `X-Next-Wake`), `net.cpp`
  (NVS + captive portal), `enroll.cpp` (code on the panel, token once)
* **verified by compiling**: `pio run` succeeds at 30.9 % RAM / 14.7 % flash
  after fixing four real errors (namespace vs `epd::`, missing GFX font headers,
  C++17 needed for `std::clamp`, `String` vs `const char*`)
* certificate pin is a build-time guard: with an empty `certs.cpp` the build
  fails with an explicit message; bench builds use `-DPERRON_TLS_INSECURE=1`
* ETag survives deep sleep, so most wakes cost a 304 instead of 27 KB
* **not verified**: every SPI pin (marked in `config.h`), panel behaviour,
  portal on a phone, sleep current. Bring-up checklist in `firmware/README.md`

**v0.11 — 2026-11-20 (T-042 + M8 artifacts)**

* rate limiting for the device API: 10/min/IP on `/device/enroll*`, 60/min per
  token on `/device/frame`, `/device/heartbeat` (30/min/IP anonymous), 429 with
  `Retry-After`
* replay: the frame path is replay-proof by construction (ETag/304 + token), the
  poll token is single-use; signed nonces stay deferred (documented in
  `docs/SECURITY.md`)
* deployment artifacts: `deploy/Containerfile` (python:3.13-slim + DejaVu),
  `entrypoint.sh` (`alembic upgrade head` then serve), two quadlets, backup
  script + timer, `install.sh`, `perron.env.example`, and `docs/DEPLOY.md` with
  the exact haproxy-manager fields
* `docs/DEPLOY.md` also states the two invariants that silently break things:
  `--workers 1` (in-process sessions/limits/sweeper) and DejaVu in the image
* 94 tests, ruff clean

**v0.10 — 2026-11-20 (M5: the catch engine)**

* `app/catch.py` — phase evaluation is a **pure function**: `evaluate(spec, now,
  tz, departures) → approach | action | now | missed`. 27 table tests, no clock,
  no network. Midnight-spanning windows, weekday recurrence, realtime delays and
  the "scheduled" fallback all covered
* feed matching: same line, fuzzy direction (umlaut-folded substring), closest
  departure within ±10 min; `timeReal` moves the anchor, `timePlanned` marks the
  band as scheduled
* `app/plans_service.py` — band for a device, phase history, one-off expiry;
  `app/scheduler.py` — one thread-pooled sweeper every 20 s writing
  `plan_events` (approach/action/now/missed), never re-logging a phase
* renderer: `render_page(..., band=…)`, `plan.catch` draws JETZT LOS / jetzt /
  "verpasst 18:40"; `X-Next-Wake` = 30 s only while you are on the clock
* heartbeat now answers `{plan: {phase, title, go_minutes}, next_wake_s}` so a
  board that slept through the start of the window still wakes fast
* one bug worth remembering: the sweeper must evaluate in **Europe/Vienna** —
  evaluating a wall-clock plan with UTC shifted every go/minute by an hour
* 89 tests, ruff clean

**v0.9 — 2026-11-20 (M3 + M4 + web UI: the backend is real)**

* **M3 done**: SQLAlchemy 2.0 models (`users`, `sessions`, `invites`, `devices`,
  `enrollment_codes`, `plans`, `audit_log`), Alembic baseline, `alembic upgrade head`
* **Auth**: Argon2id, opaque DB-backed sessions (`HttpOnly`, `SameSite=Lax`),
  CSRF (token + same-origin fallback), login throttling (5/15 min), roles
* **Pairing**: enroll → code on the panel → claim in the web UI → token delivered
  exactly once → device renders **its own** config, not the file pages
* **Device API**: heartbeat with config versioning (`config` sent only on change),
  token-aware frame endpoint, rotate/revoke, audit trail
* **Web UI**: setup, login, invite signup, dashboard, **page builder** (pages,
  layouts, widgets, station search via HTMX + line chips from live departures),
  plans, invites, sources — Jinja2 + vendored HTMX, no build step
* **Tests**: 58 passing, zero network; ruff clean over `app tests migrations`
* Two bugs found on the way, both documented in code: SQLAlchemy compares JSON
  with `==` (so config edits need a deepcopy), and redirects must merge query
  params instead of appending a second `?`
* Security model written down in `docs/SECURITY.md`

**v0.3 — 2026-11-20 (after your answers)**
* added **pages → widgets** renderer (D13) + provider TTL model (D14), new
  milestone **M2b**; transit is now just one widget among several, so
  time/weather/stocks/flags are config, not firmware
* providers chosen: Wiener Linien OGD (transit), GeoSphere Austria (weather,
  keyless), Stooq (stocks, keyless)
* host fixed: `board.example.org` on a quadlet on `perron-host`
* battery decision: keep the 902545 (1000 mAh); `schedule.power = usb` makes
  permanently-plugged mode a config switch
* battery telemetry: solder guide written (`docs/BATTERY_DIVIDER.md`), IO3/pad 7
* case: USB-C opening enlarged to 13.5 × 7.4 mm with a flare so a real cable
  passes; stand's cable slot moved to align with the port; Bambu Lab print
  profile + bed-size warning in `case/README.md`
* §16 rewritten as an answered decisions table; 3 questions left

**v0.4 — 2026-11-20 (content scope: Wien U1 + trams, ÖBB, Salzburg buses)**
* sources split from widgets: `sources/` adapters behind one `Departure` model,
  `docs/DATA_SOURCES.md` written; **2 adapters cover 4 networks**
  (`wienerlinien_ogd` + `hafas_oebb` for ÖBB *and* Salzburg)
* established that ÖBB publishes **static GTFS only** (yearly, CC BY 4.0) — no
  GTFS-RT — so realtime has to come from HAFAS; SVV GTFS (via Mobilitätsverbünde
  Österreich) kept as the documented fallback path
* DeviceConfig → schema 3: `sources` are deployment-level, pages reference them
* i18n decision D17 + task T-030 (English + German from the first commit)
* backup decision D18: self-contained `pg_dump` + config export + restore test,
  because `Pipeline/010` was never finished
* milestones updated: M1 20 h (sources), M2b 18 h (widgets + multi-source + i18n)

**v0.5 — 2026-11-20 (stations are runtime data)**
* clarified and **verified**: stations are configured in the web app, never in
  code; device only ever fetches "page n"
* found + documented the DIVA vs **RBL** trap (`monitor?stopId=` needs the
  platform RBL); `docs/stops.md` written with a verified Nestroyplatz seed
* `platform_lines` self-learning RBL→line map added to the model (the OGD CSV
  has no per-platform line info)
* real recorded payload in `tests/fixtures/wl_nestroyplatz_night.json`; mode
  badges now come free from `lines[].type`

**v0.6 — 2026-11-20 (M1 started, code in the repo)**
* worked Proof-of-chain: station search → DIVA→RBL expansion → live OGD poll →
  parsed `Departure` rows (`app.tools.wl_probe Nestroyplatz`), U1 empty at
  01:56 with the night bus N25 returning real countdowns
* `app/sources/{base,cache,wienerlinien_ogd,registry}.py`, 27 tests, ruff clean,
  first git commit
* i18n catalogs en/de with a parity test (T-030 partially done)
* printer confirmed: **Bambu Lab X1 Carbon** — 256 mm bed, so the case prints
  as exported, no re-cutting

**v0.7 — 2026-11-20 (scope: ship Wien only in v1, keep the extension seam)**
* decision: **v1 = Wiener Linien only**. ÖBB trains and Salzburg buses move to
  v2 — the reason is concrete: pyhafas 0.6.1 has **no ÖBB profile**, and ÖBB
  publishes static GTFS only, so v2 needs a real decision (see
  `docs/EXTENDING.md`), not just code
* `data/sources.json` trimmed to the `wl` source; unknown kinds are skipped at
  startup and reported in `/health` instead of crashing (behaviour locked by a
  registry test)
* new **`docs/EXTENDING.md`**: how to add a network in 4 steps, plus the v2
  decision record for ÖBB/Salzburg with four options and their costs
* milestones re-scoped: M2 + most of M2b marked done, T-013/T-014c parked as v2,
  total ≈130 h
