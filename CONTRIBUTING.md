# Contributing

Small project, small rules.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/python -m app.tools.sync_stops      # optional, fetched on boot
.venv/bin/python -m pytest -q                 # no network in tests
.venv/bin/ruff check app tests migrations
.venv/bin/uvicorn app.main:app --port 8099
```

Firmware:

```bash
cd firmware && pio run          # needs the cert pasted, see below
PLATFORMIO_BUILD_FLAGS=-DPERRON_TLS_INSECURE=1 pio run   # bench build
```

`src/certs.cpp` is empty on purpose and the build fails until you paste the
ISRG Root X1 certificate. Do not commit a real pin for a server you do not own;
CI builds with the insecure flag for exactly that reason.

## What a good change looks like

* **Tests first for the parts that bite.** The renderer and the catch engine are
  pure functions on purpose — phases, layouts and widget failures are covered by
  table tests without a network, a clock or a database. Keep that property.
* **A failing widget draws a dash in its own rect and never blanks the board.**
  Any new widget must degrade like that.
* **One source of truth per thing.** Frames are rendered server-side; the
  firmware only blits. Do not move layout logic into C++.
* **English** in code, comments, docs and commit messages (the German strings in
  `app/locales/de.json` are user-facing copy).
* **Two-digit scope.** v1 is Wien. A second network is one adapter plus one
  registry entry — see `docs/EXTENDING.md`, and please bring fixture payloads.

## Commits

Conventional-ish, imperative subject, body explaining *why* if it is not obvious:

```
fix: reject stale device signatures instead of rotating silently

A board whose RTC drifted past 5 minutes used to get 401 forever with no hint.
Now the heartbeat response carries server_time so the firmware can resync.
```

## Pull requests

* `ruff check` and `pytest` must be green (CI runs both, plus a firmware build).
* Schema changes need an Alembic revision (`alembic revision --autogenerate`).
* Touching auth, enrollment or the device API? Read `docs/AUDIT.md` first and
  add the test that would have caught the bug.

## Reporting bugs

Include `/health` output (it has the version), the deployment shape (behind a
proxy or not), and what you expected to see on the panel. Security issues go
through `SECURITY.md`, not the issue tracker.
