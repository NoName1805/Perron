"""Page builder: station lines, the "refresh lines" button, widget targeting.

The line list is a cache of what the source said at the moment the station was
added, so it can go stale — and it used to be un-editable when it was non-empty.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}


def _widget(watch: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"slot": "main", "type": "transit.monitor",
            "options": {"rows": 3, "watch": watch or []}}


def _station(source: str = "svv", known: list[str] | None = None,
             lines: list[str] | None = None) -> dict[str, Any]:
    return {"source": source, "stop_id": "455080500", "label": "Hanusch-Platz",
            "station_group": None, "known_lines": known or [], "lines": lines or [],
            "rows": 3, "direction": ""}


@pytest.fixture()
def device_with_two_widgets(client, admin):
    """A claimed device whose page has two transit widgets (the second is 'main')."""
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": "PB-BOARD-0001"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]

    config = {
        "schema": 3, "locale": "de",
        "pages": [{
            "id": "home", "name": "Home", "layout": "board",
            "widgets": [_widget([_station("svv", ["4", "7"], ["4"])]),
                        _widget([_station("svv", ["4", "7"], [])])],
        }],
    }
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()
    return {"client": client, "device_id": device_id}


def _config(device_id: str) -> dict[str, Any]:
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        return device.config


def _station_of(device_id: str, widget: int, index: int = 0) -> dict[str, Any]:
    page = _config(device_id)["pages"][0]
    return page["widgets"][widget]["options"]["watch"][index]


def test_lines_merge_checkboxes_and_free_text(device_with_two_widgets):
    """A line discovery missed must still be selectable."""
    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    response = c.post(f"/devices/{dev}/page/home/station/0/lines",
                      data={"widget": "0", "lines": ["4", "7"], "lines_text": "9, 21",
                            "rows": "3", "direction": ""},
                      headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert _station_of(dev, 0)["lines"] == ["4", "7", "9", "21"]


def test_unchecking_everything_means_all_lines(device_with_two_widgets):
    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    c.post(f"/devices/{dev}/page/home/station/0/lines",
           data={"widget": "0", "lines_text": "", "rows": "2"},
           headers=ORIGIN, follow_redirects=False)
    entry = _station_of(dev, 0)
    assert entry["lines"] == []
    assert entry["rows"] == 2


def test_editing_the_second_widget_does_not_touch_the_first(device_with_two_widgets):
    """The form used to omit the widget index, so station 0 of widget 1 edited widget 0."""
    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    c.post(f"/devices/{dev}/page/home/station/0/lines",
           data={"widget": "1", "lines": ["7"], "lines_text": "", "rows": "5"},
           headers=ORIGIN, follow_redirects=False)

    assert _station_of(dev, 0)["lines"] == ["4"]      # untouched
    assert _station_of(dev, 0)["rows"] == 3
    assert _station_of(dev, 1)["lines"] == ["7"]
    assert _station_of(dev, 1)["rows"] == 5


def test_relearn_merges_new_lines_and_keeps_the_selection(device_with_two_widgets, monkeypatch):
    import app.routes_web as routes

    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    monkeypatch.setattr(routes, "_known_lines_for", lambda *a, **k: ["4", "7", "9", "21"])

    c.post(f"/devices/{dev}/page/home/station/0/relearn",
           data={"widget": "0"}, headers=ORIGIN, follow_redirects=False)

    entry = _station_of(dev, 0)
    assert entry["known_lines"] == ["4", "7", "9", "21"]
    assert entry["lines"] == ["4"]  # the user's tick survives a refresh


def test_relearn_never_drops_lines_it_cannot_rediscover(device_with_two_widgets, monkeypatch):
    import app.routes_web as routes

    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    monkeypatch.setattr(routes, "_known_lines_for", lambda *a, **k: [])

    c.post(f"/devices/{dev}/page/home/station/0/relearn",
           data={"widget": "0"}, headers=ORIGIN, follow_redirects=False)
    assert _station_of(dev, 0)["known_lines"] == ["4", "7"]


def test_station_add_uses_the_chosen_source(device_with_two_widgets, monkeypatch):
    """The source picker in the search box must reach the stored watch entry."""
    import app.routes_web as routes

    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    monkeypatch.setattr(routes, "_known_lines_for", lambda *a, **k: ["4"])

    c.post(f"/devices/{dev}/page/home/station/add",
           data={"widget": "1", "source": "svv", "stop_id": "455080501",
                 "label": "Salzburg Mirabellplatz", "station_group": ""},
           headers=ORIGIN, follow_redirects=False)

    added = _config(dev)["pages"][0]["widgets"][1]["options"]["watch"][-1]
    assert added["source"] == "svv"
    assert added["stop_id"] == "455080501"
    assert added["known_lines"] == ["4"]


def test_adding_the_same_station_twice_is_refused(device_with_two_widgets, monkeypatch):
    import app.routes_web as routes

    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]
    monkeypatch.setattr(routes, "_known_lines_for", lambda *a, **k: ["4"])

    data = {"widget": "1", "source": "svv", "stop_id": "60200916",
            "label": "Volkstheater", "station_group": ""}
    c.post(f"/devices/{dev}/page/home/station/add", data=data, headers=ORIGIN,
           follow_redirects=False)
    response = c.post(f"/devices/{dev}/page/home/station/add", data=data, headers=ORIGIN,
                      follow_redirects=False)

    assert "err=" in response.headers["location"]
    watch = _config(dev)["pages"][0]["widgets"][1]["options"]["watch"]
    assert [w["stop_id"] for w in watch].count("60200916") == 1


def test_a_slow_line_lookup_does_not_hold_the_request(device_with_two_widgets, monkeypatch):
    """The station is stored even when the adapter needs longer than the budget."""
    import time

    import app.routes_web as routes

    c, dev = device_with_two_widgets["client"], device_with_two_widgets["device_id"]

    def slow(*_a, **_k):
        time.sleep(0.5)
        return ["4"]

    monkeypatch.setattr(routes, "_known_lines_for", slow)
    monkeypatch.setattr(routes, "LINE_DISCOVERY_TIMEOUT_S", 0.05)

    started = time.monotonic()
    response = c.post(f"/devices/{dev}/page/home/station/add",
                      data={"widget": "1", "source": "svv", "stop_id": "60201430",
                            "label": "Parlament", "station_group": ""},
                      headers=ORIGIN, follow_redirects=False)
    elapsed = time.monotonic() - started

    assert response.status_code == 303
    assert elapsed < 0.4  # the request did not wait for the sleep
    watch = _config(dev)["pages"][0]["widgets"][1]["options"]["watch"]
    assert watch[-1]["stop_id"] == "60201430"
    assert watch[-1]["lines"] == []
    assert "Linien" in response.headers["location"]


def test_line_discovery_asks_for_a_bounded_window(monkeypatch):
    import app.routes_web as routes
    from app.runtime import runtime
    from app.sources.base import Result

    calls: list[tuple[int, int]] = []

    class Adapter:
        def departures(self, stops, *, horizon_min=60, max_rows=20, now=None):
            calls.append((horizon_min, max_rows))
            return Result(departures=[])

    monkeypatch.setitem(runtime.adapters, "wl", Adapter())
    assert routes._known_lines_for("wl", "60200916", None) == []
    assert calls == [(180, 60)]
