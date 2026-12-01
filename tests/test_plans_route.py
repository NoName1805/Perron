"""A route plan: start, destination, arrival — and the leave time it produces.

The form posts names; the backend resolves both stops, estimates the ride from
their distance (unless the user typed minutes) and stores walk + ride as the
lead the catch engine counts down with. The band then says "los um 18:19".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app import route
from app.db import session_scope
from app.models import Plan
from app.plans_service import band_for_device
from app.providers import geocode

ORIGIN = {"origin": "http://testserver"}
TZ = ZoneInfo("Europe/Vienna")
STOPS = (
    ("60200916", "Nestroyplatz", 48.2153, 16.3855),
    ("60200994", "Volkstheater", 48.2053, 16.3590),
    ("60201430", "Parlament", 48.2075, 16.3580),
)


@pytest.fixture(autouse=True)
def stop_list(monkeypatch):
    monkeypatch.setattr(geocode, "_stops", lambda: STOPS)


@pytest.fixture()
def device(client, admin):
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "ROUTE-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    return client, device_id


def _plans() -> list[Plan]:
    with session_scope() as db:
        return list(db.scalars(select(Plan)))


def _post(client, device_id: str, **data):
    payload = {"device_id": device_id, "title": "Zahnarzt", "arrive_by": "18:40",
               "origin": "Nestroyplatz", "destination": "Volkstheater",
               "walk_min": "8", "ride_min": ""}
    payload.update(data)
    return client.post("/plans", data=payload, headers=ORIGIN, follow_redirects=False)


def test_a_route_plan_stores_both_stops_and_the_split(device):
    client, device_id = device

    response = _post(client, device_id)

    assert response.status_code == 303
    assert "err=" not in response.headers["location"]
    plan = _plans()[-1]
    assert plan.stop_name == "Nestroyplatz"
    assert plan.dest_name == "Volkstheater"
    assert plan.dest_stop_id == "60200994"
    assert plan.walk_min == 8
    expected = route.ride_minutes(geocode.find_stop("Nestroyplatz"),
                                  geocode.find_stop("Volkstheater"))
    assert plan.ride_min == expected
    assert plan.lead_minutes == 8 + expected
    assert plan.mode == "leave_by"


def test_the_user_can_override_the_ride_estimate(device):
    client, device_id = device

    _post(client, device_id, ride_min="25")

    plan = _plans()[-1]
    assert plan.ride_min == 25
    assert plan.lead_minutes == 33


def test_the_band_says_when_to_leave_and_where_to(device):
    client, device_id = device
    _post(client, device_id)
    plan = _plans()[-1]

    now = datetime(2026, 12, 1, 18, 10, tzinfo=TZ)
    with session_scope() as db:
        band, evaluation, _plan = band_for_device(db, uuid.UUID(device_id), now=now)

    assert band is not None and evaluation is not None
    assert band["plan"]["dest"] == "Volkstheater"
    assert band["plan"]["origin"] == "Nestroyplatz"
    assert band["plan"]["leave_at"] == plan.leave_at.strftime("%H:%M")
    assert band["plan"]["ride_min"] == plan.ride_min
    assert evaluation.phase == "action"  # 9 minutes until you have to leave


def test_the_leave_time_is_arrival_minus_walk_and_ride(device):
    client, device_id = device
    _post(client, device_id, ride_min="20", walk_min="10")

    plan = _plans()[-1]
    assert plan.leave_at.strftime("%H:%M") == "18:10"


def test_an_unknown_destination_is_a_message_not_a_plan(device):
    client, device_id = device

    response = _post(client, device_id, destination="Hintertupfing")

    assert "err=" in response.headers["location"]
    assert "Ziel" in client.get(response.headers["location"]).text
    assert _plans() == []


def test_an_ambiguous_destination_names_the_candidates(device):
    client, device_id = device

    response = _post(client, device_id, destination="Volks")

    page = client.get(response.headers["location"]).text
    assert "Volkstheater" in page and "Volksoper" not in page  # only the fixture stops


def test_the_old_train_form_still_works(device):
    client, device_id = device

    response = client.post("/plans", data={
        "device_id": device_id, "title": "U1", "stop_id": "60200916",
        "stop_name": "Nestroyplatz", "line": "U1", "target_time": "18:40",
        "lead_minutes": "8",
    }, headers=ORIGIN, follow_redirects=False)

    assert response.status_code == 303
    assert "err=" not in response.headers["location"]
    plan = _plans()[-1]
    assert plan.mode == "catch"
    assert plan.line == "U1"
    assert plan.dest_name == ""
    assert plan.ride_min == 0
