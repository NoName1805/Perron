#!/usr/bin/env python3
"""Render a review sheet: every layout with realistic content, for a human eye.

    .venv/bin/python scripts/design_review.py [outdir]

The point is *looking*: this writes one 792x272 PNG per layout plus a contact
sheet, using content that stresses the design (long German words, four-digit
temperatures, a 3-row board, a missed plan, an activity with a long title). A
design critique needs pixels, not assertions — `tests` cannot see a collision.

Prints a checklist to fill in afterwards (docs/DESIGN_REVIEW.md).
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from app.render.page import render_page  # noqa: E402
from app.sources.base import Departure  # noqa: E402

NOW = dt.datetime.now().astimezone()
WIEN = {"place": "Wien", "lat": 48.2085, "lon": 16.3721, "tz": "Europe/Vienna"}


def dep(line, towards, minutes, platform=None, realtime=True):
    when = NOW + dt.timedelta(minutes=minutes)
    return Departure(source_id="wl", line=line, mode="metro", towards=towards,
                     planned=when, real=when if realtime else None, platform=platform)


def stub(widget, _page):
    kind = widget.get("type", "")
    rows = [("U1 Oberlaa", dep("U1", "Oberlaa", 2, "2")),
            ("U1 Leopoldau", dep("U1", "Leopoldau", 4, "1")),
            ("5A Griegstraße", dep("5A", "Griegstraße", 7))]
    data = {
        "transit.monitor": {"departures": rows, "label": "Nestroyplatz",
                            "upcoming": {("U1", "Oberlaa"): [dep("U1", "Oberlaa", 2),
                                                             dep("U1", "Oberlaa", 6)]}},
        "transit.next": {"next": dep("U1", "Alaudagasse", 1, "2")},
        "weather.now": {**WIEN, "temp": -1.4, "tmax": 1.0, "tmin": -6.2,
                        "desc": "Sprühregen", "precip_prob": 95, "wind_kmh": 24.0},
        "weather.days": {**WIEN, "forecast": [
            {"date": str(NOW.date()), "tmax": 1, "tmin": -6, "precip_prob": 95},
            {"date": str(NOW.date()), "tmax": -2, "tmin": -9, "precip_prob": 40},
            {"date": str(NOW.date()), "tmax": 3, "tmin": -4, "precip_prob": 10}]},
        "weather.air": {"aqi": 31, "aqi_word": "gut", "pm25": 9.0, "birch": 0.0},
        "sun.times": {"sunrise": f"{NOW:%Y-%m-%d}T07:15", "sunset": f"{NOW:%Y-%m-%d}T16:06"},
        "system.status": {"label": "Nestroyplatz", "system": {"battery_mv": 3980, "rssi": -71}},
        "clock.time": {"label": ""},
        "plan.leave": {"plan": {"title": "U1 Oberlaa", "target": "Hbf",
                                "go_minutes": 12, "leave_at": "19:04"}, "phase": "approach"},
        "plan.catch": {"plan": {"title": "", "target": "Hbf"}, "phase": "missed"},
        "countdown": {"label": "Weihnachten", "days": 25},
        "battery.big": {"system": {"battery_mv": 3980, "rssi": -71}},
        "stocks.quote": {"stocks": [{"symbol": "ATX", "price": 4123.55, "change_pct": -1.4}]},
        "activity.today": {"activity": {"title": "Botanischer Garten der Universität Wien",
                                        "detail": "Eintritt frei, Tropenhäuser und Freiland — "
                                                  "ein langer Rundgang für die ganze Gruppe.",
                                        "area": "1030, Rennweg"}},
    }
    return data.get(kind, {"system": {"battery_mv": 3980, "rssi": -71}})


PAGES = {
    "board": [
        {"type": "transit.monitor", "slot": "main", "options": {"rows": 3}},
        {"type": "system.status", "slot": "footer", "options": {}},
    ],
    "split": [
        {"type": "transit.monitor", "slot": "main", "options": {"rows": 4}},
        {"type": "weather.now", "slot": "aside1", "options": dict(WIEN)},
        {"type": "weather.days", "slot": "aside2", "options": dict(WIEN)},
        {"type": "weather.air", "slot": "aside3", "options": dict(WIEN)},
        {"type": "system.status", "slot": "footer", "options": {}},
    ],
    "tiles": [
        {"type": "transit.next", "slot": "tile1", "options": {}},
        {"type": "plan.leave", "slot": "tile2", "options": {}},
        {"type": "sun.times", "slot": "tile3", "options": {}},
        {"type": "activity.today", "slot": "tile4", "options": {}},
        {"type": "system.status", "slot": "footer", "options": {}},
    ],
    "focus": [
        {"type": "plan.catch", "slot": "banner", "options": {}},
        {"type": "transit.monitor", "slot": "main", "options": {"rows": 3}},
        {"type": "system.status", "slot": "footer", "options": {}},
    ],
}


def main(argv: list[str]) -> int:
    outdir = Path(argv[0]) if argv else REPO / "docs/design-review"
    outdir.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    sheet = Image.new("L", (792 * 2 + 30, 272 * 2 + 30), 255)
    for index, (name, widgets) in enumerate(PAGES.items()):
        page = {"id": name, "layout": name, "locale": "de", "widgets": widgets}
        frame = render_page(page, fetch=stub, system={"battery_mv": 3980, "rssi": -71},
                            now=NOW, locale="de")
        path = outdir / f"{name}.png"
        frame.image.save(path)
        sheet.paste(frame.image, (10 + (index % 2) * (792 + 10), 10 + (index // 2) * (272 + 10)))
        print(f"{path.relative_to(REPO)}  {frame.etag}")
    sheet.save(outdir / "contact-sheet.png")
    print(f"{outdir / 'contact-sheet.png'}  (all four layouts)")
    print("\nChecklist for the review: legibility at 3 m · collisions · hierarchy · "
          "alignment · consistency · long German words · empty/night states · copy")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
