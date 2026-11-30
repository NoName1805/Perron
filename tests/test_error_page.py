"""Errors are pages, not bare sentences.

A 403 used to answer `PlainTextResponse("Ungültige Anfrage …")` — the exact
thing the owner saw when a form lost its token. The handler now renders the
error template with a German sentence, a hint, the technical detail in small
type and two ways out. API paths keep answering JSON.
"""

from __future__ import annotations

import uuid

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}


@pytest.fixture()
def device(client, admin):
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "ERR-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {"schema": 3, "locale": "de", "pages": [{
            "id": "home", "name": "Home", "layout": "board",
            "widgets": [{"slot": "main", "type": "clock.time", "options": {}}],
        }]}
        device.config_version += 1
        db.commit()
    return client, device_id


def test_a_csrf_failure_is_a_readable_page(device):
    client, device_id = device

    response = client.post(f"/devices/{device_id}/theme", data={"mode": "dark"},
                           follow_redirects=False)

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert "Nicht erlaubt" in response.text
    assert "Zur Startseite" in response.text
    assert "Ungültige Anfrage" in response.text  # the technical detail, small


def test_an_unknown_path_is_a_page_not_json(client):
    response = client.get("/diese-seite-gibt-es-nicht")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "Seite nicht gefunden" in response.text


def test_the_api_still_answers_json(client):
    response = client.get("/api/stops", params={"q": "ab", "source": "nope"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert "error" in response.json()


def test_our_own_404_still_redirects_with_a_flash(device):
    """Device pages keep the dashboard flash; only bare errors are a page."""
    client, _device_id = device

    response = client.post(f"/devices/{uuid.uuid4()}/theme", data={"mode": "dark"},
                           headers=ORIGIN, follow_redirects=False)

    assert response.status_code == 303
    assert "/?err=" in response.headers["location"]