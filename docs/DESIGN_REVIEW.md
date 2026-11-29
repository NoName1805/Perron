# Design review — 2026-11-29

Method: `scripts/design_review.py` renders all four layouts with content chosen to
break things (a two-line title, `Sprühregen` in a 78 px cell, "sehr schlecht",
-6°, a missed plan, a 4-row board) into `docs/design-review/*.png`, and the sheet
is then looked at. The mechanical class of finding is turned into a test
(`tests/test_design_bounds.py`), so it cannot come back.

## Found and fixed

| # | finding | fix |
| --- | --- | --- |
| D1 | **split: the 76 px weather cell collided with the forecast below it** — description + 44 px number + place line do not fit 76 px | `weather.now` drops the place line and shrinks the number below 96 px; split cells become 78/78/80 so the column has a rhythm |
| D2 | **forecast separators cut through the weekday labels** ("So." looked struck through) | separators start below the label row |
| D3 | **`weather.air` collided** when the AQI word is long ("sehr schlecht") | word moves under the number when it does not fit beside it |
| D4 | **`activity.today` painted 4 px below a 78 px cell** when the title needs two lines | title lines are clamped to the space that exists |
| D5 | **`egg` raised** (`y1 < y0`) in small cells and its train windows inverted | minimum-size guard + clamped window band |
| D6 | **a widget can be configured into a cell it cannot fit** (e.g. `transit.next` in the 36 px footer) | `MIN_SIZE` per widget type, enforced by `validate_page`, so the UI refuses the combination instead of producing an unreadable frame |

## Mechanical guards added

* `tests/test_design_bounds.py` — every widget × every layout slot it is *allowed*
  in: no ink outside its rect. 462 tests total now.
* `scripts/feature_check.py` — the product walkthrough: 17 pages, CSRF on 3 POST
  routes, device API (enroll → claim → 200/304 → 401), the widget matrix, one
  migration head, activity coverage, summary pairing, firmware defaults. **8/8.**

## Still wrong, and known

| # | finding | why it is not fixed yet |
| --- | --- | --- |
| D7 | the `focus` banner and the 4-row board both look tight at 236 px of content | needs a smaller type scale for 4 rows; cosmetic, no collision |
| D8 | `system.status` says "Stand 19:23" wide and "19:23" narrow | intentional (space), but it is an inconsistency worth a design decision |
| D9 | nothing checks *contrast* or *minimum type size* across widgets | needs a rendered-image lint (eink dithering), a bigger job |
| D10 | the plan band is the only filled-black element; it dominates a 4-tile page | a taste call, not a bug |
