"""T4: the dashboard onboarding checklist.

A fresh account has no boards, so the card must lead with the first open step
(pairing) and link there. Once every step is done the card is gone.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}


def _first_open_step(html: str) -> str:
    """The `data-step` key of the first open (not-yet-done) checklist item."""
    match = re.search(r'class="step todo" data-step="(\w+)"', html)
    assert match, "onboarding card renders no open step"
    return match.group(1)


def _paired_device(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"ONBOARD-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post(
        "/enroll", data={"code": started["code"]}, headers=ORIGIN, follow_redirects=False
    )
    return response.headers["location"].split("?")[0].rsplit("/", 1)[1]


def test_fresh_account_sees_the_first_open_step(admin):
    response = admin.get("/")
    assert response.status_code == 200
    assert 'id="onboarding"' in response.text
    assert "Erste Schritte" in response.text
    # ordering, not just presence: pairing is the next thing to do
    assert _first_open_step(response.text) == "board"
    assert 'href="/enroll"' in response.text
    # completed steps are shown as ticks, not as tasks
    assert 'class="step done" data-step="account"' in response.text
    assert "✓" in response.text


def test_checklist_disappears_when_everything_is_done(admin):
    device_id = _paired_device(admin)
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.last_seen_at = datetime.now(UTC)
        device.config = {
            "schema": 3,
            "home": {"address": "Afrikanergasse 7, Wien", "stop_id": "60200916", "walk_min": 5},
            "pages": [{
                "id": "home", "name": "Home", "layout": "board",
                "widgets": [{"slot": "main", "type": "clock", "options": {}}],
            }],
        }
        device.config_version += 1
        db.commit()

    response = admin.get("/")
    assert response.status_code == 200
    assert 'id="onboarding"' not in response.text
    assert "Erste Schritte" not in response.text


def test_stale_board_keeps_the_wifi_step_open(admin):
    """A board that has not phoned home in 15 minutes must be called out."""
    _paired_device(admin)  # paired, but last_seen_at is still None

    response = admin.get("/")
    assert response.status_code == 200
    assert 'class="step todo" data-step="seen"' in response.text
    assert _first_open_step(response.text) == "seen"
