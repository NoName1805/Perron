"""Parser tests against a real recorded payload (2026-11-20 01:51, Nestroyplatz)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from app.sources.base import Departure
from app.sources.wienerlinien_ogd import mode_for, parse_monitor, parse_timestamp

FIXTURE = Path(__file__).parent / "fixtures" / "wl_nestroyplatz_night.json"


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_timestamp_with_compact_offset() -> None:
    dt = parse_timestamp("2026-11-20T02:14:00.000+0100")
    assert dt == datetime.fromisoformat("2026-11-20T02:14:00+01:00")
    assert dt.utcoffset() is not None


def test_mode_mapping() -> None:
    assert mode_for("ptMetro") == "metro"
    assert mode_for("ptTram") == "tram"
    assert mode_for("ptBusCity") == "bus"
    assert mode_for("ptBusNight") == "bus"
    assert mode_for("ptTrainS") == "train"
    assert mode_for(None) == "other"
    assert mode_for("somethingNew") == "other"


def test_parses_real_payload() -> None:
    deps = parse_monitor(load_fixture(), source_id="wl")
    assert deps, "the recorded payload must contain departures"
    d = deps[0]
    assert isinstance(d, Departure)
    assert d.source_id == "wl"
    assert d.line.startswith("N")
    assert d.mode == "bus"
    assert d.extra["night"] is True
    assert d.countdown_min is not None
    assert d.real is not None
    assert d.towards
    assert d.platform


def test_sorted_by_time() -> None:
    deps = parse_monitor(load_fixture())
    assert [d.when for d in deps] == sorted(d.when for d in deps)


def test_minutes_until_prefers_countdown() -> None:
    deps = parse_monitor(load_fixture())
    d = next(x for x in deps if x.countdown_min is not None)
    now = datetime.now().astimezone()
    assert d.minutes_until(now) == d.countdown_min


def test_when_uses_realtime() -> None:
    deps = parse_monitor(load_fixture())
    d = next(x for x in deps if x.real is not None)
    assert d.when == d.real
    assert d.is_realtime is True


def test_empty_monitors_is_not_an_error() -> None:
    """U-Bahn closed (e.g. 01:50) returns {"monitors": []} — valid, not a failure."""
    assert parse_monitor({"data": {"monitors": []}}) == []
    assert parse_monitor({}) == []


def test_lines_without_departures_are_skipped() -> None:
    payload = {
        "data": {
            "monitors": [
                {"lines": [{"name": "U1", "towards": "Oberlaa", "departures": {"departure": []}}]}
            ]
        }
    }
    assert parse_monitor(payload) == []
