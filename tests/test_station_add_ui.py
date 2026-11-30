"""The "Haltestelle hinzufügen" path, end to end.

The search results are an HTMX fragment: the server renders it after
DOMContentLoaded, so the browser has no chance to stamp a CSRF token into it the
way app.js does for server-rendered forms. A missing token turned every
"Hinzufügen" click into "Ungültige Anfrage — Seite neu laden." when the browser
(or a proxy) sent no Origin header to fall back on.

These tests drive the same sequence a browser does: GET the fragment, take the
token out of it, POST it back with no Origin at all. They also pin the source
picker, which used to be rendered from an undefined variable — so the watch
entry was always stored against "wl", whatever network the user picked.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from app.db import session_scope
from app.models import Device
from app.runtime import runtime
from app.sources.base import StopRef

ORIGIN = {"origin": "http://testserver"}
TOKEN = re.compile(r'name="csrf_token" value="([^"]+)"')


class FakeAdapter:
    """Answers `search_stops` without a socket; records what it was asked."""

    def __init__(self, source_id: str) -> None:
        self.source_id = source_id
        self.queries: list[str] = []

    def search_stops(self, query: str, limit: int = 12) -> list[StopRef]:
        self.queries.append(query)
        return [
            StopRef(
                source_id=self.source_id,
                stop_id="60200916",
                name="Volkstheater",
                lines=("U", "49"),
                station_group="4701",
                detail="RBL 1234 · Steig 1",
            )
        ]


@pytest.fixture()
def board(client, admin):
    """A claimed device with one transit.monitor widget on page `home`."""
    started = client.post("/api/v1/device/enroll", json={"hardware_id": "UI-BOARD-0001"}).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    config = {
        "schema": 3,
        "locale": "de",
        "pages": [{
            "id": "home",
            "name": "Home",
            "layout": "board",
            "widgets": [{
                "slot": "main",
                "type": "transit.monitor",
                "options": {"rows": 3, "watch": []},
            }],
        }],
    }
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = config
        device.config_version += 1
        db.commit()
    return {"client": client, "device_id": device_id}


def _fragment(client, query: str = "volks", source: str = "wl") -> str:
    response = client.get(
        "/search",
        params={"q": query, "device_id": "dev", "page_id": "home", "widget": 0, "source": source},
    )
    assert response.status_code == 200
    return response.text


def _last_watch(device_id: str) -> dict:
    with session_scope() as db:
        config = db.get(Device, uuid.UUID(device_id)).config
    return config["pages"][0]["widgets"][0]["options"]["watch"][-1]


def test_the_fragment_carries_a_token_and_the_source(board, monkeypatch):
    monkeypatch.setattr(runtime, "adapters", {"wl": FakeAdapter("wl")})

    text = _fragment(board["client"])
    assert TOKEN.search(text), "the search fragment has no CSRF token"
    assert 'name="source" value="wl"' in text


def test_a_station_can_be_added_with_the_token_alone(board, monkeypatch):
    """No Origin header: the hidden field is the whole proof, as in Safari."""
    import app.routes_web as routes

    monkeypatch.setattr(runtime, "adapters", {"wl": FakeAdapter("wl")})
    monkeypatch.setattr(routes, "_known_lines_for", lambda *a, **k: ["U", "49"])
    token = TOKEN.search(_fragment(board["client"])).group(1)

    response = board["client"].post(
        f"/devices/{board['device_id']}/page/home/station/add",
        data={"csrf_token": token, "widget": "0", "source": "wl",
              "stop_id": "60200916", "label": "Volkstheater", "station_group": "4701"},
        follow_redirects=False,
    )

    assert response.status_code == 303, response.text
    added = _last_watch(board["device_id"])
    assert added["source"] == "wl"
    assert added["stop_id"] == "60200916"
    assert added["known_lines"] == ["U", "49"]


def test_the_search_runs_against_the_picked_source(board, monkeypatch):
    wl, svv = FakeAdapter("wl"), FakeAdapter("svv")
    monkeypatch.setattr(runtime, "adapters", {"wl": wl, "svv": svv})

    text = _fragment(board["client"], source="svv")

    assert 'name="source" value="svv"' in text
    assert svv.queries == ["volks"]
    assert wl.queries == []


def test_an_unknown_source_falls_back_to_the_default(board, monkeypatch):
    wl = FakeAdapter("wl")
    monkeypatch.setattr(runtime, "adapters", {"wl": wl})

    text = _fragment(board["client"], source="nope")

    assert 'name="source" value="wl"' in text
    assert wl.queries == ["volks"]


def test_the_device_page_offers_the_source_picker(board):
    page = board["client"].get(f"/devices/{board['device_id']}?page=home").text

    assert 'name="source"' in page
    for source in runtime.sources_configured:
        assert f'value="{source.id}"' in page


def test_without_a_token_or_origin_the_gate_still_closes(board, monkeypatch):
    monkeypatch.setattr(runtime, "adapters", {"wl": FakeAdapter("wl")})

    response = board["client"].post(
        f"/devices/{board['device_id']}/page/home/station/add",
        data={"widget": "0", "source": "wl", "stop_id": "60200916", "label": "Volkstheater"},
        follow_redirects=False,
    )

    assert response.status_code == 403


def test_the_client_stamps_forms_that_htmx_swaps_in():
    """The fragment carries its token itself; this is the second line of defence."""
    script = (Path(__file__).resolve().parent.parent / "app/static/app.js").read_text()

    assert "stampForms" in script
    assert "htmx:afterSwap" in script or "htmx:afterSettle" in script


def test_a_malformed_widget_index_is_a_message_not_a_500(board):
    response = board["client"].post(
        f"/devices/{board['device_id']}/page/home/station/add",
        data={"widget": "nope", "source": "wl", "stop_id": "60200916", "label": "X"},
        headers=ORIGIN,
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "err=" in response.headers["location"]


def test_an_unknown_source_is_rejected_before_it_is_stored(board, monkeypatch):
    monkeypatch.setattr(runtime, "adapters", {"wl": FakeAdapter("wl")})

    response = board["client"].post(
        f"/devices/{board['device_id']}/page/home/station/add",
        data={"widget": "0", "source": "nope", "stop_id": "60200916", "label": "X"},
        headers=ORIGIN,
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "err=" in response.headers["location"]
    # the redirected device page explains it in German
    assert "nicht eingerichtet" in board["client"].get(response.headers["location"]).text