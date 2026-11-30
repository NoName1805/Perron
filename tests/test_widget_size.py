"""T6: resize a widget by choosing a bigger cell of the layout.

Every widget on the device page carries a "Größe" control: a dropdown of the
current layout's slots, each labelled with the pixel size the renderer will use
("tile1 — 396 × 118 px"). Picking one posts the existing `…/widget/{i}/slot`
endpoint, so a free cell moves the widget and a filled one swaps.

The sizes must come from `LAYOUTS` — the test patches an entry and checks the
patched number reaches the HTML, which a hard-coded string would not survive.
When the layout has no free cell left, the control says so and names a roomier
layout instead of pretending a slot is available.
"""

from __future__ import annotations

import re
import uuid

import pytest

from app.db import session_scope
from app.models import Device
from app.render.canvas import Rect
from app.render.page import LAYOUTS, expand_slots

ORIGIN = {"origin": "http://testserver"}

LAYOUT = "tiles"
# two of the four equal cells are taken, so two are still free
WIDGETS = [
    {"slot": "tile1", "type": "clock.time", "options": {}},
    {"slot": "tile2", "type": "countdown", "options": {"date": "2026-12-24"}},
]


def _enroll(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"SIZE-BOARD-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    return response.headers["location"].split("?")[0].rsplit("/", 1)[1]


def _put_config(device_id: str, layout: str, widgets: list[dict]) -> None:
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {
            "schema": 3,
            "locale": "de",
            "schedule": {"power": "battery", "refresh_s": 300},
            "rotation": {"enabled": False, "dwell_s": 60},
            "pages": [{"id": "home", "name": "Küche", "layout": layout,
                       "widgets": [dict(w) for w in widgets]}],
        }
        device.config_version += 1
        db.commit()


def _size_blocks(html: str) -> list[str]:
    """Per widget: the "Größe" help line plus its dropdown, in page order."""
    return [chunk.split('<div class="widget-options"', 1)[0]
            for chunk in html.split('<p class="help size-picker"')[1:]]


@pytest.fixture()
def device_id(admin) -> str:
    device_id = _enroll(admin)
    _put_config(device_id, LAYOUT, WIDGETS)
    return device_id


def test_the_control_lists_every_slot_with_its_pixel_size(admin, device_id):
    html = admin.get(f"/devices/{device_id}").text

    block = _size_blocks(html)[0]
    # the control is labelled in German and lists the cells the renderer draws:
    # the two free cells of the bottom row grow into the taken ones above them
    assert "Größe" in block
    drawn = expand_slots(LAYOUTS[LAYOUT], WIDGETS)
    assert len(drawn) == 2
    for name, rect in drawn.items():
        # the label is the slot plus the size the renderer will give that cell
        assert f"{name} — {rect.w} × {rect.h} px" in block, name
    # 396 × 272 px is the grown tiles cell: half the panel, full height
    assert "tile1 — 396 × 272 px (aktuell)" in block
    # a taken cell says so, a free one says it is free
    assert "tile2 — 396 × 272 px (belegt — wird getauscht)" in block
    # and the widget's own size is spelled out next to the dropdown
    assert re.search(r"396 × 272 px</span>\s*\(tile1\)", block)


def test_the_pixel_sizes_are_read_from_layouts(admin, device_id, monkeypatch):
    """A patched LAYOUTS entry must show up — proof the numbers are not typed in."""
    # leave a gap between the rows so the footer stays a free cell of its own
    monkeypatch.setitem(LAYOUTS["board"], "main", Rect(0, 0, 700, 200))
    _put_config(device_id, "board", [{"slot": "main", "type": "clock.time", "options": {}}])

    block = _size_blocks(admin.get(f"/devices/{device_id}").text)[0]

    assert "main — 700 × 200 px (aktuell)" in block
    assert "footer — 792 × 36 px (frei)" in block


def test_every_widget_gets_its_own_control(admin, device_id):
    html = admin.get(f"/devices/{device_id}").text

    blocks = _size_blocks(html)
    assert len(blocks) == len(WIDGETS)
    assert 'id="size-0"' in blocks[0] and 'id="size-1"' in blocks[1]
    # each dropdown posts the same endpoint the drag & drop map uses
    for index in range(len(WIDGETS)):
        assert f'action="/devices/{device_id}/page/home/widget/{index}/slot"' in blocks[index]


def test_picking_another_cell_resizes_the_widget(admin, device_id):
    response = admin.post(f"/devices/{device_id}/page/home/widget/1/slot",
                          data={"slot": "tile4"}, headers=ORIGIN,
                          follow_redirects=False)
    assert response.status_code == 303
    assert "err=" not in response.headers["location"]

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        widgets = device.config["pages"][0]["widgets"]
    assert [w["slot"] for w in widgets] == ["tile1", "tile4"]


def test_no_free_cell_points_at_a_roomier_layout(admin, device_id):
    """`board` has two cells; fill both and the only way up is another layout."""
    _put_config(device_id, "board", [
        {"slot": "main", "type": "transit.monitor", "options": {}},
        {"slot": "footer", "type": "clock.time", "options": {}},
    ])

    html = admin.get(f"/devices/{device_id}").text

    assert "keinen freien Platz mehr" in html
    biggest = LAYOUTS["fullscreen"]["main"]
    assert f"{biggest.w} × {biggest.h} px" in html  # 792 × 272 px, from LAYOUTS
    assert 'class="mono">fullscreen<' in html  # the suggestion is a real layout


def test_a_layout_without_a_bigger_cell_says_so(admin, device_id):
    _put_config(device_id, "fullscreen", [{"slot": "main", "type": "clock.time",
                                           "options": {}}])

    html = admin.get(f"/devices/{device_id}").text

    assert "keine andere" in html
    # the one cell is the whole frame: its size is still shown, without a dropdown
    assert "792 × 272 px" in html
    assert 'id="size-0"' not in html
