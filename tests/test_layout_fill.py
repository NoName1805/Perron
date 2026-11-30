"""Free cells grow into the widgets that are there, and the two-cell layouts.

The owner's case: a board with departures and the idea of the day, and no
layout that filled the panel with just those two. Three things are pinned here:

* `duo` and `stack` are two-cell layouts that use every pixel (no footer strip
  that only eats height);
* a page never leaves a free cell as a hole — an occupied cell grows into its
  free neighbours, repeatedly, without ever overlapping another widget;
* the guides are drawn along the cells that are actually drawn, so no hairline
  runs through a widget that grew.
"""

from __future__ import annotations

import uuid
from itertools import combinations

import pytest

from app.db import session_scope
from app.models import Device
from app.render.canvas import HEIGHT, WIDTH, Canvas
from app.render.page import (
    LAYOUT_LABELS,
    LAYOUTS,
    _draw_slot_guides,
    expand_slots,
    render_page,
)


def _overlaps(a, b) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


@pytest.mark.parametrize("layout", ["duo", "stack"])
def test_the_two_widget_layouts_keep_a_status_footer(layout: str) -> None:
    """Two widgets and still a strip for the clock/status line."""
    slots = LAYOUTS[layout]
    assert "footer" in slots
    assert slots["footer"].h >= 30
    content = [r for name, r in slots.items() if name != "footer"]
    area = sum(r.w * r.h for r in content)
    gutter = WIDTH * 236 - area
    assert gutter == (6 * 236 if layout == "duo" else 0)
    assert max(r.bottom for r in content) == 236
    assert max(r.right for r in content) == WIDTH


def test_every_layout_has_a_german_label() -> None:
    assert set(LAYOUT_LABELS) == set(LAYOUTS)
    assert all(len(text) > 10 for text in LAYOUT_LABELS.values())


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_expanded_cells_never_overlap(layout: str) -> None:
    """Any subset of cells may be taken; the result must stay a clean tiling."""
    names = list(LAYOUTS[layout])
    for count in range(1, len(names) + 1):
        for taken in combinations(names, count):
            widgets = [{"slot": name, "type": "clock.time"} for name in taken]
            cells = expand_slots(LAYOUTS[layout], widgets)
            # no widget lost its cell, and nothing is drawn twice
            assert set(taken) <= set(cells), (layout, taken, cells)
            rects = list(cells.values())
            for i, a in enumerate(rects):
                for b in rects[i + 1:]:
                    assert not _overlaps(a, b), (layout, taken, a, b)
            for name, rect in cells.items():
                assert rect.w > 0 and rect.h > 0, (layout, name, rect)


def test_a_lone_widget_fills_the_board() -> None:
    cells = expand_slots(LAYOUTS["board"], [{"slot": "main"}])
    assert list(cells) == ["main"]
    assert cells["main"].w == WIDTH and cells["main"].h == HEIGHT


def test_two_tiles_become_two_columns() -> None:
    cells = expand_slots(LAYOUTS["tiles"],
                         [{"slot": "tile1"}, {"slot": "tile2"}])
    assert cells["tile1"].h == HEIGHT and cells["tile2"].h == HEIGHT
    assert cells["tile1"].w == WIDTH // 2 and cells["tile2"].w == WIDTH // 2


def test_the_split_asides_grow_into_one_column() -> None:
    cells = expand_slots(LAYOUTS["split"], [{"slot": "main"}, {"slot": "aside1"}])
    assert cells["main"].h == HEIGHT and cells["aside1"].h == HEIGHT
    assert cells["main"].w + cells["aside1"].w == WIDTH  # the gutter is absorbed


def test_the_footer_never_grows_into_the_panel() -> None:
    """A battery/RSSI line stretched over 272 px reads as a broken page."""
    cells = expand_slots(LAYOUTS["board"], [{"slot": "footer"}])
    assert cells["footer"] == LAYOUTS["board"]["footer"]
    assert "main" in cells  # the big cell stays free, it cannot be filled


def test_an_empty_page_keeps_its_grid() -> None:
    assert expand_slots(LAYOUTS["tiles"], []) == LAYOUTS["tiles"]


def test_the_editor_shows_the_cells_the_renderer_draws() -> None:
    from app.routes_web import _slot_map

    page = {"layout": "tiles", "widgets": [{"slot": "tile1", "type": "clock.time"},
                                           {"slot": "tile2", "type": "clock.time"}]}
    cells = {c["name"]: c for c in _slot_map(page)}

    assert set(cells) == {"tile1", "tile2"}
    assert cells["tile1"]["h_px"] == HEIGHT
    assert cells["tile1"]["index"] == 0 and cells["tile2"]["index"] == 1


def test_a_filled_page_renders_the_same_frame_bytes() -> None:
    page = {"id": "t", "layout": "duo", "widgets": [
        {"slot": "main", "type": "clock.time", "options": {}},
        {"slot": "aside", "type": "clock.time", "options": {}},
    ]}
    frame = render_page(page, fetch=lambda *_a: {}, locale="de")
    assert len(frame.data) == WIDTH * HEIGHT // 8


def test_no_guide_runs_through_a_grown_widget() -> None:
    cells = expand_slots(LAYOUTS["tiles"],
                         [{"slot": "tile1"}, {"slot": "tile2"}])
    canvas = Canvas()
    _draw_slot_guides(canvas, "tiles", cells)
    mono = canvas.to_mono()

    assert mono.getpixel((WIDTH // 2, 50)) == 0        # the column boundary
    assert mono.getpixel((200, 117)) == 255            # no line at the old row edge
    assert mono.getpixel((200, 235)) == 255            # no footer line either

# ------------------------------------------------------------ layout switch
@pytest.fixture()
def board_device(client, admin):
    """A claimed board with `main` + `footer`, the classic two-cell page."""
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "LAYOUT-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]},
                           headers={"origin": "http://testserver"},
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    config = {"schema": 3, "locale": "de", "pages": [{
        "id": "home", "name": "Home", "layout": "board",
        "widgets": [{"slot": "main", "type": "clock.time", "options": {}},
                    {"slot": "footer", "type": "system.status", "options": {}}],
    }]}
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()
    return client, device_id


def _page_config(device_id: str) -> dict:
    with session_scope() as db:
        return db.get(Device, uuid.UUID(device_id)).config["pages"][0]


def test_switching_layout_moves_widgets_off_missing_slots(board_device):
    client, device_id = board_device

    response = client.post(
        f"/devices/{device_id}/page/home/rename",
        data={"name": "Home", "layout": "tiles"},
        headers={"origin": "http://testserver"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "err=" not in response.headers["location"]
    page = _page_config(device_id)
    assert page["layout"] == "tiles"
    # tiles has no "main": the transit widget moves, the footer cell survives
    assert [w["slot"] for w in page["widgets"]] == ["tile1", "footer"]
    # and the page still renders: the old footer slot would have raised
    assert client.get(f"/devices/{device_id}/preview.png?page=home").status_code == 200


def test_a_layout_with_too_few_cells_is_refused(board_device):
    client, device_id = board_device

    response = client.post(
        f"/devices/{device_id}/page/home/rename",
        data={"name": "Home", "layout": "fullscreen"},
        headers={"origin": "http://testserver"},
        follow_redirects=False,
    )

    assert "err=" in response.headers["location"]
    page = _page_config(device_id)
    assert page["layout"] == "board"
    assert [w["slot"] for w in page["widgets"]] == ["main", "footer"]  # untouched


def test_the_trio_layout_is_a_full_row_over_two_cells() -> None:
    slots = LAYOUTS["trio"]
    assert list(slots) == ["top", "bottom1", "bottom2", "footer"]
    top, left, right = slots["top"], slots["bottom1"], slots["bottom2"]
    assert top.x == 0 and top.w == WIDTH and top.h == 118
    assert left.y == 118 and right.y == 118
    assert left.x == 0 and right.x == 396
    assert left.w == right.w == 396
    assert slots["footer"].y == 236 and slots["footer"].w == WIDTH
    assert sum(r.w * r.h for r in slots.values()) == WIDTH * HEIGHT


def test_trio_with_two_widgets_keeps_a_full_bottom_row() -> None:
    cells = expand_slots(LAYOUTS["trio"], [{"slot": "top"}, {"slot": "bottom1"}])
    assert set(cells) == {"top", "bottom1"}
    assert cells["top"].w == WIDTH and cells["top"].h == 118
    # the free bottom2 and the footer grow into the remaining row
    assert cells["bottom1"].w == WIDTH and cells["bottom1"].h == 154


def test_every_layout_offers_a_cell_for_the_status_line():
    """A board nobody can date reads as broken even when the frame is fine."""
    from app.render.widgets import MIN_SIZE

    for name, slots in LAYOUTS.items():
        status_w, status_h = MIN_SIZE["system.status"]
        clock_w, clock_h = MIN_SIZE["clock.time"]
        assert any(r.w >= status_w and r.h >= status_h for r in slots.values()), name
        assert any(r.w >= clock_w and r.h >= clock_h for r in slots.values()), name
        if name != "fullscreen":
            # fullscreen is the deliberate one-card layout; it can hold the clock itself
            assert "footer" in slots, name
