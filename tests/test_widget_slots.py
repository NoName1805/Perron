"""T5: drag a widget to another slot on the layout map.

The device page draws the page's layout as a scaled map; app.js drags a filled
cell onto another one and POSTs the new slot. The endpoint is the part that can
be tested offline, so this file covers it: an empty slot takes the widget, an
occupied slot swaps the two (documented behaviour, never an overwrite), and a
slot that the layout does not have is refused without touching the config.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.db import session_scope
from app.models import Device
from app.render.page import LAYOUTS, expand_slots

ORIGIN = {"origin": "http://testserver"}
STATIC = Path(__file__).resolve().parent.parent / "app" / "static"

# "tiles" has four equal cells plus a footer — two free cells to drag onto.
LAYOUT = "tiles"
WIDGETS = [
    {"slot": "tile1", "type": "clock.time", "options": {}},
    {"slot": "tile2", "type": "countdown", "options": {"date": "2026-12-24"}},
]


def _enroll(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"SLOT-BOARD-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    return response.headers["location"].split("?")[0].rsplit("/", 1)[1]


def _config(device_id: str) -> dict:
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        return {
            "config": device.config,
            "version": device.config_version,
        }


def _slots(device_id: str) -> list[str]:
    return [w["slot"] for w in _config(device_id)["config"]["pages"][0]["widgets"]]


@pytest.fixture()
def device_id(admin) -> str:
    device_id = _enroll(admin)
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {
            "schema": 3,
            "locale": "de",
            "schedule": {"power": "battery", "refresh_s": 300},
            "rotation": {"enabled": False, "dwell_s": 60},
            "pages": [{"id": "home", "name": "Küche", "layout": LAYOUT,
                       "widgets": [dict(w) for w in WIDGETS]}],
        }
        device.config_version += 1
        db.commit()
    return device_id


def _slot_url(device_id: str, index: int) -> str:
    return f"/devices/{device_id}/page/home/widget/{index}/slot"


def test_device_page_draws_the_layout_map(admin, device_id):
    response = admin.get(f"/devices/{device_id}")
    assert response.status_code == 200

    assert 'class="slot-map"' in response.text
    # every cell the renderer draws is a cell of the map: the freed bottom row
    # has grown into the two taken tiles, so there is no free cell left
    drawn = expand_slots(LAYOUTS[LAYOUT], WIDGETS)
    for name in drawn:
        assert f'data-slot="{name}"' in response.text
    assert 'data-slot="footer"' not in response.text
    # the two widgets are the draggable ones, and they point at their index
    assert 'data-widget="0"' in response.text
    assert 'data-widget="1"' in response.text
    assert response.text.count('draggable="true"') == len(WIDGETS)
    assert response.text.count(">frei<") == len(drawn) - len(WIDGETS)


def test_the_stylesheet_and_script_carry_the_map(client):
    """The handlers live in a file, not inline: the CSP forbids inline scripts."""
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "dragstart" in script
    assert "dragover" in script
    assert '"drop"' in script
    assert "slot-map" in script
    assert ".slot-map" in (STATIC / "style.css").read_text(encoding="utf-8")


def test_move_to_a_free_slot_bumps_the_version(admin, device_id):
    before = _config(device_id)

    response = admin.post(_slot_url(device_id, 0), data={"slot": "tile3"}, headers=ORIGIN,
                          follow_redirects=False)
    assert response.status_code == 303
    assert "err=" not in response.headers["location"]

    after = _config(device_id)
    assert _slots(device_id) == ["tile3", "tile2"]
    assert after["config"]["pages"][0]["widgets"][0]["type"] == "clock.time"
    assert after["version"] == before["version"] + 1


def test_an_occupied_slot_swaps_the_two_widgets(admin, device_id):
    """Documented choice: dropping onto a filled cell swaps, it never deletes."""
    before = _config(device_id)

    response = admin.post(_slot_url(device_id, 0), data={"slot": "tile2"}, headers=ORIGIN,
                          follow_redirects=False)
    assert response.status_code == 303
    assert "err=" not in response.headers["location"]

    # the widget that was in tile2 is still on the page, now in tile1
    assert _slots(device_id) == ["tile2", "tile1"]
    assert _config(device_id)["version"] == before["version"] + 1


def test_an_unknown_slot_is_refused_without_writing(admin, device_id):
    before = _config(device_id)

    response = admin.post(_slot_url(device_id, 0), data={"slot": "tile9"}, headers=ORIGIN,
                          follow_redirects=False)
    assert response.status_code == 303
    assert "err=" in response.headers["location"]

    after = _config(device_id)
    assert _slots(device_id) == ["tile1", "tile2"]  # unchanged
    assert after["version"] == before["version"]  # nothing was saved


def test_a_slot_from_another_layout_is_refused(admin, device_id):
    """`main` is a real slot — but not in this page's layout."""
    response = admin.post(_slot_url(device_id, 0), data={"slot": "main"}, headers=ORIGIN,
                          follow_redirects=False)
    assert "err=" in response.headers["location"]
    assert _slots(device_id) == ["tile1", "tile2"]


def test_a_widget_index_that_does_not_exist_is_refused(admin, device_id):
    response = admin.post(_slot_url(device_id, 7), data={"slot": "tile3"}, headers=ORIGIN,
                          follow_redirects=False)
    assert response.status_code == 303
    assert "err=" in response.headers["location"]
    assert _slots(device_id) == ["tile1", "tile2"]


def test_dropping_a_widget_on_its_own_slot_is_a_no_op(admin, device_id):
    before = _config(device_id)
    response = admin.post(_slot_url(device_id, 0), data={"slot": "tile1"}, headers=ORIGIN,
                          follow_redirects=False)
    assert response.status_code == 303
    assert "msg=" in response.headers["location"]
    assert _config(device_id)["version"] == before["version"]
