"""T1: every widget type explains itself, in the dropdown and in its <details>.

A widget you cannot identify is a widget you cannot add. The device page must
therefore carry one German line per registered type — for all of them in the
Add-widget dropdown, and at the top of each configured widget's block.
"""

from __future__ import annotations

import re
import uuid

import pytest

from app.db import session_scope
from app.models import Device
from app.render.widgets import REGISTRY, WIDGET_DESCRIPTIONS

ORIGIN = {"origin": "http://testserver"}

# three described types, so a regression in one branch of the template shows up
SHOWN = ("transit.monitor", "clock.time", "weather.now")


@pytest.fixture()
def device_page(client, admin):
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": "DOCS-BOARD-0001"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]

    config = {
        "schema": 3, "locale": "de",
        "schedule": {"power": "battery", "refresh_s": 300},
        "rotation": {"enabled": False, "dwell_s": 60},
        "pages": [{
            "id": "home", "name": "Home", "layout": "tiles",
            "widgets": [
                {"slot": "tile1", "type": "transit.monitor", "options": {"rows": 3}},
                {"slot": "tile2", "type": "clock.time", "options": {}},
                {"slot": "tile3", "type": "weather.now", "options": {"place": "Wien"}},
            ],
        }],
    }
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()
    return client, device_id


def _type_select(html: str) -> str:
    """The Add-widget dropdown only, so option counts mean widget types."""
    body = html.split('id="widget-type"', 1)[1]
    return body.split("</select>", 1)[0]


def test_every_registered_widget_type_has_a_description():
    assert set(WIDGET_DESCRIPTIONS) == set(REGISTRY)
    for wtype, text in WIDGET_DESCRIPTIONS.items():
        assert text.strip(), wtype


def test_device_page_describes_every_widget_type(device_page):
    client, device_id = device_page
    response = client.get(f"/devices/{device_id}")
    assert response.status_code == 200
    html = response.text

    # the dropdown carries one option per registered type, each with its text
    select = _type_select(html)
    assert len(re.findall(r"<option ", select)) == len(REGISTRY)
    for wtype, text in WIDGET_DESCRIPTIONS.items():
        assert f'title="{text}"' in select, wtype

    # …and so does every configured widget's <details> block
    for wtype in SHOWN:
        block = f'<p class="help" style="margin-top:8px">{WIDGET_DESCRIPTIONS[wtype]}</p>'
        assert block in html, wtype

    # at least three known strings, checked verbatim
    for known in ("Abfahrten: die nächsten Züge",
                  "Aktuelles Wetter: Temperatur",
                  "Akkustand in Prozent und Volt"):
        assert known in html
