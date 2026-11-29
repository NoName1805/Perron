"""Plans in the real pipeline: band on the frame, wake hint, sweeper."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import session_scope
from app.models import Device, Plan, PlanEvent
from app.runtime import runtime

ORIGIN = {"origin": "http://testserver"}
FOCUS_PAGE = {
    "schema": 3,
    "pages": [
        {
            "id": "catch",
            "name": "Catch",
            "layout": "focus",
            "widgets": [
                {"slot": "banner", "type": "plan.catch", "options": {}},
                {"slot": "main", "type": "transit.monitor", "options": {"watch": []}},
                {"slot": "footer", "type": "system.status", "options": {}},
            ],
        }
    ],
    "schedule": {"power": "usb", "refresh_s": 60},
    "locale": "de",
}


@pytest.fixture()
def paired(client, admin):
    """A claimed device with a plan.catch page, and its bearer token."""
    started = client.post("/api/v1/device/enroll", json={"hardware_id": "AA:BB:CC:00:11:22"}).json()
    response = client.post(
        "/enroll",
        data={"code": started["code"], "label": "Test"},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert response.status_code == 303
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]

    token = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()[
        "device_token"
    ]

    with session_scope() as db:
        device = db.get(Device, __import__("uuid").UUID(device_id))
        device.config = FOCUS_PAGE
        device.config_version += 1
        db.commit()

    return {"client": client, "device_id": device_id, "token": token}


def add_plan(device_id: str, *, minutes_ahead: int, lead: int = 9) -> str:
    """A plan whose target is `minutes_ahead` from now, in Vienna time."""
    now = runtime.now()
    target = now + timedelta(minutes=minutes_ahead)
    with session_scope() as db:
        device = db.get(Device, __import__("uuid").UUID(device_id))
        plan = Plan(
            device_id=device.id,
            created_by=device.user_id,
            title="Zahnarzt",
            source_id="wl",
            stop_id="60200916",
            stop_name="Nestroyplatz",
            line="U3",
            direction="",
            target_time=target.time().replace(second=0, microsecond=0),
            target_date=target.date() if target.date() != now.date() else None,
            lead_minutes=lead,
            warns_before_minutes=120,
        )
        db.add(plan)
        db.commit()
        return str(plan.id)


@pytest.fixture(autouse=True)
def no_live_feed(monkeypatch):
    """The engine must work (and tests must run) without touching the network."""
    import app.plans_service as service

    monkeypatch.setattr(service, "_departures_for", lambda plan, now: [])


def test_frame_reports_a_thirty_second_wake_while_on_the_clock(paired):
    add_plan(paired["device_id"], minutes_ahead=14)  # 14 - 9 = 5 min to go
    response = paired["client"].get(
        "/api/v1/device/frame", headers={"Authorization": f"Bearer {paired['token']}"}
    )
    assert response.status_code == 200
    assert len(response.content) == 26928
    assert response.headers["X-Next-Wake"] == "30"


def test_frame_wakes_slowly_when_only_approaching(paired):
    add_plan(paired["device_id"], minutes_ahead=50)  # go = 41 min
    response = paired["client"].get(
        "/api/v1/device/frame", headers={"Authorization": f"Bearer {paired['token']}"}
    )
    assert response.headers["X-Next-Wake"] == "60"


def test_band_changes_the_frame_bytes(paired):
    client, device_id, token = paired["client"], paired["device_id"], paired["token"]
    headers = {"Authorization": f"Bearer {token}"}
    idle = client.get("/api/v1/device/frame", headers=headers).content
    add_plan(device_id, minutes_ahead=14)
    active = client.get("/api/v1/device/frame", headers=headers).content
    assert idle != active  # the band is really painted


def test_heartbeat_reports_the_active_plan(paired):
    add_plan(paired["device_id"], minutes_ahead=14)
    payload = (
        paired["client"]
        .post(
            "/api/v1/device/heartbeat",
            headers={"Authorization": f"Bearer {paired['token']}"},
            json={"config_version": 2, "battery_mv": 4000},
        )
        .json()
    )
    assert payload["next_wake_s"] == 30
    assert payload["plan"]["phase"] == "action"
    assert payload["plan"]["title"] == "Zahnarzt"


def test_sweeper_logs_each_transition_once(paired):
    from app.plans_service import sweep

    plan_id = add_plan(paired["device_id"], minutes_ahead=14)
    with session_scope() as db:
        first = sweep(db)
    with session_scope() as db:
        second = sweep(db)
        events = db.scalar(
            select(func.count())
            .select_from(PlanEvent)
            .where(PlanEvent.plan_id == __import__("uuid").UUID(plan_id))
        )
        plan = db.get(Plan, __import__("uuid").UUID(plan_id))
        assert plan.last_phase == "action"
    assert [c for c in first if c[0] == plan_id]  # one transition logged
    assert not [c for c in second if c[0] == plan_id]  # and not re-logged
    assert events == 1


def test_completed_plan_disappears_from_the_board(paired):
    plan_id = add_plan(paired["device_id"], minutes_ahead=14)
    response = paired["client"].post(
        f"/plans/{plan_id}/done", headers=ORIGIN, follow_redirects=False
    )
    assert response.status_code == 303

    frame = paired["client"].get(
        "/api/v1/device/frame", headers={"Authorization": f"Bearer {paired['token']}"}
    )
    assert frame.headers["X-Next-Wake"] != "30"


def test_one_off_plan_expires_after_a_day(paired):
    import uuid as uuidlib
    from datetime import date

    from app.plans_service import sweep

    with session_scope() as db:
        device = db.get(Device, uuidlib.UUID(paired["device_id"]))
        plan = Plan(
            device_id=device.id,
            created_by=device.user_id,
            title="Flughafenbus",
            source_id="wl",
            stop_id="60200916",
            stop_name="Nestroyplatz",
            line="U3",
            direction="Simmering",
            target_time=__import__("datetime").time(6, 0),
            target_date=date(2026, 1, 1),
            lead_minutes=10,
            warns_before_minutes=60,
        )
        db.add(plan)
        db.commit()
        plan_id = plan.id

    with session_scope() as db:
        sweep(db)
        plan = db.get(Plan, plan_id)
        assert plan.is_active is False
