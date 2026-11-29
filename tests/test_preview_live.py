"""T8: a save refreshes the preview frame, without a full page reload.

The preview card is the swap target of the option forms: they carry `hx-post`,
and htmx replaces the card with the same card from the redirected page, so the
frame is redrawn in place. The image URL carries the config version it was
painted from plus the second it was painted — that is what keeps the browser
from handing back the frame it already has — and the card prints the same
second as "Stand HH:MM:SS", so a refresh is visible rather than silent.

No JavaScript runs in the test suite, so this file pins the two halves of the
contract that can be checked offline: the URL is keyed to `config_version` (and
changes when it changes), and the save forms are wired to swap the card.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from html import unescape
from urllib.parse import parse_qsl, urlsplit

import pytest

from app.db import session_scope
from app.models import Device
from app.runtime import runtime, tz

ORIGIN = {"origin": "http://testserver"}

# The option forms that only change what the frame paints. They post with HTMX
# and swap the preview card. The forms that add, move or remove a widget redraw
# the editor around them too, so those keep the plain post-and-reload — see
# test_the_structural_forms_keep_the_reload.
LIVE_FORMS = ["countdown", "egg", "place", "leave", "symbols", "station/0/lines"]

PLACE = {"place": "Wien", "lat": 48.2082, "lon": 16.3738}
WIDGETS = [
    {"slot": "main", "type": "transit.monitor", "options": {"watch": [{
        "source": "wl", "stop_id": "60200916", "label": "Volkstheater",
        "lines": ["U2"], "known_lines": ["1", "U2"], "rows": 3}]}},
    {"slot": "main", "type": "countdown",
     "options": {"date": "2026-12-24", "label": "Weihnachten"}},
    {"slot": "main", "type": "weather.days", "options": dict(PLACE, days=3)},
    {"slot": "main", "type": "egg", "options": {"chance": 15}},
    {"slot": "main", "type": "plan.leave",
     "options": {"stop_id": "60200916", "label": "Hbf", "walk_min": 10,
                 "ride_min": 15, "need_by": "00:12"}},
    {"slot": "main", "type": "stocks.quote", "options": {"symbols": ["AAPL"]}},
]

COUNTDOWN = [w["type"] for w in WIDGETS].index("countdown")


def _enroll(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"PREV-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    return response.headers["location"].split("?")[0].rsplit("/", 1)[1]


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
            "pages": [{"id": "home", "name": "Küche", "layout": "board",
                       "widgets": [dict(w) for w in WIDGETS]}],
        }
        device.config_version += 1  # -> 2
        db.commit()
    return device_id


def _preview_url(html: str) -> str:
    """The src of the preview <img> — not the "Open" link next to it."""
    match = re.search(r'<img[^>]*src="([^"]*preview\.png[^"]*)"', html)
    assert match, "the device page has no preview image"
    return unescape(match.group(1))


def _query(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query))


def _card(html: str) -> str:
    """Everything from the preview card on — the only place a stamp may appear."""
    _head, sep, tail = html.partition('id="preview-card"')
    assert sep, "the device page has no preview card to swap"
    return tail


def _form(html: str, action: str) -> str:
    for tag in re.findall(r"<form\b[^>]*>", html):
        if f'hx-post="{action}"' in tag or f'action="{action}"' in tag:
            return tag
    raise AssertionError(f"no form posts to {action}")


def _version(device_id: str) -> int:
    with session_scope() as db:
        return db.get(Device, uuid.UUID(device_id)).config_version


def test_the_preview_url_is_keyed_to_the_config_version(admin, device_id):
    url = _preview_url(admin.get(f"/devices/{device_id}").text)
    query = _query(url)

    assert url.startswith(f"/devices/{device_id}/preview.png")
    assert query["page"] == "home"
    assert query["v"] == "2" == str(_version(device_id))
    # and the second it was drawn, so a re-render is never served from cache
    assert query["t"].isdigit()


def test_the_url_changes_when_the_config_version_changes(admin, device_id):
    """The acceptance test: a new version is a new URL, byte for byte."""
    first = _preview_url(admin.get(f"/devices/{device_id}").text)
    assert _query(first)["v"] == "2"

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config_version += 1
        db.commit()

    second = _preview_url(admin.get(f"/devices/{device_id}").text)
    assert _query(second)["v"] == "3"
    assert first != second
    # both parts make it a URL the browser may not reuse: version and render time
    assert set(_query(second)) == {"page", "v", "t"}


def test_a_save_hands_back_a_new_url(admin, device_id):
    """What htmx gets after a save: the redirect is followed, the card is fresh."""
    before = _preview_url(admin.get(f"/devices/{device_id}").text)

    response = admin.post(
        f"/devices/{device_id}/page/home/countdown",
        data={"widget": str(COUNTDOWN), "date": "2026-12-24", "label": "Weihnachten"},
        headers=ORIGIN,
    )
    assert response.status_code == 200  # the 303 to the device page was followed
    after = _preview_url(response.text)

    assert _query(after)["v"] == str(_version(device_id)) == "3"
    assert after != before


def test_the_card_says_when_the_frame_was_drawn(admin, device_id, monkeypatch):
    drawn = datetime(2026, 11, 26, 12, 34, 56, tzinfo=tz())
    monkeypatch.setattr(runtime, "now", lambda: drawn)

    html = admin.get(f"/devices/{device_id}").text
    assert "Stand 12:34:56" in _card(html)
    assert 'data-preview-time="12:34:56"' in _card(html)
    assert _query(_preview_url(html))["t"] == str(int(drawn.timestamp()))


def test_every_option_form_swaps_the_preview_card(admin, device_id):
    """The wire-up: htmx posts the form and swaps the card, nothing else.

    `action` stays on the form, so a browser without JavaScript still saves by
    posting and reloading the page.
    """
    html = admin.get(f"/devices/{device_id}").text
    for suffix in LIVE_FORMS:
        action = f"/devices/{device_id}/page/home/{suffix}"
        tag = _form(html, action)
        assert f'action="{action}"' in tag, suffix
        assert 'hx-target="#preview-card"' in tag, suffix
        assert 'hx-swap="outerHTML"' in tag, suffix
        # without hx-select the whole page would land inside the card
        assert 'hx-select="#preview-card"' in tag, suffix


def test_the_structural_forms_keep_the_reload(admin, device_id):
    """Adding or moving a widget changes the editor too, so it is not card-only."""
    html = admin.get(f"/devices/{device_id}").text
    for suffix in ("widget/0/delete", "widget/0/duplicate", "widget/add", "rename"):
        assert f'hx-post="/devices/{device_id}/page/home/{suffix}"' not in html, suffix


def test_a_failed_save_reports_inside_the_card(admin, device_id):
    """Only the card is swapped, so the flash has to travel with it."""
    response = admin.post(
        f"/devices/{device_id}/page/home/countdown",
        data={"widget": str(COUNTDOWN), "date": "not-a-date", "label": ""},
        headers={**ORIGIN, "HX-Request": "true"},
    )
    assert response.status_code == 200
    assert "Das ist kein gültiges Datum." in _card(response.text)


def test_the_card_does_not_repeat_the_flash_of_a_whole_page(admin, device_id):
    """A normal post-and-reload keeps the message where it always was: on top."""
    response = admin.post(
        f"/devices/{device_id}/page/home/countdown",
        data={"widget": str(COUNTDOWN), "date": "not-a-date", "label": ""},
        headers=ORIGIN,
    )
    assert response.status_code == 200
    assert "Das ist kein gültiges Datum." in response.text
    assert "Das ist kein gültiges Datum." not in _card(response.text)
