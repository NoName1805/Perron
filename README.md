# Perron — an e-ink departure board that just blits

A 792 × 272 e-paper board for the wall that shows the next departures, and — when
you have a train to catch — flips into a **"leave in 7 minutes"** countdown.
A small server renders every pixel and tells the board when to wake up again.

Sources today: **Wien** (Wiener Linien OGD realtime) and the **VAO HAFAS** gate,
which serves Salzburg's buses *and* ÖBB trains (Wien Hbf, Railjet, ICE,
WESTbahn) — both reverse engineered end to end.

<p align="center">
  <img src="previews/board@2x.png" alt="Departure board: U1 Leopoldau 2', Oberlaa 4', with station and timestamp in the footer" width="760">
</p>

<p align="center">
  <img alt="CI" src="https://img.shields.io/badge/tests-462_passing-brightgreen">
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%2B-blue">
  <img alt="License" src="https://img.shields.io/badge/license-MIT-black">
  <img alt="Firmware" src="https://img.shields.io/badge/firmware-runs_on_unit_01-brightgreen">
</p>

---

## The idea in one decision

The ESP32 **does not render anything**. The backend draws the 792 × 272 1-bit
frame, the board downloads 26 928 bytes and blits them, then sleeps for as long
as the server tells it (`X-Next-Wake`).

That single decision buys:

* real typography and correct umlauts, without a font engine on the MCU
* changing what a board shows **without reflashing it** — pages and widgets are a
  JSON document in Postgres, edited in the web UI
* one shared Wiener Linien poll for every device, at 30 s TTL
* 30 s wake-ups only in the 40 minutes before a planned train, otherwise 5–10 min
* firmware that is boring: ~1 100 commented lines, no HTML parser, no HTTP/2, no
  TLS stack of its own

## What you get

| | |
| --- | --- |
| **Board UI** | 8 layouts (`duo`, `stack`, `trio` included; free cells grow into their neighbours), 18 widgets (departures, clock, weather now + multi-day + air quality, stocks, status, banners, sun times, countdown, activity of the day, to-do list, plan band), English + German, exactly 26 928-byte frames |
| **Web app** | login (**password or passkey**), invite-only accounts, dashboard, **page builder** (stations, lines, directions, places, layouts, live preview), plans, pairing — installable as a phone app (PWA, bottom tab bar, home-screen shortcut) |
| **Pairing** | board shows an 8-character code on the panel → you type it into the web UI → the board gets its own token, exactly once |
| **Catch engine** | route plans (start → destination, arrival time, estimated ride, "leave at 18:20" band) and single-train plans, phases `approach → action → now → missed`, phase history in `plan_events` |
| **Security** | Argon2id, opaque sessions, CSRF, per-device HMAC-signed requests, throttles, CSP — see `docs/SECURITY.md` and the 18 findings in `docs/AUDIT.md` |
| **Deployment** | one container + Postgres (`compose.yaml`), or Podman quadlets + nightly `pg_dump` for a homelab |

<p align="center">
  <em>The plan band, 5 minutes to go: black inverted band, live rows underneath.</em><br>
  <img src="previews/catch-band@2x.png" alt="Catch band: 'JETZT LOS 5' with the departure rows below" width="760">
</p>

## Quick start

```bash
cp .env.example .env          # set POSTGRES_PASSWORD
docker compose up -d --build
open http://localhost:8099/setup
```

Or without containers:

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/python -m app.tools.sync_stops        # optional: fetched on first boot anyway
.venv/bin/uvicorn app.main:app --port 8099      # SQLite by default: data/perron.db
```

Then:

1. `/setup` — creates the admin account (the page disappears once a user exists)
2. `/invites` — an invite for a friend (accounts are invite-only)
3. power on a board → it shows a code → `/enroll` → the board is yours
4. `/devices/<id>` — add pages, pick layouts, search stations, tick lines, watch the
   live preview
5. `/plans` — "Nestroyplatz → Volkstheater, there at 18:40" → the board says "leave at 18:20"
   an hour before, then counts down to *go*

`PERRON_DATABASE_URL` switches to Postgres; `PERRON_AUTO_CREATE_SCHEMA=0` makes
Alembic the only schema authority (it is in the container). On a completely
empty data directory the app writes a default `sources.json` and downloads the
OGD stop list in the background, so station search works on the first run.

## Hardware

| | |
| --- | --- |
| Panel | Elecrow CrowPanel E-Paper 5.79", ESP32-S3R8, 792 × 272 |
| Driver | UC8179 command set → `GxEPD2_579_GDEY0579T93` (measured on unit 01) |
| Case | 173.8 × 62.8 × 25.4 mm tray + 3.5 mm bezel, slide-in, no screws, no supports |
| Power | 1000 mAh LiPo; an optional 100 kΩ/100 kΩ divider on GPIO3 gives the battery reading (the module ships without one) |

`case/` holds the parametric OpenSCAD source, ready-to-slice STLs and a print +
assembly guide. `hardware/ref/` mirrors Elecrow's own STEP/Eagle files, which is
where the pin map and the module dimensions came from.

Firmware builds are reproducible from the repo: `pio run -e crowpanel-579`.
Personal build inputs (Wi-Fi credentials, the real server hostname) are
git-ignored headers, so a fresh checkout asks for Wi-Fi in the captive portal and
points at a placeholder server that you change in the portal's *Advanced* tab.

## Repository tour

```
app/          FastAPI: sources, render, models, auth, enrollment, catch engine, routes
app/render/   layouts, widgets, 1-bit canvas → 26 928 bytes
firmware/     ESP32-S3 (PlatformIO): frame fetch, ETag, blit, deep sleep, portal
case/         OpenSCAD + STLs + print guide
deploy/       Containerfile, Podman quadlets, backup timer, install script
migrations/   Alembic
docs/         DATA_SOURCES, EXTENDING, DEPLOY, SECURITY, AUDIT, stops, battery divider
tests/        462 tests, no network, no clock, no device
PLAN.md       the whole design record: decisions D1–D18, data model, milestones
```

## Status

Honest, because "it runs on my desk" is not "it is finished":

| | |
| --- | --- |
| Backend, web UI, catch engine | ✅ built and tested — **462 tests**, ruff clean, `pip-audit` clean |
| Container image | ✅ builds; ran with **Postgres 17**, both migrations applied, live 26 928-byte frames |
| Firmware | ✅ runs on unit 01 — 26 928-byte frames, `304` on repeat, 863 ms partial / 4.3 s full refresh, deep sleep between wakes |
| Case | ✅ STLs ready — dry-fit coupon still to be printed before the 5-hour print |
| Bring-up | ✅ pins, driver and rail confirmed on the panel; ⏳ battery divider uncalibrated (module has no ADC tap by default) |
| Passkeys | ✅ WebAuthn registration + usernameless login (`app/passkeys.py`), password kept as the fallback |
| Weather / quotes | ✅ keyless providers — Open-Meteo (any place, picked by name) and Yahoo chart (best effort, cached) |

Everything unimplemented is written down in `PLAN.md` §15 rather than left as a
surprise.

## Data and attribution

Weather comes from **Open-Meteo** (CC BY 4.0 — the attribution line is in the web
UI footer and must stay there); share prices come from Yahoo's public chart
endpoint and are delayed. Departure data comes from **Wiener Linien OGD** (`data.wien.gv.at`, CC BY 4.0)
and the **Salzburg Verkehr / VAO** public planner (HAFAS, unofficial endpoint —
see `docs/DATA_SOURCES.md` S2 for the fair-use rules). Not affiliated with
Wiener Linien, Salzburg Verkehr, VAO or ÖBB. This is an unofficial hobby
project, **not affiliated with Wiener Linien, the City of Vienna or ÖBB**, and it
does not redistribute their data — it queries the public endpoints and draws
what they return. Please keep the attribution line enabled if you run it.

## Security

Read `docs/SECURITY.md` before exposing it. Short version: invite-only accounts,
Argon2id, revocable per-device tokens **plus** HMAC request signing, frame
endpoint default-deny, CSP and HSTS in production, and `uvicorn --workers 1`
because the session store, throttles and the plan sweeper are in-process.

## License

MIT — see `LICENSE`. The bundled `htmx.min.js` is BSD-2-Clause (its header is
intact); DejaVu fonts are not bundled, the container installs them.
