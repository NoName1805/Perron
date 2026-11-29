"""T3: empty states name what is missing and offer the next click.

A blank dashboard or an empty page must not be a dead end. Each empty state is
asserted on the rendered page, so a template change that drops the
call-to-action fails here.
"""

from __future__ import annotations

import uuid

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}


def _enroll(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"EMPTY-BOARD-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    return response.headers["location"].split("?")[0].rsplit("/", 1)[1]


def _set_config(device_id: str, config: dict) -> None:
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()


@pytest.fixture()
def device_id(admin) -> str:
    return _enroll(admin)


def test_dashboard_without_boards_offers_pairing(admin):
    response = admin.get("/")
    assert response.status_code == 200
    assert "Noch keine Boards" in response.text
    assert 'href="/enroll"' in response.text
    assert "Board koppeln" in response.text


def test_device_with_empty_config_offers_first_page(admin, device_id):
    _set_config(device_id, {})

    response = admin.get(f"/devices/{device_id}")
    assert response.status_code == 200  # no redirect to the dashboard
    assert "Noch keine Seite" in response.text
    assert 'href="#add-page"' in response.text
    assert "Erste Seite anlegen" in response.text
    assert f'action="/devices/{device_id}/page/new"' in response.text


def test_page_without_widgets_offers_the_widget_form(admin, device_id):
    _set_config(device_id, {
        "schema": 3,
        "pages": [{"id": "home", "name": "Home", "layout": "board", "widgets": []}],
    })

    response = admin.get(f"/devices/{device_id}")
    assert response.status_code == 200
    assert "Diese Seite hat noch keine Widgets" in response.text
    assert 'href="#add-widget"' in response.text
    assert "Widget hinzufügen" in response.text
    assert 'id="add-widget"' in response.text


def test_weather_without_place_points_at_the_place_search(admin, device_id):
    _set_config(device_id, {
        "schema": 3,
        "pages": [{
            "id": "home", "name": "Home", "layout": "board",
            "widgets": [{"slot": "main", "type": "weather.now", "options": {}}],
        }],
    })

    response = admin.get(f"/devices/{device_id}")
    assert response.status_code == 200
    assert "Kein Ort gewählt" in response.text
    assert "Ort suchen" in response.text
    assert 'id="geo-q-home-0"' in response.text


def test_leave_widget_without_deadline_points_at_the_field(admin, device_id):
    _set_config(device_id, {
        "schema": 3,
        "pages": [{
            "id": "home", "name": "Home", "layout": "board",
            "widgets": [{
                "slot": "main", "type": "plan.leave",
                "options": {"stop_id": "60200916", "walk_min": 10, "ride_min": 15},
            }],
        }],
    })

    response = admin.get(f"/devices/{device_id}")
    assert response.status_code == 200
    assert "Keine Deadline gesetzt" in response.text
    assert "Deadline eintragen" in response.text
    assert 'id="leave-need-by-home-0"' in response.text