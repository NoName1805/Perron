"""T2: every widget option field explains itself, right next to the input.

A bare "15" or "60200916" means nothing, so the device page prints a German
sentence as <span class="help" data-hint="…"> beside every option input. The
test pairs the rendered inputs with their hints and fails when an option is
added without one — EXPECTED_FIELDS is the full enumeration.
"""

from __future__ import annotations

import re
import uuid

import pytest

from app.db import session_scope
from app.models import Device
from app.render.widgets import WIDGET_OPTION_HINTS

ORIGIN = {"origin": "http://testserver"}

# Every widget type with an option form, and the fields that form renders.
# Set equality is asserted, so a new option input cannot ship without a hint.
EXPECTED_FIELDS: dict[str, set[str]] = {
    "transit.monitor": {"source", "lines", "lines_text", "rows", "direction", "q"},
    "weather.now": {"q"},
    "weather.days": {"q", "days"},
    "weather.air": {"q"},
    "sun.times": {"q"},
    "stocks.quote": {"symbols"},
    "plan.leave": {"stop_id", "label", "walk_min", "ride_min", "need_by", "towards"},
    "countdown": {"date", "label"},
    "egg": {"chance"},
    "todo.list": {"items"},
}

# A type without an option form still renders its block — it must stay input-free.
NO_OPTION_TYPES = ("clock.time", "text.static")

PLACE = {"place": "Wien", "lat": 48.2082, "lon": 16.3738}

# Options chosen so that every field in EXPECTED_FIELDS actually renders: the
# line checkboxes need known_lines, the "days" select needs a chosen place.
OPTIONS: dict[str, dict] = {
    "transit.monitor": {
        "watch": [{
            "source": "wl", "stop_id": "60200916", "label": "Volkstheater",
            "lines": ["U2"], "known_lines": ["1", "2", "U2"], "rows": 3,
        }],
    },
    "weather.now": dict(PLACE),
    "weather.days": dict(PLACE, days=3),
    "weather.air": dict(PLACE),
    "sun.times": dict(PLACE),
    "stocks.quote": {"symbols": ["AAPL"]},
    "plan.leave": {"stop_id": "60200916", "label": "Hbf", "walk_min": 10,
                   "ride_min": 15, "need_by": "00:12"},
    "countdown": {"date": "2026-12-24", "label": "Weihnachten"},
    "egg": {"chance": 15},
}

HINT_RE = r'<span class="help" data-hint="%s">([^<]+)</span>'
EGG_INDEX = list(EXPECTED_FIELDS).index("egg")


@pytest.fixture()
def device_page(client, admin):
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": "HINT-BOARD-0001"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]

    types = list(EXPECTED_FIELDS) + list(NO_OPTION_TYPES)
    config = {
        "schema": 3, "locale": "de",
        "schedule": {"power": "battery", "refresh_s": 300},
        "rotation": {"enabled": False, "dwell_s": 60},
        "pages": [{
            "id": "home", "name": "Home", "layout": "board",
            "widgets": [
                {"slot": "main", "type": wtype, "options": OPTIONS.get(wtype, {})}
                for wtype in types
            ],
        }],
    }
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()
    return client, device_id


def _option_regions(html: str) -> dict[str, str]:
    """The options area of every widget block, keyed by widget type.

    The template wraps each widget's options in a marked div, so the test can
    tell an option input from, say, the board's own name field.
    """
    parts = re.split(r'<div class="widget-options" data-widget-type="([^"]+)">', html)
    regions: dict[str, str] = {}
    for i in range(1, len(parts), 2):
        wtype, body = parts[i], parts[i + 1].split("</details>", 1)[0]
        assert wtype not in regions, f"{wtype} rendered twice"
        regions[wtype] = body
    return regions


def _field_names(region: str) -> set[str]:
    """Visible input/select names — the hidden plumbing (csrf, widget) is skipped."""
    names = set()
    for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", region):
        if 'type="hidden"' in tag:
            continue
        match = re.search(r'name="([^"]+)"', tag)
        if match:
            names.add(match.group(1))
    return names


def test_the_hint_table_covers_the_enumerated_fields():
    assert set(WIDGET_OPTION_HINTS) == set(EXPECTED_FIELDS)
    for wtype, fields in EXPECTED_FIELDS.items():
        assert set(WIDGET_OPTION_HINTS[wtype]) == fields, wtype
        for field, text in WIDGET_OPTION_HINTS[wtype].items():
            assert len(text) > 20, (wtype, field)
            assert "z. B." in text, (wtype, field)  # one sentence, with an example


def test_device_page_shows_a_help_line_for_every_option_field(device_page):
    client, device_id = device_page
    response = client.get(f"/devices/{device_id}")
    assert response.status_code == 200

    regions = _option_regions(response.text)
    assert set(EXPECTED_FIELDS) <= set(regions)

    for wtype, region in regions.items():
        names = _field_names(region)
        if wtype not in EXPECTED_FIELDS:
            assert not names, (wtype, names)  # no form, so no unhinted input
            continue
        assert names == EXPECTED_FIELDS[wtype], wtype
        for field in EXPECTED_FIELDS[wtype]:
            match = re.search(HINT_RE % re.escape(field), region)
            assert match, (wtype, field)
            assert match.group(1).strip() == WIDGET_OPTION_HINTS[wtype][field], (wtype, field)

    # a known example, checked verbatim: the deadline is the confusing one
    assert "z. B. 00:12 = letzter Zug nach St. Pölten." in response.text


def test_egg_chance_can_be_saved(device_page):
    """The chance field is new in T2, so the form has to store something."""
    client, device_id = device_page
    response = client.post(
        f"/devices/{device_id}/page/home/egg",
        data={"widget": str(EGG_INDEX), "chance": "40"},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert response.status_code == 303

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        stored = device.config["pages"][0]["widgets"][EGG_INDEX]
        assert stored["type"] == "egg"
        assert stored["options"]["chance"] == 40
