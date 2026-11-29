"""Adapter behaviour: DIVA -> RBL expansion, filtering, caching, failure path."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from app.sources.base import Source, StopRef
from app.sources.wienerlinien_ogd import WienerLinienOgd

FIX = Path(__file__).parent / "fixtures"
PAYLOAD = json.loads((FIX / "wl_nestroyplatz_night.json").read_text(encoding="utf-8"))
CSV = FIX / "haltepunkte_min.csv"


def make_adapter(handler, *, ttl_s: int = 30) -> WienerLinienOgd:
    source = Source(
        id="wl",
        kind="wienerlinien_ogd",
        label="Wiener Linien",
        options={"ttl_s": ttl_s, "min_interval_s": 0, "stop_csv": str(CSV)},
    )
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": "perron-test"}
    )
    return WienerLinienOgd(source, client=client, csv_path=CSV)


def station(diva: str = "60200916", lines: tuple[str, ...] = ()) -> StopRef:
    return StopRef(
        source_id="wl", stop_id=diva, name="Nestroyplatz", lines=lines, station_group=diva
    )


def test_search_finds_station_and_expands_platforms() -> None:
    adapter = make_adapter(lambda req: httpx.Response(200, json=PAYLOAD))
    refs = adapter.search_stops("nestroy")
    assert refs, "station search must find Nestroyplatz"
    assert refs[0].stop_id == "60200916"
    assert "5 platform" in refs[0].detail
    assert sorted(adapter._index.platforms("60200916")) == ["2395", "4114", "4115", "5708", "5709"]


def test_departures_poll_all_platform_rbls_of_a_station() -> None:
    seen: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params.get_list("stopId"))
        return httpx.Response(200, json=PAYLOAD)

    adapter = make_adapter(handler)
    res = adapter.departures([station()])
    assert res.ok
    assert sorted(seen[0]) == ["2395", "4114", "4115", "5708", "5709"]
    assert res.departures


def test_line_filter_and_rows() -> None:
    adapter = make_adapter(lambda req: httpx.Response(200, json=PAYLOAD))
    all_rows = adapter.departures([station()], max_rows=50).departures
    only_u1 = adapter.departures([station(lines=("U1",))], max_rows=50).departures
    assert only_u1 == []
    assert all_rows, "fixture must contain night-bus rows"
    assert {d.line for d in only_u1} == set()
    assert adapter.departures([station(lines=("N25",))], max_rows=50).departures


def test_second_call_is_served_from_cache() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=PAYLOAD)

    adapter = make_adapter(handler, ttl_s=60)
    adapter.departures([station()])
    adapter.departures([station()])
    assert len(calls) == 1


def test_upstream_error_is_not_raised() -> None:
    adapter = make_adapter(lambda req: httpx.Response(503))
    res = adapter.departures([station()])
    assert res.ok is False
    assert res.departures == []
    assert adapter.health()["ok"] is False


def test_unknown_station_without_csv_still_works() -> None:
    """A config that stores an RBL/DIVA directly must not explode."""
    adapter = make_adapter(lambda req: httpx.Response(200, json=PAYLOAD))
    ref = StopRef(source_id="wl", stop_id="5708", name="direct")
    res = adapter.departures([ref])
    assert res.ok
    assert res.departures


def test_horizon_filters_far_departures() -> None:
    """Deterministic: a synthetic payload, a fixed `now`."""
    now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=1)))
    payload = {
        "data": {
            "monitors": [
                {
                    "lines": [
                        {
                            "name": "U1",
                            "towards": "Oberlaa",
                            "type": "ptMetro",
                            "platform": "1",
                            "departures": {
                                "departure": [
                                    {
                                        "departureTime": {
                                            "timePlanned": "2030-01-01T12:05:00.000+0100",
                                            "timeReal": "2030-01-01T12:05:00.000+0100",
                                            "countdown": 5,
                                        }
                                    },
                                    {
                                        "departureTime": {
                                            "timePlanned": "2030-01-01T14:30:00.000+0100",
                                            "timeReal": "2030-01-01T14:30:00.000+0100",
                                            "countdown": 150,
                                        }
                                    },
                                ]
                            },
                        }
                    ]
                }
            ]
        }
    }
    adapter = make_adapter(lambda req: httpx.Response(200, json=payload))
    res = adapter.departures([station()], horizon_min=60, now=now)
    assert len(res.departures) == 1, "only the 12:05 train is inside a 60 min horizon"
    d = res.departures[0]
    assert d.line == "U1" and d.mode == "metro" and d.towards == "Oberlaa"
    assert d.minutes_until(now) == 5


def test_stop_index_retries_after_the_file_appears(tmp_path):
    """The app downloads the CSV in the background: an empty index must not stick."""
    from app.sources.wienerlinien_ogd import StopIndex

    csv_path = tmp_path / "haltepunkte.csv"
    index = StopIndex(csv_path)
    assert index.search("nestroy") == []  # file missing

    csv_path.write_text(CSV.read_text(encoding="utf-8-sig"), encoding="utf-8")
    hits = index.search("nestroy")
    assert hits and hits[0].stop_id == "60200916"
