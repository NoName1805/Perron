# Improvement review — 2026-11-30

Method: read the web routes, templates and the render pipeline, ran the suite with
coverage (593 tests, 75 % of `app/`), and compared the result with the open items
in `docs/AUDIT.md` (A-14, A-18) and `docs/DESIGN_REVIEW.md` (D7–D10). Everything
below is a concrete, small enough change; nothing here needs a new dependency.

## Shipped in this review

* **Station search → add** no longer answers 403: the HTMX fragment carries the
  CSRF token and the picked source, and `app.js` stamps forms after every swap.
  The source picker was rendered from an undefined variable before, so every
  station was stored against `wl`.
* **Two-widget layouts**: `duo` (two columns, full height) and `stack` (two
  rows). Free cells now grow into the widget next to them at render time, and
  the editor map and guides show the cells that are actually drawn.
* PWA shell cache bumped (`perron-v4` → `perron-v5`), so an installed shortcut
  picks up the new `app.js`.

* **Second pass, same day:** to-do widget (`todo.list`), CSRF tokens rendered
  into every form, a real error page for 4xx/5xx, ÖBB stop-search cache, bounded
  station line discovery (5 s) plus a duplicate guard, one clamped `_form_int`
  for all form numbers, passkey and geocode error coverage, A-14 marked fixed.
  Still open below: the coverage tail beyond passkeys/geocode, the English web
  UI, design lint for type size, off-host backups.

## Next, ordered by value / effort

| # | item | why it matters here | where | effort |
| --- | --- | --- | --- | --- |
| 1 | **To-do widget (`todo.list`)** | 17 widgets exist; none holds the owner's own tasks. `activity.today` is a curated city idea, not a list. A read-only e-ink list with the date and up to ~5 lines, edited as one-per-line text in the page builder, covers the "daily todos" the board is asked for. | new entry in `REGISTRY`/`MIN_SIZE`/`WIDGET_DESCRIPTIONS`/`WIDGET_OPTION_HINTS`, device template, tests | S |
| 2 | **Server-rendered CSRF token in every form** | Today `app.js` injects the token after load. Any script failure or a JS-disabled browser makes every POST fail, and fragments had exactly this bug. A Jinja global (`csrf_input()`) plus 29 one-line template edits removes the dependency; the JS stays as fallback. | `app/templates/*`, `routes_web._render` | S |
| 3 | **Friendly error page** | A 403/400 returns `PlainTextResponse`, i.e. a bare sentence — the page the owner saw. `error.html` with status, German sentence and a "Zurück" button; keep JSON for `/api/*`. | `main._http_error`, new template | S |
| 4 | **Cache HAFAS stop search** | `search_stops` on ÖBB/SVV calls the gate on every keystroke (350 ms debounce); Wiener Linien answers from the local CSV index. Cache query → results for 10 min, keyed by source. | `sources/oebb_hafas.py`, `salzburg_svv.py` | S |
| 5 | **Station add must not block on line discovery** | `_known_lines_for` asks for a 6 h horizon and up to 80 rows inside the POST; a slow upstream makes "Hinzufügen" feel stuck. Store the station first and resolve lines lazily (first page render or a background task). | `routes_web.station_add` | M |
| 6 | **Duplicate-station guard** | Adding the same stop twice doubles rows and upstream calls, and renders the same departures twice. Compare `(source, stop_id, station_group)` and flash "steht schon drauf". | `routes_web.station_add` | S |
| 7 | **Form ints can still 500** | ~20 `int(form.get(...))` calls (widget index, rows, days, dwell, chance) raise on malformed input; only `station_add` is guarded now. One `_form_int(form, key, default, lo, hi)` helper used everywhere. | `routes_web` | S |
| 8 | **Close the coverage gaps** | `routes_web` 65 %, `oebb_hafas` 51 %, `passkeys` 61 %, `geocode` 27 %. The valuable part is not the network providers but the error branches: HAFAS timeout/breaker, passkey verify failure, malformed form values. | `tests/` | M |
| 9 | **Audit-log retention (A-14)** | `audit_log` grows forever. Reuse the 20 s sweeper: delete entries older than `PERRON_AUDIT_RETENTION_DAYS` (default 180). | `scheduler.py`, `models.py` | S |
| 10 | **English web UI** | The board already renders `en`; the web UI hard-codes `locale: "de"` and the German copy lives in templates. Only worth it if the board is sold outside DACH — it is the largest item on this list. | templates, `i18n` | L |
| 11 | **Design lint for type size (D9)** | `test_design_bounds` catches ink outside a cell, not a 12 px label that is unreadable at panel contrast. A per-widget minimum glyph height on the rendered image would pin it. | `tests/test_design_bounds.py` | M |
| 12 | **Off-host backups (A-13)** | The dump is unencrypted and on the same host. Needs an explicit target (another machine or object storage) before it can be implemented. | `deploy/` | M |

## Not fixable in code

* **A-18 — firmware SPI pins** are still unverified on the real panel; that is a
  hardware measurement session.
* **HAProxy vhost** (`board.example.org`) is an ops step on `perron-host`.