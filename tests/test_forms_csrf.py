"""Every POST form carries the CSRF token in the HTML, not only via app.js.

The station-add bug was exactly this: a form that arrived after page load had no
token, and the user got a 403. Relying on JavaScript to inject the field makes
every form fragile; the server renders it now, and app.js stays as a fallback
for fragments.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}
TEMPLATES = Path(__file__).resolve().parent.parent / "app/templates"
META = re.compile(r'name="csrf-token" content="([^"]+)"')


def _post_forms(html: str) -> list[str]:
    return re.findall(r'<form\b[^>]*method="post"[^>]*>(.*?)</form>', html, re.S)


@pytest.mark.parametrize("path", sorted(TEMPLATES.glob("*.html")), ids=lambda p: p.name)
def test_every_post_form_in_the_templates_has_a_token(path: Path):
    for body in _post_forms(path.read_text(encoding="utf-8")):
        assert 'name="csrf_token"' in body, path.name


def test_the_login_page_has_the_field_even_without_a_session(client):
    html = client.get("/login").text
    assert 'name="csrf_token"' in html  # empty value, but the field exists


@pytest.fixture()
def device(client, admin):
    started = client.post("/api/v1/device/enroll",
                          json={"hardware_id": "CSRF-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {"schema": 3, "locale": "de", "pages": [{
            "id": "home", "name": "Home", "layout": "tiles", "widgets": [
                {"slot": "tile1", "type": "transit.monitor", "options": {"watch": []}},
                {"slot": "tile2", "type": "todo.list", "options": {"items": []}},
                {"slot": "tile3", "type": "countdown", "options": {}},
            ],
        }]}
        device.config_version += 1
        db.commit()
    return client, device_id


def test_every_rendered_form_carries_the_session_token(device):
    client, device_id = device
    html = client.get(f"/devices/{device_id}?page=home").text
    token = META.search(html).group(1)
    assert token

    bodies = _post_forms(html)
    assert len(bodies) >= 10  # device, pages, widgets, theme, logout
    for body in bodies:
        assert f'value="{token}"' in body