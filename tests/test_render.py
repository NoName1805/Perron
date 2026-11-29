"""Renderer contract: byte-exact frames, deterministic output, honest validation."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.render.page import LAYOUTS, render_page, validate_page
from app.sources.base import Departure

NOW = datetime(2026, 11, 20, 12, 0).astimezone()
FRAME_BYTES = 792 * 272 // 8  # 26 928


def _dep(line: str, towards: str, minutes: int, *, realtime: bool = True) -> Departure:
    return Departure(
        source_id="wl",
        line=line,
        towards=towards,
        when=NOW + timedelta(minutes=minutes),
        planned=NOW + timedelta(minutes=minutes),
        realtime=realtime,
        platform="1",
        mode="metro",
        extra={},
    )


def _fetch(widget: dict, _page: dict) -> dict:
    """Stand-in for the API's fetcher: no network, fixed rows."""
    if str(widget.get("type", "")).startswith("transit."):
        rows = [_dep("U1", "Oberlaa", 2), _dep("U1", "Leopoldau", 4), _dep("U3", "Simmering", 6)]
        return {"rows": rows, "label": "Nestroyplatz", "stale": False, "now": NOW}
    return {"text": "hello"}


def _page(layout: str = "board", widgets: list | None = None) -> dict:
    if widgets is None:
        widgets = [{"slot": "main", "type": "transit.monitor", "options": {"rows": 3}}]
        if "footer" in LAYOUTS[layout]:
            widgets.append({"slot": "footer", "type": "system.status", "options": {}})
    return {"id": "t", "layout": layout, "widgets": widgets}


def test_frame_is_exactly_26928_bytes() -> None:
    frame = render_page(_page(), fetch=_fetch, now=NOW, locale="de")
    assert len(frame.data) == FRAME_BYTES


def test_render_is_deterministic() -> None:
    """Same page + same data + same clock = same bytes and same ETag."""
    a = render_page(_page(), fetch=_fetch, now=NOW, locale="de")
    b = render_page(_page(), fetch=_fetch, now=NOW, locale="de")
    assert a.data == b.data
    assert a.etag == b.etag


def test_changed_data_changes_etag() -> None:
    a = render_page(_page(), fetch=_fetch, now=NOW, locale="de")
    b = render_page(_page(), fetch=_fetch, now=NOW + timedelta(minutes=1), locale="de")
    assert a.etag != b.etag


def test_all_layouts_render_to_frame_bytes() -> None:
    for name in LAYOUTS:
        widgets = []
        for i, slot in enumerate(LAYOUTS[name]):
            wtype = "transit.monitor" if i == 0 else "system.status"
            widgets.append({"slot": slot, "type": wtype, "options": {"rows": 2}})
        frame = render_page(_page(name, widgets), fetch=_fetch, now=NOW, locale="en")
        assert len(frame.data) == FRAME_BYTES, name
        assert frame.widget_types == [w["type"] for w in widgets]


def test_next_wake_follows_the_page() -> None:
    transit = render_page(_page(), fetch=_fetch, now=NOW)
    assert transit.next_wake_s == 60


def test_unknown_widget_is_rejected() -> None:
    problems = validate_page(_page(widgets=[{"slot": "main", "type": "nope"}]))
    assert any("unknown type" in p for p in problems)


def test_duplicate_slot_is_rejected() -> None:
    problems = validate_page(
        _page(
            widgets=[
                {"slot": "main", "type": "transit.monitor"},
                {"slot": "main", "type": "clock.time"},
            ]
        )
    )
    assert any("already taken" in p for p in problems)


def test_unknown_layout_is_rejected() -> None:
    problems = validate_page({"id": "x", "layout": "nope", "widgets": []})
    assert any("unknown layout" in p for p in problems)


def test_widget_exception_does_not_kill_the_frame() -> None:
    """One broken widget must not blank the whole board."""

    def bad_fetch(widget: dict, _page: dict) -> dict:
        if widget.get("type") == "transit.monitor":
            raise RuntimeError("upstream exploded")
        return {}

    frame = render_page(_page(), fetch=bad_fetch, now=NOW)
    assert len(frame.data) == FRAME_BYTES
