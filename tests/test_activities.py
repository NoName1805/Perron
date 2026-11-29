"""Free Vienna activities: catalog sanity, the daily rotation, and the widget.

The catalog is data, so the tests pin *rules*, not content: every entry is
complete, the filters behave, the pick is stable within a day and shifts with the
offset, and a filter that matches nothing falls back instead of blanking the tile.
"""

from __future__ import annotations

import datetime as dt

from app.render.canvas import Canvas, Rect


def _catalog():
    from app.providers import activities

    return activities.load()


def test_catalog_is_non_empty_and_complete():
    entries = _catalog()
    assert len(entries) >= 15
    for item in entries:
        assert item["title"].strip()
        assert item["detail"].strip()
        assert item["area"].strip()
    ids = [item["id"] for item in entries]
    assert len(ids) == len(set(ids))


def test_weekday_rule():
    from app.providers import activities

    flea = next(item for item in _catalog() if item["id"] == "flohmarkt-naschmarkt")
    saturday = dt.datetime(2026, 11, 28, 12, tzinfo=dt.UTC)   # weekday 5
    friday = dt.datetime(2026, 11, 27, 12, tzinfo=dt.UTC)     # weekday 4
    assert saturday.weekday() == 5
    assert activities.fits(flea, saturday) is True
    assert activities.fits(flea, friday) is False


def test_season_rule():
    from app.providers import activities

    insel = next(item for item in _catalog() if item["id"] == "donauinsel")
    assert activities.fits(insel, dt.datetime(2026, 7, 15, 12)) is True
    assert activities.fits(insel, dt.datetime(2026, 1, 15, 12)) is False


def test_pick_is_stable_within_a_day_and_moves_with_the_offset():
    from app.providers import activities

    morning = dt.datetime(2026, 11, 27, 8, 0).astimezone()
    evening = dt.datetime(2026, 11, 27, 21, 0).astimezone()
    first = activities.today(morning)
    assert first["title"] == activities.today(evening)["title"]
    assert first["title"] != activities.today(morning, offset=1)["title"]


def test_tag_filter_narrows():
    from app.providers import activities

    pick = activities.today(dt.datetime(2026, 11, 27, 12).astimezone(), tag="indoor")
    assert pick["activity"]["id"] == "stadtbibliothek"


def test_filter_that_matches_nothing_falls_back():
    from app.providers import activities

    pick = activities.today(dt.datetime(2026, 11, 27, 12).astimezone(), tag="surfen")
    assert pick, "a free idea is better than an empty tile"
    assert pick["filtered_out"] is True


def test_missing_catalog_returns_nothing(tmp_path):
    from app.providers import activities

    assert activities.today(dt.datetime(2026, 11, 27, 12), path=str(tmp_path / "nope.json")) == {}


def test_widget_draws_title_detail_and_area():
    from app.render.widgets import REGISTRY, Ctx

    entry = _catalog()[0]
    canvas = Canvas()
    REGISTRY["activity.today"](
        Ctx(canvas=canvas, rect=Rect(0, 0, 396, 118), options={}, locale="de",
            data={"activity": entry, "title": entry["title"], "detail": entry["detail"],
                  "area": entry["area"]}))
    assert canvas.to_mono().getextrema() == (0, 255)


def test_widget_without_activity_is_not_blank():
    from app.render.widgets import REGISTRY, Ctx

    canvas = Canvas()
    REGISTRY["activity.today"](Ctx(canvas=canvas, rect=Rect(0, 0, 396, 118),
                                   options={}, locale="de", data={}))
    assert canvas.to_mono().getextrema() == (0, 255)


def test_widget_is_registered_and_documented():
    from app.render.widgets import REGISTRY, WIDGET_DESCRIPTIONS

    assert "activity.today" in REGISTRY
    assert "activity.today" in WIDGET_DESCRIPTIONS
    assert len(WIDGET_DESCRIPTIONS["activity.today"]) > 40
