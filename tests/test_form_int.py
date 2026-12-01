"""Form numbers are clamped, never a 500.

Every option that is a number (widget index, rows, days, dwell, offset, chance,
walk/ride minutes, plan lead time) used to be `int(form.get(...))`: a hand-edited
or replayed form with `rows=abc` answered a 500 for the whole request. The
`_form_int` helper parses, clamps and falls back; these tests drive the real
endpoints with junk and assert a redirect plus a sane stored value.

The last test is a source guard: a new endpoint that parses a form number by
hand should fail the suite, not wait for someone to type letters into it.
"""

from __future__ import annotations

import copy
import re
import uuid
from pathlib import Path

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def board(client, admin):
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "INT-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    config = {"schema": 3, "locale": "de", "pages": [{
        "id": "home", "name": "Home", "layout": "tiles", "widgets": [
            {"slot": "tile1", "type": "transit.monitor",
             "options": {"rows": 3, "watch": [
                 {"source": "wl", "stop_id": "60200916", "label": "Nestroyplatz",
                  "station_group": None, "lines": [], "known_lines": [], "rows": 3}]}},
            {"slot": "tile2", "type": "countdown",
             "options": {"date": "2026-12-24", "label": "Weihnachten"}},
            {"slot": "tile3", "type": "egg", "options": {"chance": 15}},
            {"slot": "tile4", "type": "weather.days",
             "options": {"place": "Wien", "lat": 48.2, "lon": 16.37, "days": 3}},
            {"slot": "footer", "type": "activity.today", "options": {"offset": 0}},
        ],
    }]}
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()
    return client, device_id


def _options(device_id: str, slot: str) -> dict:
    with session_scope() as db:
        widgets = db.get(Device, uuid.UUID(device_id)).config["pages"][0]["widgets"]
    return next(w["options"] for w in widgets if w["slot"] == slot)


def _post(client, device_id: str, path: str, data: dict):
    return client.post(f"/devices/{device_id}/page/home/{path}", data=data,
                       headers=ORIGIN, follow_redirects=False)


def test_a_junk_widget_index_is_a_message_not_a_500(board):
    client, device_id = board

    response = _post(client, device_id, "countdown", {"widget": "abc", "date": "2026-01-01"})

    assert response.status_code == 303
    assert "err=" in response.headers["location"]


def test_a_junk_chance_falls_back_to_the_default(board):
    client, device_id = board

    response = _post(client, device_id, "egg", {"widget": "2", "chance": "viel"})

    assert response.status_code == 303
    assert _options(device_id, "tile3")["chance"] == 15


def test_a_chance_out_of_range_is_clamped(board):
    client, device_id = board

    _post(client, device_id, "egg", {"widget": "2", "chance": "900"})

    assert _options(device_id, "tile3")["chance"] == 100


def test_a_junk_activity_offset_falls_back(board):
    client, device_id = board

    response = _post(client, device_id, "activity", {"widget": "4", "offset": "-3"})

    assert response.status_code == 303
    assert _options(device_id, "footer")["offset"] == 0


def test_a_junk_rows_value_keeps_three_rows(board):
    client, device_id = board

    response = _post(client, device_id, "station/0/lines", {"widget": "0", "rows": "zehn"})

    assert response.status_code == 303
    assert _options(device_id, "tile1")["watch"][0]["rows"] == 3


def test_a_junk_days_value_keeps_three(board):
    client, device_id = board

    response = _post(client, device_id, "place",
                     {"widget": "3", "days": "viele", "place": "Wien"})

    assert response.status_code == 303
    assert _options(device_id, "tile4")["days"] == 3


def test_a_junk_dwell_keeps_the_default(board):
    client, device_id = board

    response = client.post(f"/devices/{device_id}/rotation",
                           data={"dwell_s": "nie"}, headers=ORIGIN,
                           follow_redirects=False)

    assert response.status_code == 303
    with session_scope() as db:
        config = copy.deepcopy(db.get(Device, uuid.UUID(device_id)).config)
    assert config["rotation"]["dwell_s"] == 60


def test_a_junk_station_widget_index_changes_nothing(board):
    client, device_id = board
    before = len(_options(device_id, "tile1")["watch"])

    response = _post(client, device_id, "station/add",
                     {"widget": "abc", "source": "wl", "stop_id": "60200994"})

    assert response.status_code == 303
    assert "err=" in response.headers["location"]
    assert len(_options(device_id, "tile1")["watch"]) == before


def test_a_junk_plan_lead_time_does_not_500(board):
    client, device_id = board

    response = client.post("/plans", data={
        "device_id": device_id, "title": "Zahnarzt", "target_time": "18:40",
        "stop_id": "60200916", "lead_minutes": "viel", "warns_before": "auch viel",
    }, headers=ORIGIN, follow_redirects=False)

    assert response.status_code == 303
    assert "err=" not in response.headers["location"]


def test_no_endpoint_parses_a_form_number_by_hand():
    """The helper is the only way; this fails when a new raw `int(form.get())` lands."""
    source = (ROOT / "app/routes_web.py").read_text()
    offenders = [
        line.strip() for line in source.splitlines()
        if re.search(r"\bint\((?:str\()?form\.get\(", line)
    ]
    assert offenders == [], offenders