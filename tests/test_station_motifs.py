"""Station signatures: the emblem in a known station's departure widget.

Matching is by the watch name, so "Nestroyplatz", "Wien Stephansplatz" and
"Schönbrunn" get their emblem without any configuration, and an unknown name
gets none. The emblem only exists in cells tall enough for a header — a 118 px
tile must keep all rows.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.render import stations
from app.render.canvas import Canvas, Rect
from app.render.widgets import REGISTRY, Ctx
from app.sources.base import Departure

NOW = dt.datetime(2026, 11, 30, 18, 0).astimezone()


def _dep(line: str, towards: str, minutes: int) -> Departure:
    when = NOW + dt.timedelta(minutes=minutes)
    return Departure(source_id="wl", line=line, mode="metro", towards=towards,
                     planned=when, real=when, countdown_min=minutes, platform="1",
                     extra={"realtime": True})


def _data(label: str) -> dict:
    deps = [("U1 Alaudagasse", _dep("U1", "Alaudagasse", 1)),
            ("U1 Leopoldau", _dep("U1", "Leopoldau", 3)),
            ("U3 Simmering", _dep("U3", "Simmering", 5))]
    return {"departures": deps, "label": label, "now": NOW,
            "upcoming": {(d.line, d.towards): [d] for _l, d in deps}}


def _render(label: str, w: int = 792, h: int = 236) -> Canvas:
    canvas = Canvas()
    REGISTRY["transit.monitor"](
        Ctx(canvas=canvas, rect=Rect(0, 0, w, h), options={"rows": 3},
            locale="de", data=_data(label), now=NOW)
    )
    return canvas


@pytest.mark.parametrize("name,slug", [
    ("Nestroyplatz", "nestroyplatz"),
    ("Wien Stephansplatz", "stephansplatz"),
    ("Karlsplatz", "karlsplatz"),
    ("Praterstern", "praterstern"),
    ("Westbahnhof", "westbahnhof"),
    ("Hauptbahnhof", "hauptbahnhof"),
    ("Schönbrunn", "schoenbrunn"),
    ("schoenbrunn", "schoenbrunn"),
    ("Donauinsel", "donauinsel"),
])
def test_known_stations_are_recognised(name: str, slug: str):
    station = stations.find(name)
    assert station is not None and station.slug == slug


@pytest.mark.parametrize("name", ["", None, "Parlament, U Volkstheater",
                                  "Währinger Straße, Volksoper U", "Hintertupfing"])
def test_unknown_names_have_no_signature(name):
    assert stations.find(name) is None


def test_the_longest_alias_wins():
    """"Hbf" must not beat "wien hauptbahnhof" when both appear."""
    assert stations.find("Wien Hauptbahnhof") == stations.find("Hauptbahnhof")


@pytest.mark.parametrize("station", stations.STATIONS, ids=lambda s: s.slug)
def test_every_emblem_stays_in_its_box(station: stations.Station):
    canvas = Canvas(width=60, height=40)
    rect = Rect(10, 6, 34, 24)
    assert stations.draw(canvas, rect, station.slug) is True
    ink = canvas.to_mono().point(lambda value: 255 - value).getbbox()
    assert ink is not None, station.slug
    assert rect.x <= ink[0] and ink[2] <= rect.right, station.slug
    assert rect.y <= ink[1] and ink[3] <= rect.bottom, station.slug


def test_an_unknown_slug_draws_nothing():
    canvas = Canvas(width=60, height=40)
    assert stations.draw(canvas, Rect(10, 6, 34, 24), "gibtsnicht") is False


def _header_ink(canvas: Canvas, height: int = 30) -> int:
    top = canvas.image.crop((0, 0, canvas.image.width, height)).point(
        lambda value: 255 if value <= 140 else 0)
    return top.tobytes().count(255)


def test_a_known_station_gets_a_header_a_stranger_does_not():
    known = _header_ink(_render("Nestroyplatz"))
    stranger = _header_ink(_render("Hintertupfing"))
    assert known > stranger
    # the name is printed too, so the header is not just the emblem
    assert known > 200


def test_a_short_cell_keeps_all_its_rows_for_both():
    """In a 118 px tile the header would eat a row, so it is skipped."""
    known = _render("Nestroyplatz", w=396, h=118).to_mono().tobytes()
    stranger = _render("Hintertupfing", w=396, h=118).to_mono().tobytes()
    assert known == stranger
