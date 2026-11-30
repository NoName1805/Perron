"""Geocoding without the network.

The provider is mostly HTTP, so the coverage gap hid the parsing and the
stop-picker logic — the parts that decide whether the board shows "Wien Hbf" or
a garbage row. `_mgate` and the live probe are mocked; nothing leaves the box.
"""

from __future__ import annotations

import httpx
import respx

from app.providers import geocode


def test_distance_is_in_the_right_ballpark():
    # Stephansplatz -> Wien Hbf, about three kilometres as the crow flies
    metres = geocode.distance_m(48.2085, 16.3721, 48.1850, 16.3760)
    assert 2200 < metres < 3600


def test_walking_never_returns_zero_minutes():
    assert geocode.walk_minutes(48.2085, 16.3721, 48.2085, 16.3721) == 1


def test_tidy_detail_splits_the_double_address():
    assert geocode.tidy_detail("1020 Wien, Afrikanergasse 7/1") == \
        "1020 Wien · Afrikanergasse 7/1"
    assert geocode.tidy_detail("Wien Hbf") == ""


def test_a_short_query_never_calls_the_gate(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(geocode, "_mgate", lambda req: calls.append(req) or {})

    assert geocode.addresses("ab") == []
    assert calls == []


def test_addresses_parse_locations_and_drop_broken_rows(monkeypatch):
    payload = {"match": {"locL": [
        {"name": "1020 Wien, Afrikanergasse 7", "type": "A",
         "crd": {"x": 16370000, "y": 48200000}},
        {"name": "Wien Hbf", "type": "S", "crd": {"x": 16375000, "y": 48185000}},
        {"name": "Kaputt", "type": "P", "crd": {"x": "nein", "y": 1}},
        {"name": "", "type": "P", "crd": {"x": 1, "y": 1}},
    ]}}
    monkeypatch.setattr(geocode, "_mgate", lambda req: payload)

    places = geocode.addresses("Afrikanergasse 7")

    assert [p.kind for p in places] == ["address", "stop"]
    assert places[0].name == "1020 Wien, Afrikanergasse 7"
    assert places[0].detail == "1020 Wien · Afrikanergasse 7"
    assert places[1].lat == 48.185 and places[1].lon == 16.375


def test_a_dead_gate_is_an_empty_list(monkeypatch):
    def boom(_req):
        raise RuntimeError("down")

    monkeypatch.setattr(geocode, "_mgate", boom)
    assert geocode.addresses("Afrikanergasse 7") == []


def test_nearest_stops_sorts_by_distance(monkeypatch):
    monkeypatch.setattr(geocode, "_stops", lambda: (
        ("1", "Nah", 48.2085, 16.3721),
        ("2", "Weit", 48.3000, 16.4000),
        ("3", "Mittel", 48.2200, 16.3800),
    ))

    rows = geocode.nearest_stops(48.2085, 16.3721, limit=2)

    assert [row["stop_id"] for row in rows] == ["1", "3"]
    assert rows[0]["distance_m"] <= rows[1]["distance_m"]
    assert rows[0]["walk_min"] >= 1


def test_nearest_stops_without_the_ogd_file_is_empty(monkeypatch):
    monkeypatch.setattr(geocode, "_stops", lambda: ())
    assert geocode.nearest_stops(48.2, 16.3) == []


def _near() -> list[dict]:
    return [
        {"stop_id": "1", "name": "Pseudo", "lat": 48.2, "lon": 16.3,
         "distance_m": 10, "walk_min": 1},
        {"stop_id": "2", "name": "Echt", "lat": 48.2, "lon": 16.3,
         "distance_m": 20, "walk_min": 1},
    ]


def test_the_live_probe_picks_the_platform_that_answers(monkeypatch):
    monkeypatch.setattr(geocode, "nearest_stops", lambda *_a, **_k: _near())
    payload = {"data": {"monitors": [
        {"locationStop": {"properties": {"attributes": {"rbl": 2}}}},
    ]}}

    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=geocode.LIVE_MONITOR_URL).mock(
            return_value=httpx.Response(200, json=payload))
        chosen = geocode.nearest_live_stop(48.2, 16.3)

    assert chosen["stop_id"] == "2"


def test_a_failed_probe_falls_back_to_geometry(monkeypatch):
    monkeypatch.setattr(geocode, "nearest_stops", lambda *_a, **_k: _near())

    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=geocode.LIVE_MONITOR_URL).mock(
            side_effect=httpx.ConnectError("offline"))
        chosen = geocode.nearest_live_stop(48.2, 16.3)

    assert chosen["stop_id"] == "1"


def test_no_stops_at_all_is_none(monkeypatch):
    monkeypatch.setattr(geocode, "nearest_stops", lambda *_a, **_k: [])
    assert geocode.nearest_live_stop(48.2, 16.3) is None