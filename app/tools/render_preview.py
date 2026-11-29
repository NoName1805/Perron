"""Render pages to PNG (and to the exact device byte stream) without hardware.

    python -m app.tools.render_preview                 # all demo pages
    python -m app.tools.render_preview --live          # real data (Wiener Linien)
    python -m app.tools.render_preview --locale de --page board

Writes previews/<name>.png (1:1) and previews/<name>@2x.png (for eyeballing),
plus previews/<name>.epd (26 928 raw bytes, what the ESP32 will blit).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

from app.render.page import Frame, render_page, transit_data
from app.sources.base import Departure

OUT = Path("previews")
TZ = ZoneInfo("Europe/Vienna")


# ----------------------------------------------------------------- demo data
def _dep(line: str, mode: str, towards: str, minutes: int, *, platform: str = "1",
         night: bool = False, realtime: bool = True) -> Departure:
    now = datetime.now(TZ).replace(microsecond=0)
    when = now + timedelta(minutes=minutes)
    return Departure(source_id="wl", line=line, mode=mode, towards=towards,
                     planned=when, real=when if realtime else None,
                     countdown_min=minutes, platform=platform,
                     extra={"night": night, "realtime": realtime, "type": mode})


def demo_departures() -> list[Departure]:
    rows = [
        ("U1", "metro", "Oberlaa", [1, 4, 11]),
        ("U1", "metro", "Leopoldau", [2, 7, 13]),
        ("U3", "metro", "Simmering", [3, 6, 9]),
        ("U3", "metro", "Ottakring", [5, 12, 18]),
        ("D", "tram", "Nußdorf", [6, 14, 22]),
        ("1", "tram", "Prater Hauptallee", [8, 16, 24]),
        ("N25", "bus", "Kai, Ring", [20, 52, 82]),
    ]
    out = []
    for line, mode, towards, mins in rows:
        for m in mins:
            out.append(_dep(line, mode, towards, m, night=line.startswith("N")))
    return out


def demo_system() -> dict:
    return {"device_label": "Wohnzimmer", "battery_mv": 4021, "rssi": -63}


DEMO_PAGES: dict[str, dict] = {
    "board": {
        "id": "board", "layout": "board", "locale": "de",
        "widgets": [
            {"slot": "main", "type": "transit.monitor",
             "options": {"rows": 3, "show_platform": True}},
            {"slot": "footer", "type": "system.status", "options": {"attribution": False}},
        ],
    },
    "split": {
        "id": "split", "layout": "split", "locale": "de",
        "widgets": [
            {"slot": "main", "type": "transit.monitor", "options": {"rows": 4}},
            {"slot": "aside1", "type": "clock.time", "options": {"date": True, "size": 56}},
            {"slot": "aside2", "type": "weather.now", "options": {}},
            {"slot": "aside3", "type": "stocks.quote", "options": {}},
        ],
    },
    "focus": {
        "id": "focus", "layout": "focus", "locale": "de",
        "widgets": [
            {"slot": "banner", "type": "plan.catch", "options": {}},
            {"slot": "main", "type": "transit.monitor", "options": {"rows": 3}},
            {"slot": "footer", "type": "system.status", "options": {}},
        ],
    },
    "english": {
        "id": "english", "layout": "board", "locale": "en",
        "widgets": [
            {"slot": "main", "type": "transit.monitor", "options": {"rows": 4}},
            {"slot": "footer", "type": "system.status", "options": {"attribution": True}},
        ],
    },
}


def _countdown_style(page: dict) -> str:
    for w in page["widgets"]:
        if w["type"] == "transit.monitor":
            return str(w.get("options", {}).get("countdown_style", "apostrophe"))
    return "apostrophe"


def render_demo_page(page: dict, now: datetime) -> Frame:
    deps = demo_departures()
    weather = {"temp": 7.5, "place": "Wien", "desc": "leicht bewölkt"}
    stocks = [{"symbol": "ATX", "price": 4012.35, "change_pct": 0.42},
              {"symbol": "AAPL", "price": 231.10, "change_pct": -0.85}]
    plan = {"title": "Zahnarzt", "target": "18:40", "go_minutes": 7,
            "line": "U3", "direction": "Simmering"}

    def fetch(widget: dict, _page: dict) -> dict:
        if widget["type"] == "transit.monitor":
            return transit_data(deps, max_rows=int(widget["options"].get("rows", 4)),
                                label="Stephansplatz", now=now)
        if widget["type"] == "weather.now":
            return {"weather": weather}
        if widget["type"] == "stocks.quote":
            return {"stocks": stocks}
        if widget["type"] == "plan.catch":
            return {"plan": plan, "phase": "action"}
        return {}

    return render_page(page, fetch=fetch, system=demo_system(), now=now,
                       locale=page.get("locale", "de"))


def render_live_page(page: dict, now: datetime) -> Frame:
    from app.sources.base import Source
    from app.sources.wienerlinien_ogd import WienerLinienOgd

    adapter = WienerLinienOgd(Source(id="wl", kind="wienerlinien_ogd", label="Wiener Linien"))
    try:
        refs = adapter.search_stops("Nestroyplatz", limit=1)
        if not refs:
            raise SystemExit("station search failed — run app.tools.sync_stops first")
        stop = refs[0]
        result = adapter.departures([stop], horizon_min=120, max_rows=12, now=now)

        def fetch(widget: dict, _page: dict) -> dict:
            if widget["type"] == "transit.monitor":
                return transit_data(result.departures,
                                    max_rows=int(widget["options"].get("rows", 4)),
                                    label=stop.name, now=now)
            return {}

        system = dict(demo_system(), stale=not result.ok)
        return render_page(page, fetch=fetch, system=system, now=now,
                           locale=page.get("locale", "de"))
    finally:
        adapter.close()


def save(frame: Frame, name: str) -> None:
    OUT.mkdir(exist_ok=True)
    frame.image.save(OUT / f"{name}.png")
    big = frame.image.convert("L").resize((frame.image.width * 2, frame.image.height * 2),
                                          Image.NEAREST)
    big.save(OUT / f"{name}@2x.png")
    (OUT / f"{name}.epd").write_bytes(frame.data)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true", help="use the real Wiener Linien API")
    ap.add_argument("--page", default=None, help="only this demo page")
    ap.add_argument("--locale", default=None, help="override page locale (en|de)")
    args = ap.parse_args(argv)

    now = datetime.now(TZ).replace(microsecond=0)
    pages = {k: v for k, v in DEMO_PAGES.items() if args.page in (None, k)}
    if args.page and not pages:
        print(f"unknown page {args.page!r}; known: {sorted(DEMO_PAGES)}")
        return 2

    for name, page in pages.items():
        if args.locale:
            page = dict(page, locale=args.locale)
        frame = render_live_page(page, now) if args.live else render_demo_page(page, now)
        save(frame, f"{name}{'_live' if args.live else ''}")
        ink = sum(bin(b).count("1") for b in frame.data)
        print(f"{name:<8s} {args.locale or page.get('locale'):<2s}  "
              f"{len(frame.data):>6d} B  etag={frame.etag}  wake={frame.next_wake_s}s  "
              f"ink={ink * 100 / (len(frame.data) * 8):4.1f}%  "
              f"widgets={','.join(frame.widget_types)}")
    print(f"→ {OUT}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
