"""Download the OGD stop list so station search works offline.

    python -m app.tools.sync_stops

Writes data/cache/haltepunkte.csv (platforms: RBL + DIVA) — ~5 100 rows, ~300 KB.
The realtime API itself is never called here.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

import httpx

HALTEPUNKTE = "https://www.wienerlinien.at/ogd_realtime/doku/ogd/wienerlinien-ogd-haltepunkte.csv"
DEFAULT_OUT = Path("data/cache/haltepunkte.csv")


def download(out: Path, url: str = HALTEPUNKTE) -> tuple[int, int]:
    """Fetch the CSV and return (platforms, stations). Raises on failure."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60, headers={"User-Agent": "perron/0.1"}) as client:
        resp = client.get(url)
        resp.raise_for_status()
        out.write_bytes(resp.content)
    with out.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    stations = {r.get("DIVA") for r in rows if r.get("DIVA")}
    return len(rows), len(stations)


def ensure(path: Path) -> bool:
    """Best effort: download the stop list if it is missing. Never raises.

    Called from the app lifespan so a fresh clone starts with working station
    search instead of an empty index.
    """
    if path.exists():
        return False
    try:
        platforms, stations = download(path)
        print(f"stop index: {platforms} platforms / {stations} stations -> {path}")
        return True
    except Exception as exc:  # offline is a valid way to run
        print(f"stop index missing and could not be downloaded: {exc}")
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--url", default=HALTEPUNKTE)
    args = ap.parse_args(argv)

    rows, stations = download(args.out, args.url)
    print(f"{args.out}: {rows} platforms, {stations} stations "
          f"({args.out.stat().st_size // 1024} KB) — {datetime.now():%Y-%m-%d %H:%M}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
