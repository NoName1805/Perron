"""Live probe: ask the Wiener Linien adapter for departures, in the terminal.

    python -m app.tools.wl_probe Nestroyplatz
    python -m app.tools.wl_probe 60200916 --lines U1 N25 --rows 6

Exit code 0 = got an answer (even an empty one), 1 = the source failed.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

from app.sources.base import Source, StopRef
from app.sources.wienerlinien_ogd import WienerLinienOgd

C_MODE = {"metro": "U", "tram": "T", "bus": "B", "train": "R", "other": "?"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("station", help="station name or DIVA number")
    ap.add_argument("--lines", nargs="*", default=[], help="filter, e.g. U1 N25")
    ap.add_argument("--rows", type=int, default=8)
    ap.add_argument("--horizon", type=int, default=90, help="minutes")
    args = ap.parse_args(argv)

    source = Source(id="wl", kind="wienerlinien_ogd", label="Wiener Linien")
    adapter = WienerLinienOgd(source)
    try:
        refs = adapter.search_stops(args.station, limit=5)
        if not refs and args.station.isdigit():
            refs = [StopRef(source_id="wl", stop_id=args.station,
                            name=f"DIVA {args.station}", station_group=args.station)]
        if not refs:
            print(f"no station matched {args.station!r} (is data/cache/haltepunkte.csv synced?)")
            return 1

        print("station candidates:")
        for r in refs:
            print(f"  {r.name:<34s} {r.detail}")
        stop = refs[0]
        if args.lines:
            stop = StopRef(source_id=stop.source_id, stop_id=stop.stop_id,
                           name=stop.name, lines=tuple(args.lines),
                           station_group=stop.station_group, detail=stop.detail)

        now = datetime.now().astimezone()
        res = adapter.departures([stop], horizon_min=args.horizon,
                                 max_rows=args.rows, now=now)
        print(f"\n{stop.name} — now {now:%H:%M:%S} — ok={res.ok} "
              f"age={res.age_s}s error={res.error}")
        print(f"platforms polled: {adapter._index.platforms(stop.station_group or stop.stop_id)}")
        if not res.departures:
            print("  (no departures — the line may simply not be running)")
        for d in res.departures:
            mark = "rt" if d.is_realtime else "  "
            cd = f"{d.minutes_until(now):>3d}'" if d.minutes_until(now) is not None else "   ?"
            print(f"  {C_MODE.get(d.mode, '?')} {d.line:<5s} {d.towards:<26s} "
                  f"{d.when:%H:%M}  {cd} {mark} plt={d.platform or '-':<2s} {d.mode}")
        return 0 if res.ok or res.departures else 1
    finally:
        adapter.close()


if __name__ == "__main__":
    sys.exit(main())
