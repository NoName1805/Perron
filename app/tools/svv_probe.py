"""Probe the Salzburg HAFAS HAMM gate by hand.

    python -m app.tools.svv_probe "Ferdinand-Hanusch-Platz"
    python -m app.tools.svv_probe --board 455080500
    python -m app.tools.svv_probe --trip "Pressezentrum" "Hanusch-Platz"

Prints what the adapter would see, with the raw gate envelope on `--json`.
Kept separate from the adapter so a protocol change is a five-second check.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from app.sources.base import Source
from app.sources.salzburg_svv import SalzburgSvv, parse_locations, parse_station_board


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("query", nargs="*", help="station name(s)")
    ap.add_argument("--board", metavar="EXTID", help="station board for an extId")
    ap.add_argument("--trip", nargs=2, metavar=("FROM", "TO"), help="one connection search")
    ap.add_argument("--json", action="store_true", help="dump the raw response")
    args = ap.parse_args(argv)

    source = Source(id="svv", kind="salzburg_svv", label="Salzburg Verkehr")
    adapter = SalzburgSvv(source)

    if args.trip:
        frames = [
            {
                "meth": "LocMatch",
                "id": "1|1|",
                "req": {"input": {"field": "S", "loc": {"name": n, "type": "S"}, "maxLoc": 3}},
            }
            for n in args.trip
        ]
        results = adapter._call(frames)
        dep = parse_locations(results[0]["res"], source_id="svv")[0]
        arr = parse_locations(results[1]["res"], source_id="svv")[0]
        now = datetime.now().astimezone()
        trip = adapter._call([{
            "meth": "TripSearch", "id": "1|1|",
            "req": {
                "depLocL": [{"extId": dep.stop_id}], "arrLocL": [{"extId": arr.stop_id}],
                "outDate": f"{now:%Y%m%d}", "outTime": f"{now:%H%M%S}",
                "numF": 3, "numB": 0, "pt": "STD",
            },
        }])[0]["res"]
        if args.json:
            print(json.dumps(trip, ensure_ascii=False, indent=1)[:8000])
            return 0
        print(f"{dep.name} → {arr.name}")
        for con in (trip.get("outConL") or [])[:3]:
            dep_t = (con.get("dep") or {}).get("dTimeS")
            arr_t = (con.get("arr") or {}).get("aTimeS") or (con.get("arr") or {}).get("dTimeS")
            # HAFAS durations are "HHMMSS", not minutes
            raw = str(con.get("dur") or "0")
            minutes = int(raw[-6:-4] or 0) * 60 + int(raw[-4:-2] or 0) if len(raw) >= 6 else 0
            print(f"  {dep_t} → {arr_t}  {minutes} min")
        return 0

    if args.board:
        res = adapter._call([{
            "meth": "StationBoard", "id": "1|1|",
            "req": {"type": "DEP", "stbLoc": {"extId": args.board},
                    "date": f"{datetime.now():%Y%m%d}", "time": f"{datetime.now():%H%M%S}",
                    "dur": 90, "maxJny": 20},
        }])[0]["res"]
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=1)[:8000])
            return 0
        for dep in parse_station_board(res, source_id="svv"):
            real = f"{dep.real:%H:%M}" if dep.real else "  -  "
            print(f"  {dep.mode:5} {dep.line:>4} {dep.towards[:28]:28} "
                  f"{dep.planned:%H:%M} ({real}) plt {dep.platform or '-':2} "
                  f"{'RT' if dep.real else '  '} {'CANCELLED' if dep.cancelled else ''}")
        return 0

    query = " ".join(args.query)
    if not query:
        ap.print_help()
        return 2
    res = adapter._call([{
        "meth": "LocMatch", "id": "1|1|",
        "req": {"input": {"field": "S", "loc": {"name": query, "type": "S"}, "maxLoc": 8}},
    }])[0]["res"]
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1)[:8000])
        return 0
    for stop in parse_locations(res, source_id="svv"):
        print(f"  {stop.stop_id:>12}  {stop.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
