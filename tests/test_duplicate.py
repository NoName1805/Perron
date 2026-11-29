"""T7: duplicate a widget and a page.

Duplicating a widget copies it into the first free cell of the page's own
layout — never onto a widget that is already there — and reports "no room"
instead of silently dropping the copy once the layout is full. Duplicating a
page keeps name, layout and widgets but mints a fresh page id, and its widgets
are deep copies, so an edit on the copy cannot reach back into the original.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.db import session_scope
from app.models import Device
from app.render.page import LAYOUTS

ORIGIN = {"origin": "http://testserver"}
LAYOUT = "tiles"  # tile1..tile4 + footer — three cells free after the two below


def _station(label: str = "Hanusch-Platz") -> dict[str, Any]:
    return {"source": "svv", "stop_id": "455080500", "label": label,
            "station_group": None, "lines": [], "known_lines": [], "rows": 2,
            "direction": ""}


WIDGETS = [
    {"slot": "tile1", "type": "transit.monitor", "options": {"watch": [_station()]}},
    {"slot": "tile2", "type": "countdown",
     "options": {"date": "2026-12-24", "label": "Weihnachten"}},
]


def _put_config(device_id: str, pages: list[dict[str, Any]] | None = None) -> None:
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {
            "schema": 3,
            "locale": "de",
            "schedule": {"power": "battery", "refresh_s": 300},
            "rotation": {"enabled": False, "dwell_s": 60},
            "pages": pages if pages is not None else [
                {"id": "home", "name": "Küche", "layout": LAYOUT,
                 "widgets": [dict(w) for w in WIDGETS]},
            ],
        }
        device.config_version += 1
        db.commit()


def _config(device_id: str) -> dict[str, Any]:
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        return {"config": device.config, "version": device.config_version}


def _pages(device_id: str) -> list[dict[str, Any]]:
    return _config(device_id)["config"]["pages"]


@pytest.fixture()
def device_id(admin) -> str:
    started = admin.post(
        "/api/v1/device/enroll", json={"hardware_id": f"DUP-BOARD-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = admin.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                          follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    _put_config(device_id)
    return device_id


def _dup_widget(device_id: str, index: int) -> str:
    return f"/devices/{device_id}/page/home/widget/{index}/duplicate"


def _dup_page(device_id: str, page_id: str = "home") -> str:
    return f"/devices/{device_id}/page/{page_id}/duplicate"


# --------------------------------------------------------------------- widget
def test_duplicate_widget_takes_the_first_free_slot(admin, device_id):
    before = _config(device_id)

    response = admin.post(_dup_widget(device_id, 0), headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert "err=" not in response.headers["location"]

    after = _config(device_id)
    widgets = after["config"]["pages"][0]["widgets"]
    assert len(widgets) == 3
    # the first cell LAYOUTS lists that no widget uses — tile3, not tile4/footer
    assert widgets[2]["slot"] == "tile3"
    assert widgets[2]["type"] == "transit.monitor"
    assert widgets[2]["options"] == widgets[0]["options"]
    assert after["version"] == before["version"] + 1


def test_the_copy_is_independent_of_the_original(admin, device_id, monkeypatch):
    """A station added to the copy must not appear on the original widget."""
    import app.routes_web as routes

    monkeypatch.setattr(routes, "_known_lines_for", lambda *a, **k: [])
    admin.post(_dup_widget(device_id, 0), headers=ORIGIN, follow_redirects=False)

    admin.post(f"/devices/{device_id}/page/home/station/add",
               data={"widget": "2", "source": "svv", "stop_id": "455080501",
                     "label": "Mirabellplatz", "station_group": ""},
               headers=ORIGIN, follow_redirects=False)

    widgets = _pages(device_id)[0]["widgets"]
    assert len(widgets[0]["options"]["watch"]) == 1
    assert len(widgets[2]["options"]["watch"]) == 2


def test_duplicated_widget_gets_a_fresh_id(admin, device_id):
    _put_config(device_id, [{"id": "home", "name": "Küche", "layout": LAYOUT,
                             "widgets": [{"id": "w1", "slot": "tile1",
                                          "type": "clock.time", "options": {}}]}])

    admin.post(_dup_widget(device_id, 0), headers=ORIGIN, follow_redirects=False)

    ids = [w["id"] for w in _pages(device_id)[0]["widgets"]]
    assert len(ids) == 2 and len(set(ids)) == 2


def test_a_full_layout_reports_there_is_no_room(admin, device_id):
    slots = list(LAYOUTS[LAYOUT])
    _put_config(device_id, [{"id": "home", "name": "Küche", "layout": LAYOUT,
                             "widgets": [{"slot": s, "type": "clock.time", "options": {}}
                                         for s in slots]}])
    before = _config(device_id)

    response = admin.post(_dup_widget(device_id, 0), headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert "err=" in response.headers["location"]

    after = _config(device_id)
    assert len(after["config"]["pages"][0]["widgets"]) == len(slots)
    assert after["version"] == before["version"]  # nothing was saved


def test_an_index_that_does_not_exist_is_refused(admin, device_id):
    before = _config(device_id)
    response = admin.post(_dup_widget(device_id, 5), headers=ORIGIN, follow_redirects=False)
    assert "err=" in response.headers["location"]
    assert _config(device_id)["version"] == before["version"]


# ----------------------------------------------------------------------- page
def test_duplicate_page_copies_name_layout_and_widgets(admin, device_id):
    before = _config(device_id)
    source = _pages(device_id)[0]

    response = admin.post(_dup_page(device_id), headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert "err=" not in response.headers["location"]

    after = _config(device_id)
    assert len(after["config"]["pages"]) == 2
    clone = after["config"]["pages"][1]
    assert clone["id"] != source["id"]
    assert "Küche" in clone["name"] and clone["name"] != source["name"]
    assert clone["layout"] == source["layout"]
    assert clone["widgets"] == source["widgets"]  # same content, copied over
    assert after["version"] == before["version"] + 1

    # the copy is reachable on the device page and rendered under its own name
    html = admin.get(f"/devices/{device_id}", params={"page": clone["id"]}).text
    assert clone["name"] in html


def test_page_ids_stay_unique_when_duplicating_twice(admin, device_id):
    for _ in range(2):
        admin.post(_dup_page(device_id), headers=ORIGIN, follow_redirects=False)

    ids = [p["id"] for p in _pages(device_id)]
    assert len(ids) == 3
    assert len(set(ids)) == 3


def test_duplicating_a_copy_again_gets_another_fresh_id(admin, device_id):
    admin.post(_dup_page(device_id), headers=ORIGIN, follow_redirects=False)
    copy_id = _pages(device_id)[1]["id"]

    admin.post(_dup_page(device_id, copy_id), headers=ORIGIN, follow_redirects=False)

    ids = [p["id"] for p in _pages(device_id)]
    assert len(ids) == 3
    assert len(set(ids)) == 3


def test_page_copy_gets_fresh_widget_ids(admin, device_id):
    """Two live widgets must not share an id, so a copied one is re-minted."""
    _put_config(device_id, [{"id": "home", "name": "Küche", "layout": LAYOUT,
                             "widgets": [{"id": "w1", "slot": "tile1",
                                          "type": "clock.time", "options": {}},
                                         {"id": "w2", "slot": "tile2",
                                          "type": "clock.time", "options": {}}]}])

    admin.post(_dup_page(device_id), headers=ORIGIN, follow_redirects=False)

    original, clone = _pages(device_id)
    ids = [w["id"] for p in (original, clone) for w in p["widgets"]]
    assert len(ids) == 4 and len(set(ids)) == 4
    assert [w["slot"] for w in clone["widgets"]] == ["tile1", "tile2"]


def test_the_device_page_offers_both_duplicate_buttons(admin, device_id):
    html = admin.get(f"/devices/{device_id}").text

    assert f'action="/devices/{device_id}/page/home/duplicate"' in html
    assert "Seite duplizieren" in html
    assert f'action="/devices/{device_id}/page/home/widget/0/duplicate"' in html
    assert ">Duplizieren<" in html
