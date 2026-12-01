"""A broken saved config must still draw a frame.

The renderer used to raise on a slot the layout does not have (or on an unknown
widget type), which turned a stale config into a 500 on the preview and on the
device API. Now a widget falls back to the first free cell, an unknown type gets
the failed marker, and a page with more widgets than cells drops the extras.
"""

from __future__ import annotations

import uuid

import pytest

from app.db import session_scope
from app.models import Device
from app.render.page import LAYOUTS, place_widgets, render_page

ORIGIN = {"origin": "http://testserver"}


def _widget(slot: str, wtype: str = "clock.time") -> dict:
    return {"slot": slot, "type": wtype, "options": {}}


def test_a_widget_in_a_missing_slot_takes_the_first_free_cell():
    placed = place_widgets(LAYOUTS["board"], [_widget("main"), _widget("nope")])
    assert [slot for _w, slot in placed] == ["main", "footer"]


def test_two_widgets_on_one_slot_do_not_overwrite_each_other():
    placed = place_widgets(LAYOUTS["tiles"], [_widget("tile1"), _widget("tile1")])
    assert [slot for _w, slot in placed] == ["tile1", "tile2"]


def test_a_widget_without_a_slot_keeps_the_old_positional_default():
    placed = place_widgets(LAYOUTS["board"], [{"type": "clock.time"}])
    assert [slot for _w, slot in placed] == ["main"]


def test_more_widgets_than_cells_leaves_the_rest_without_a_slot():
    widgets = [_widget(slot) for slot in ("a", "b", "c", "d", "e", "f")]
    placed = place_widgets(LAYOUTS["board"], widgets)
    assert [slot for _w, slot in placed] == ["main", "footer", None, None, None, None]


def test_render_survives_a_missing_slot():
    page = {"id": "p", "layout": "board",
            "widgets": [_widget("main"), _widget("nope", "countdown")]}

    frame = render_page(page, fetch=lambda *_a: {}, locale="de")

    assert len(frame.data) == 792 * 272 // 8
    assert frame.widget_types == ["clock.time", "countdown"]


def test_render_survives_an_unknown_widget_type():
    page = {"id": "p", "layout": "board", "widgets": [_widget("main", "nope.widget")]}

    frame = render_page(page, fetch=lambda *_a: {}, locale="de")

    assert len(frame.data) == 792 * 272 // 8
    assert frame.widget_types == []  # nothing known ran


def test_render_survives_an_unknown_layout():
    page = {"id": "p", "layout": "does-not-exist", "widgets": [_widget("main")]}

    frame = render_page(page, fetch=lambda *_a: {}, locale="de")

    assert len(frame.data) == 792 * 272 // 8


def test_the_editor_map_shows_the_self_healed_cell():
    from app.routes_web import _slot_map

    page = {"layout": "board",
            "widgets": [_widget("main"), _widget("nope", "countdown")]}
    cells = {cell["name"]: cell for cell in _slot_map(page)}

    assert cells["main"]["index"] == 0
    assert cells["footer"]["index"] == 1  # the broken slot moved here


@pytest.fixture()
def broken_device(client, admin):
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "FALLBACK-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {"schema": 3, "locale": "de", "pages": [{
            "id": "home", "name": "Home", "layout": "board",
            "widgets": [{"slot": "main", "type": "clock.time", "options": {}},
                        {"slot": "gone", "type": "countdown",
                         "options": {"date": "2026-12-24"}}],
        }]}
        device.config_version += 1
        db.commit()
    return client, device_id


def test_the_preview_of_a_broken_config_is_200_not_500(broken_device):
    client, device_id = broken_device

    response = client.get(f"/devices/{device_id}/preview.png?page=home")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"


def test_the_device_page_renders_and_shows_the_moved_widget(broken_device):
    client, device_id = broken_device

    response = client.get(f"/devices/{device_id}?page=home")

    assert response.status_code == 200
    assert 'data-slot="footer"' in response.text


def test_place_widgets_is_stable_for_a_valid_page():
    widgets = [_widget("main"), _widget("footer", "system.status")]
    assert place_widgets(LAYOUTS["board"], widgets) == [(widgets[0], "main"),
                                                        (widgets[1], "footer")]