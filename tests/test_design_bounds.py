"""Design lint: a widget must not paint outside its cell.

The design review on 2026-11-29 found the split layout's weather cell colliding with
the forecast below it — description, number and place in a 78 px cell. The fix was
a layout change, but the *class* of bug is mechanical: ink outside the rect. So it
becomes a test: render every widget into a blank 792x272 canvas inside a given rect
and assert that nothing lands outside it. No eyes needed, no reference images.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.render.page import LAYOUTS
from app.render.widgets import REGISTRY, Ctx

NOW = dt.datetime(2026, 11, 29, 19, 0).astimezone()
WIEN = {"place": "Wien", "lat": 48.2085, "lon": 16.3721}


def _data(kind: str) -> dict:
    from app.sources.base import Departure

    dep = Departure(source_id="wl", line="U1", mode="metro", towards="Alaudagasse",
                    planned=NOW + dt.timedelta(minutes=1), platform="2")
    return {
        "transit.monitor": {"departures": [("U1 Alaudagasse", dep)], "label": "Praterstern",
                            "upcoming": {("U1", "Alaudagasse"): [dep]}},
        "transit.next": {"next": dep},
        "weather.now": {**WIEN, "temp": -1.4, "tmax": 1.0, "tmin": -6.2,
                        "desc": "Sprühregen", "precip_prob": 95, "wind_kmh": 24.0},
        "weather.days": {**WIEN, "forecast": [
            {"date": "2026-11-29", "tmax": 1, "tmin": -6, "precip_prob": 95},
            {"date": "2026-11-30", "tmax": -2, "tmin": -9, "precip_prob": 40},
            {"date": "2026-12-01", "tmax": 3, "tmin": -4, "precip_prob": 10}]},
        "weather.air": {"aqi": 131, "aqi_word": "sehr schlecht", "pm25": 39.0},
        "sun.times": {"sunrise": "2026-11-29T07:15", "sunset": "2026-11-29T16:06"},
        "system.status": {"label": "Praterstern", "system": {"battery_mv": 3980, "rssi": -71}},
        "plan.leave": {"plan": {"title": "U1 Oberlaa", "target": "Hbf", "go_minutes": 12,
                                "leave_at": "19:04"}, "phase": "approach"},
        "plan.catch": {"plan": {"title": "", "target": "Hbf"}, "phase": "missed"},
        "countdown": {"label": "Weihnachten", "days": 25},
        "battery.big": {"system": {"battery_mv": 3980, "rssi": -71}},
        "stocks.quote": {"stocks": [{"symbol": "ATX", "price": 4123.55, "change_pct": -1.4}]},
        "activity.today": {"activity": {"title": "Botanischer Garten der Universität Wien",
                                        "detail": "Eintritt frei, Tropenhäuser und Freiland — "
                                                  "ein langer Rundgang für die ganze Gruppe.",
                                        "area": "1030, Rennweg"}},
        "todo.list": {"items": ["Müll rausbringen", "x Rechnung bezahlen",
                                "Pflanzen gießen"]},
        "text.static": {"text": "Perron"},
        "banner": {"text": "Hinweis", "right": "jetzt"},
    }.get(kind, {"system": {"battery_mv": 3980, "rssi": -71}})


def _ink_rect(canvas):
    mono = canvas.to_mono()
    return mono.point(lambda value: 255 - value).getbbox()


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
@pytest.mark.parametrize("kind", sorted(REGISTRY))
def test_widget_ink_stays_inside_its_slot(layout: str, kind: str):
    from app.render.canvas import Canvas
    from app.render.widgets import MIN_SIZE

    min_w, min_h = MIN_SIZE.get(kind, (0, 0))
    for slot, rect in LAYOUTS[layout].items():
        if rect.w < min_w or rect.h < min_h:
            continue  # the UI refuses this combination (validate_page)
        canvas = Canvas()
        options = {"text": "Perron", "place": "Wien"} if kind in ("text.static",) else {}
        REGISTRY[kind](Ctx(canvas=canvas, rect=rect, options=options, locale="de",
                           data=_data(kind), now=NOW, rect_override=None)
                       if False else Ctx(canvas=canvas, rect=rect, options=options,
                                         locale="de", data=_data(kind), now=NOW))
        ink = _ink_rect(canvas)
        if ink is None:
            continue  # a widget may legitimately draw nothing (e.g. plan.catch idle)
        x0, y0, x1, y1 = ink
        assert x0 >= rect.x - 1 and y0 >= rect.y - 1, (
            f"{kind} in {layout}/{slot} paints above/left of its cell: {ink} vs {rect}")
        assert x1 <= rect.right + 1 and y1 <= rect.bottom + 1, (
            f"{kind} in {layout}/{slot} paints past its cell: {ink} vs {rect}")
