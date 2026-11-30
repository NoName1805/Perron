# UI backlog — what the overnight loop works through

One task per line, `- [ ]`. The loop takes the first unchecked task, implements
it, **runs the test suite**, and only commits when it is green *and* a test was
added for the new behaviour. Anything else is reverted (`git checkout -- .`).
Done tasks are ticked automatically.

Rules the loop must respect:

* only `app/`, `tests/` may change — never `deploy/`, `firmware/`, `migrations/`,
  `case/`, `.gitignore`;
* German UI strings, English code comments;
* every task ships a test that fails without the change;
* no new dependencies.

## Self-explanatory UI

- [x] **T1 — every widget explains itself.** Add a one-line German description per widget type (what it shows, what data it needs) and show it: (a) as `title=`/help text next to the widget in the Add-widget dropdown, (b) as a short paragraph at the top of each widget's `<details>` block on the device page. Acceptance: `GET /devices/{id}` contains the description for every registered widget type in `REGISTRY`; a test asserts the count matches and that at least three known strings appear.
- [x] **T2 — every option field has a hint.** For each widget option form (transit rows/direction/lines, weather place/days, plan.leave walk/ride/need_by, countdown date/label, stocks symbols, egg chance) add a `<span class="help">` explaining the field in one sentence and, where it matters, an example ("z. B. 00:12 = letzter Zug nach St. Pölten"). Acceptance: device page HTML contains a help line for every option input name; test enumerates them.
- [x] **T3 — empty states with a next action.** Dashboard with no boards, device page with no pages, page with no widgets, weather widget with no place, `plan.leave` with no deadline: each shows what is missing and what to click. Acceptance: rendering a device with an empty config yields a page containing the call-to-action text; unit test on templates.
- [x] **T4 — onboarding checklist.** A small card on the dashboard listing: account ✓, board paired, page has ≥1 widget, Wi-Fi/last seen < 15 min, place chosen — each item links to where to fix it, and disappears when complete. Acceptance: with a fresh user (no devices) the card lists the first open step; test asserts it renders.

## Editing the frame

- [x] **T5 — drag a widget to another slot.** The device page renders the layout slots as a visual map; widgets can be dragged (HTML5 drag & drop, no framework) onto another slot and the change is POSTed and persisted. Acceptance: POST `/devices/{id}/page/{pid}/widget/{i}/slot` with `slot=` moves the widget in the config and bumps `config_version`; JS file adds dragstart/drop handlers; test covers the endpoint (bad slot → error, occupied slot → swap or error, documented).
- [x] **T6 — resize by choosing a bigger cell.** Each widget gets a "Größe" control that offers the slots of the current layout (or a layout switch suggestion when the current one has no free cell), with the rendered size in px shown ("396 × 118 px"). Acceptance: the control lists slots with their pixel size; test asserts the pixel sizes come from `LAYOUTS`.
- [x] **T7 — duplicate a widget and a page.** "Duplizieren" on a widget copies it into the first free slot of the same type layout (or reports there is none); on a page it copies name + layout + widgets with fresh ids. Acceptance: POST endpoints + tests; ids are unique.
- [x] **T8 — live preview after save.** The preview image refreshes without a full page reload (HTMX `hx-trigger` on form submit or `hx-swap` on the preview card), with a timestamp so you can see it updated. Acceptance: preview `<img>` has a cache-busting query param that includes `config_version`; test asserts the URL changes when the version changes.

## Polish towards selling it

- [x] **T9 — mobile layout pass at 390 px.** Forms stack, tap targets ≥ 44 px, the widget editor is usable one-handed: add a CSS pass and a test that the stylesheet contains the small-screen rules (no visual test available offline).
- [x] **T10 — copy review of the German UI.** Every user-visible string is either a real sentence or a correctly cased label; no "TODO", no mixed du/Sie, no English leftovers in templates. Acceptance: test greps templates for a small blocklist ("TODO", "FIXME", "Lorem") and asserts none;  plus a list of touched strings in the commit message.

## Theme pack (2026-11-30)

- [x] **T11 — five recognisable 1-bit looks.** New presets `arcade` (brick wall, pixel frame), `gameboy` (checker footer, rounded frame, mono), `terminal` (dark, grid footer, square frame), `plakat` (condensed, thick guides, no texture), `comic` (halftone page, pills). Adds textures `brick`, `scanline`, `halftone` and frame `pixel` to `OPTIONS`; every preset renders 26 928 bytes, round-trips through `to_config`/`from_dict`, and the five render distinctly. Acceptance: `tests/test_board_themes.py` (presets, textures, pixel frame, distinctness).
- [x] **T12 — two-widget layouts and free-cell fill.** `duo`/`stack` layouts plus `expand_slots()`; the editor map, size control and guides follow the cells that are drawn. Acceptance: `tests/test_layout_fill.py` (no overlap for every subset of taken cells in every layout).
- [ ] **T13 — Theme pack II: Blueprint.** Technical drawing: light, mono, outline badges, thin guides, `grid` texture in the footer, `square` frame. Acceptance: a preset that renders differently from `terminal` and from `plakat` (byte comparison in `tests/test_board_themes.py`); no new options unless the look needs one.
- [ ] **T14 — Theme pack II: Noir.** Film poster: dark, serif, outline badges, no guides, rounded frame, lots of empty space (texture `none`). Acceptance: same distinctness test, plus a rendered PNG in `docs/design-review/`.
- [ ] **T15 — the theme gallery costs one frame render per card.** Ten preset cards mean ten full renders per device-page load. Cache the card image per `(config_version, page, preset)` until the version changes, or render the cards at half scale. Acceptance: a test that a second GET with the same version does not call `render_page` for the preset cards (monkeypatch the renderer and count).
