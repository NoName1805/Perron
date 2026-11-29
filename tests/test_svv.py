"""Salzburg HAFAS HAMM: parsing the recorded payload, and the adapter contract.

The fixture is a real response recorded 2026-11-23 from
`fahrplan.salzburg-verkehr.at/hamm/gate` (ext `WEBAPP.1`). No test touches the
network: the adapter runs against an httpx MockTransport that replays it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.sources.base import Source, StopRef
from app.sources.salzburg_svv import (
    SalzburgSvv,
    _dt,
    line_for,
    mode_for,
    parse_locations,
    parse_station_board,
)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "svv_hamm.json").read_text())
TZ = ZoneInfo("Europe/Vienna")


# --------------------------------------------------------------------- parsing
def test_parse_station_board_reads_realtime_and_platform():
    deps = parse_station_board(FIXTURE["stationBoard"], source_id="svv")
    assert len(deps) == 6

    first = deps[0]
    assert first.line == "4"
    assert first.mode == "bus"          # catOutL "Obus"
    assert first.towards == "Mayrwies"
    assert first.planned == datetime(2026, 11, 23, 10, 31, tzinfo=TZ)
    assert first.real == datetime(2026, 11, 23, 10, 36, tzinfo=TZ)
    assert first.platform == "B"
    assert first.is_realtime is True
    assert first.extra["realtime"] is True
    assert first.extra["jid"]


def test_parse_station_board_is_sorted_by_time():
    deps = parse_station_board(FIXTURE["stationBoard"], source_id="svv")
    assert deps == sorted(deps, key=lambda d: d.when)


def test_planned_without_prediction_is_not_realtime():
    res = {
        "common": {"prodL": [{"name": "Stadtbus 27", "number": "27", "catOutL": "Stadtbus"}]},
        "jnyL": [{
            "date": "20261123", "dirTxt": "Unipark Nonntal",
            "prodL": [{"prodX": 0}],
            "stbStop": {"dTimeS": "103700", "dPltfS": {"txt": "B"}},
        }],
    }
    dep = parse_station_board(res, source_id="svv")[0]
    assert dep.real is None
    assert dep.is_realtime is False
    assert dep.platform == "B"


def test_cancelled_journey_is_flagged():
    res = {
        "common": {"prodL": [{"name": "Obus 1", "number": "1", "catOutL": "Obus"}]},
        "jnyL": [{
            "date": "20261123", "dirTxt": "Kleßheim", "status": "CANCELLED",
            "prodL": [{"prodX": 0}],
            "stbStop": {"dTimeS": "104000", "dProgType": "CANCELLED"},
        }],
    }
    dep = parse_station_board(res, source_id="svv")[0]
    assert dep.cancelled is True
    assert dep.is_realtime is False


def test_parse_locations_keeps_stations_only():
    stops = parse_locations(FIXTURE["locMatch"], source_id="svv")
    assert [s.stop_id for s in stops] == ["455080500", "430325800", "460611800", "444765900"]
    assert stops[0].name == "Salzburg Ferdinand-Hanusch-Platz"
    assert stops[0].detail == "IBNR 455080500"
    assert stops[0].station_group is None


def test_parse_locations_drops_pois_and_addresses():
    res = {"match": {"locL": [
        {"type": "S", "name": "Station", "extId": "1"},
        {"type": "P", "name": "POI", "extId": "2"},
        {"type": "A", "name": "Address", "extId": "3"},
    ]}}
    assert [s.stop_id for s in parse_locations(res, source_id="svv")] == ["1"]


@pytest.mark.parametrize(
    ("product", "mode"),
    [
        # the real payload puts the category in prodCtx.catOutL
        ({"prodCtx": {"catOutL": "Obus"}, "name": "Obus 4"}, "bus"),
        ({"prodCtx": {"catOutL": "Stadtbus"}, "name": "Stadtbus 27"}, "bus"),
        ({"prodCtx": {"catOutL": "Regionalbus"}, "name": "Regionalbus 180"}, "bus"),
        ({"prodCtx": {"catOutL": "Straßenbahn"}, "name": "Straßenbahn 1"}, "tram"),
        ({"prodCtx": {"catOutL": "S-Bahn"}, "name": "S3"}, "train"),
        ({"prodCtx": {"catOutL": "Zug"}, "name": "REX21"}, "train"),
        ({"prodCtx": {"catOutL": "WESTbahn"}, "name": "WB 963"}, "train"),
        ({"prodCtx": {"catOutL": "ICE"}, "name": "ICE 1214"}, "train"),
        ({"prodCtx": {"catOutL": "U-Bahn"}, "name": "U1"}, "metro"),
        # top-level as a fallback, and name hints when there is no category
        ({"catOutL": "Zug", "name": "IC 547"}, "train"),
        ({"name": "S-Bahn 3"}, "train"),
        ({"name": "Unbekannt"}, "other"),
    ],
)
def test_mode_mapping(product, mode):
    assert mode_for(product) == mode


@pytest.mark.parametrize(
    ("product", "line"),
    [
        ({"prodCtx": {"line": "S3"}, "name": "S3"}, "S3"),
        ({"prodCtx": {"line": "REX21"}, "name": "REX21"}, "REX21"),
        ({"prodCtx": {"line": "4", "lineHidden": False}, "name": "Obus 4"}, "4"),
        # WESTbahn hides its line ("xxx"), so the printed name is the only option
        ({"prodCtx": {"line": "xxx", "lineHidden": True}, "name": "WB 963"}, "WB 963"),
        ({"number": "17"}, "17"),
    ],
)
def test_line_naming(product, line):
    assert line_for(product) == line


def test_dt_handles_short_and_invalid_input():
    assert _dt(None, "103100") is None
    assert _dt("20261123", None) is None
    assert _dt("2026", "103100") is None
    assert _dt("20261323", "103100") is None  # month 13
    assert _dt("20261123", "1031") is not None  # HHMM is accepted
    assert _dt("20261123", "103100") == datetime(2026, 11, 23, 10, 31, tzinfo=TZ)


# --------------------------------------------------------------------- adapter
def _mock_transport(calls: list[dict], *, board: dict | None = None):
    board = board or FIXTURE["stationBoard"]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        out = []
        for frame in body["svcReqL"]:
            if frame["meth"] == "StationBoard":
                out.append({"meth": "StationBoard", "res": board})
            elif frame["meth"] == "LocMatch":
                out.append({"meth": "LocMatch", "res": FIXTURE["locMatch"]})
            else:
                out.append({"meth": frame["meth"], "err": "unsupported"})
        return httpx.Response(200, json={"err": "OK", "svcResL": out, "ver": "1.98"})

    return httpx.MockTransport(handler)


def make_adapter(calls: list[dict], **opts):
    source = Source(
        id="svv", kind="salzburg_svv", label="Salzburg Verkehr",
        options={"ttl_s": 60, "min_interval_s": 0, **opts},
    )
    client = httpx.Client(transport=_mock_transport(calls),
                          headers={"User-Agent": "perron-test"})
    return SalzburgSvv(source, client=client)


def test_envelope_matches_the_discovered_protocol():
    calls: list[dict] = []
    adapter = make_adapter(calls)
    adapter.departures([StopRef(source_id="svv", stop_id="455080500", name="X")],
                       now=datetime(2026, 11, 23, 10, 35, tzinfo=TZ))

    body = calls[0]
    assert body["ext"] == "WEBAPP.1"          # `vs_svv` is rejected by the gate
    assert body["auth"] == {"type": "AID", "aid": "nextgen"}
    assert body["client"]["id"] == "HAFAS" and body["client"]["type"] == "WEB"
    assert body["ver"] == "1.98" and body["lang"] == "deu"
    assert body["formatted"] is False

    frame = body["svcReqL"][0]
    assert frame["meth"] == "StationBoard"
    assert frame["req"]["type"] == "DEP"
    assert frame["req"]["stbLoc"] == {"extId": "455080500"}
    assert frame["req"]["date"] == "20261123"
    assert frame["req"]["time"] == "103500"


def test_departures_are_filtered_by_horizon_and_lines():
    calls: list[dict] = []
    adapter = make_adapter(calls)
    now = datetime(2026, 11, 23, 10, 35, tzinfo=TZ)

    everything = adapter.departures([StopRef(source_id="svv", stop_id="455080500", name="X")],
                                    horizon_min=180, max_rows=20, now=now)
    assert everything.ok is True
    assert {d.line for d in everything.departures} == {"4", "7", "1", "27", "17", "22"}

    only_obus = adapter.departures(
        [StopRef(source_id="svv", stop_id="455080500", name="X", lines=("4", "7"))],
        horizon_min=180, max_rows=20, now=now,
    )
    assert {d.line for d in only_obus.departures} == {"4", "7"}

    soon = adapter.departures([StopRef(source_id="svv", stop_id="455080500", name="X")],
                              horizon_min=5, max_rows=20, now=now)
    assert soon.departures and all(d.when <= now + timedelta(minutes=5) for d in soon.departures)


def test_second_call_is_served_from_cache():
    calls: list[dict] = []
    adapter = make_adapter(calls)
    now = datetime(2026, 11, 23, 10, 35, tzinfo=TZ)
    stop = StopRef(source_id="svv", stop_id="455080500", name="X")

    adapter.departures([stop], now=now)
    adapter.departures([stop], now=now)
    assert len(calls) == 1  # the second minute-window is cached


def test_search_stops_returns_stoprefs():
    calls: list[dict] = []
    adapter = make_adapter(calls)
    stops = adapter.search_stops("Ferdinand-Hanusch-Platz", limit=3)
    assert stops and stops[0].stop_id == "455080500"
    assert stops[0].source_id == "svv"
    assert len(stops) <= 3


def test_gate_error_becomes_a_source_error_not_a_crash():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"err": "HAMM", "hammError": "bad request"})

    source = Source(id="svv", kind="salzburg_svv", label="Salzburg Verkehr",
                    options={"ttl_s": 60, "min_interval_s": 0})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = SalzburgSvv(source, client=client)

    result = adapter.departures([StopRef(source_id="svv", stop_id="1", name="X")])
    assert result.ok is False
    assert "gate error" in (result.error or "")
    assert adapter.health()["ok"] is False


def test_board_window_follows_the_requested_horizon():
    """Line discovery needs a wide window; a board needs a narrow one."""
    calls: list[dict] = []
    adapter = make_adapter(calls)
    now = datetime(2026, 11, 23, 10, 35, tzinfo=TZ)

    adapter.departures([StopRef(source_id="svv", stop_id="455080500", name="X")],
                       horizon_min=360, max_rows=80, now=now)
    req = calls[0]["svcReqL"][0]["req"]
    assert req["dur"] == 360
    assert req["maxJny"] == 120          # capped: discovery must stay cheap

    calls.clear()
    adapter.departures([StopRef(source_id="svv", stop_id="455080500", name="X")],
                       horizon_min=10, max_rows=8, now=now)
    req = calls[0]["svcReqL"][0]["req"]
    assert req["dur"] == 60              # floor
    assert req["maxJny"] == 40


# --------------------------------------------------- trains (VAO covers ÖBB)
TRAINS = json.loads((Path(__file__).parent / "fixtures" / "vao_trains.json").read_text())


def test_salzburg_hbf_has_trains_and_buses():
    deps = parse_station_board(TRAINS["salzburgHbf"], source_id="svv")
    modes = {d.mode for d in deps}
    assert "train" in modes and "bus" in modes
    lines = {d.line for d in deps}
    assert {"S3", "REX21"} <= lines


def test_wien_hbf_classifies_metro_tram_train_bus():
    deps = parse_station_board(TRAINS["wienHbf"], source_id="svv")
    by_line = {(d.line, d.mode) for d in deps}
    assert ("U1", "metro") in by_line
    assert ("18", "tram") in by_line or ("O", "tram") in by_line
    assert any(mode == "train" and line.startswith(("ICE", "IC", "REX", "RJ"))
               for line, mode in by_line)
    assert any(mode == "bus" for _line, mode in by_line)


def test_long_distance_train_is_a_train_and_keeps_its_number():
    deps = parse_station_board(TRAINS["wienHbf"], source_id="svv")
    ice = next(d for d in deps if d.towards == "Stuttgart Hauptbahnhof")
    assert ice.mode == "train"
    assert ice.line == "ICE 1214"
    assert ice.platform == "7"


def test_westbahn_hides_its_line_but_not_its_name():
    deps = parse_station_board(TRAINS["salzburgHbf"], source_id="svv")
    wb = [d for d in deps if d.towards == "Wien Westbahnhof"]
    if wb:  # not every 3 h window contains one
        assert wb[0].mode == "train"
        assert wb[0].line.startswith("WB")
