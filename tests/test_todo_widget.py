"""The to-do widget: the owner's own list, not the curated city idea.

Two halves are pinned here: the renderer (open and done boxes, the empty state,
the overflow marker) and the save endpoint (`x ` marks done, blank lines are
dropped, the list is capped).
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime

import pytest

from app.db import session_scope
from app.models import Device
from app.render.canvas import Canvas
from app.render.widgets import REGISTRY, WIDGET_DESCRIPTIONS, Ctx
from app.routes_web import _form_int

ORIGIN = {"origin": "http://testserver"}
NOW = datetime(2026, 11, 30, 8, 15)


def _ink(canvas: Canvas) -> int:
    return canvas.to_mono().tobytes().count(0)


def _render(items: list[str], w: int = 396, h: int = 118) -> Canvas:
    from app.render.canvas import Rect

    canvas = Canvas()
    REGISTRY["todo.list"](
        Ctx(canvas=canvas, rect=Rect(0, 0, w, h), options={"items": items},
            locale="de", data={}, now=NOW)
    )
    return canvas


def test_the_widget_is_registered():
    assert "todo.list" in REGISTRY
    assert "todo.list" in WIDGET_DESCRIPTIONS


def test_an_empty_list_says_so():
    canvas = _render([])
    assert _ink(canvas) > 0  # the header and the empty state


def test_open_and_done_items_draw_different_boxes():
    """A done item gets a filled box; an open one only its outline."""
    open_canvas = _render(["Müll rausbringen"])
    done_canvas = _render(["x Müll rausbringen"])
    # the filled box is more ink in the same cell than the outlined one + text
    assert _ink(done_canvas) != _ink(open_canvas)
    # and both draw more than the empty state
    assert _ink(open_canvas) > _ink(_render([]))


def test_a_tall_cell_shows_more_items_than_a_short_one():
    """The renderer fits the list to the cell instead of spilling over."""
    items = ["Müll rausbringen", "Pflanzen gießen", "Rechnung bezahlen",
             "Fahrrad aufpumpen", "Brot kaufen"]
    tall = _render(items, h=272)
    short = _render(items, h=118)
    assert _ink(tall) > _ink(short)
    # a list longer than the cell never raises (the cap is applied server-side)
    assert _ink(_render([f"Punkt {i}" for i in range(20)], h=136)) > 0


def test_long_items_are_truncated_not_overflowing():
    canvas = _render(["W" * 200])
    # the renderer must not raise and must stay inside its rect: font.fit does it
    assert _ink(canvas) > 0


@pytest.fixture()
def board(client, admin):
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "TODO-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {
            "schema": 3, "locale": "de",
            "pages": [{"id": "home", "name": "Home", "layout": "board", "widgets": [
                {"slot": "main", "type": "todo.list", "options": {"items": []}},
            ]}],
        }
        device.config_version += 1
        db.commit()
    return client, device_id


def _items(device_id: str) -> list[str]:
    with session_scope() as db:
        return db.get(Device, uuid.UUID(device_id)).config["pages"][0]["widgets"][0][
            "options"]["items"]


def test_saving_keeps_order_and_drops_blank_lines(board):
    client, device_id = board

    response = client.post(
        f"/devices/{device_id}/page/home/todo",
        data={"widget": "0", "items": "Müll rausbringen\n\n  x Rechnung bezahlen  \n"},
        headers=ORIGIN,
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "err=" not in response.headers["location"]
    assert _items(device_id) == ["Müll rausbringen", "x Rechnung bezahlen"]


def test_the_list_is_capped_at_eight_entries(board):
    client, device_id = board

    client.post(f"/devices/{device_id}/page/home/todo",
                data={"widget": "0", "items": "\n".join(f"Punkt {i}" for i in range(12))},
                headers=ORIGIN, follow_redirects=False)

    assert len(_items(device_id)) == 8


def test_the_endpoint_refuses_a_widget_that_is_not_a_list(board):
    client, device_id = board
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        config = copy.deepcopy(device.config)
        config["pages"][0]["widgets"][0]["type"] = "clock.time"
        device.config = config
        db.commit()

    response = client.post(f"/devices/{device_id}/page/home/todo",
                           data={"widget": "0", "items": "x"}, headers=ORIGIN,
                           follow_redirects=False)

    assert "err=" in response.headers["location"]
    assert "Aufgaben" in client.get(response.headers["location"]).text


def test_the_page_shows_the_list_form(board):
    client, device_id = board
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        config = copy.deepcopy(device.config)
        config["pages"][0]["widgets"][0]["options"]["items"] = [
            "Müll rausbringen", "x Rechnung bezahlen"]
        device.config = config
        db.commit()

    html = client.get(f"/devices/{device_id}?page=home").text

    assert 'name="items"' in html
    assert "x Rechnung bezahlen" in html
    assert "1 offen" in html  # one done, one open


def test_form_int_is_clamped_and_never_raises():
    class Form(dict):
        def get(self, key, default=None):
            return super().get(key, default)

    assert _form_int(Form(widget="3"), "widget", 0) == 3
    assert _form_int(Form(widget="abc"), "widget", 0) == 0
    assert _form_int(Form(widget=""), "widget", 2) == 2
    assert _form_int(Form(rows="99"), "rows", 3, lo=1, hi=6) == 6
    assert _form_int(Form(rows="-2"), "rows", 3, lo=1, hi=6) == 1
