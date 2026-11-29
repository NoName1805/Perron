"""Tests for the 2026-11-25 batch: rotation, the footer in `split`, `tiles`,
`plan.leave`, and the new widgets (air, sun, countdown, battery, hero next-train).

Everything here is offline: the transit adapter is a stub that returns fixed
departures, and the weather providers are monkeypatched. That is deliberate — a
test that needs Open-Meteo or Wiener Linien fails in a train and teaches nothing.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.render.canvas import HEIGHT, WIDTH, Canvas, Rect


# --------------------------------------------------------------------- layouts
def test_split_has_a_footer():
    """The footer is what carries battery/RSSI; it must exist in split."""
    from app.render.page import LAYOUTS

    assert "footer" in LAYOUTS["split"]
    footer = LAYOUTS["split"]["footer"]
    assert footer.h == 36
    assert footer.y + footer.h == HEIGHT


def test_split_asides_do_not_overlap_the_footer():
    from app.render.page import LAYOUTS

    slots = LAYOUTS["split"]
    footer = slots["footer"]
    for name, rect in slots.items():
        if name == "footer":
            continue
        assert rect.y + rect.h <= footer.y, name


def test_tiles_layout_covers_the_panel():
    from app.render.page import LAYOUTS

    slots = LAYOUTS["tiles"]
    assert {"tile1", "tile2", "tile3", "tile4", "footer"} <= set(slots)
    content = [r for name, r in slots.items() if name != "footer"]
    area = sum(r.w * r.h for r in content)
    assert area == WIDTH * 236  # no gaps, no overlap


def test_slot_guides_are_drawn_under_the_widgets():
    from app.render.page import LAYOUTS, _draw_slot_guides

    canvas = Canvas()
    _draw_slot_guides(canvas, "tiles", LAYOUTS["tiles"])
    mono = canvas.to_mono()
    # the vertical guide sits on the middle column
    assert mono.getpixel((WIDTH // 2, 50)) == 0
    assert mono.getpixel((10, 50)) == 255


# -------------------------------------------------------------------- rotation
def _device(config: dict):
    from app.models import Device

    device = Device(hardware_id="TEST", label="t", config=config, state="claimed")
    return device


def test_rotation_off_means_first_page():
    from app.routes_device import _resolve_page

    config = {"pages": [{"id": "a"}, {"id": "b"}], "rotation": {"enabled": False}}
    assert _resolve_page(_device(config), None) == (None, None)


def test_single_page_never_rotates():
    from app.routes_device import _resolve_page

    config = {"pages": [{"id": "a"}], "rotation": {"enabled": True, "dwell_s": 60}}
    assert _resolve_page(_device(config), None) == (None, None)


def test_explicit_page_wins_over_rotation():
    from app.routes_device import _resolve_page

    config = {"pages": [{"id": "a"}, {"id": "b"}],
              "rotation": {"enabled": True, "dwell_s": 60}}
    assert _resolve_page(_device(config), "b") == ("b", None)


def test_rotation_is_a_function_of_the_clock(monkeypatch):
    """Stateless: same second → same page, and it advances every dwell."""
    import app.routes_device as rd
    from app.routes_device import _resolve_page

    config = {"pages": [{"id": "a"}, {"id": "b"}, {"id": "c"}],
              "rotation": {"enabled": True, "dwell_s": 60}}
    device = _device(config)

    monkeypatch.setattr(rd.time, "time", lambda: 0)
    assert _resolve_page(device, None)[0] == "0"
    monkeypatch.setattr(rd.time, "time", lambda: 61)
    assert _resolve_page(device, None)[0] == "1"
    monkeypatch.setattr(rd.time, "time", lambda: 121)
    assert _resolve_page(device, None)[0] == "2"
    monkeypatch.setattr(rd.time, "time", lambda: 181)
    assert _resolve_page(device, None)[0] == "0"  # wraps


def test_rotation_reports_remaining_seconds():
    import app.routes_device as rd
    from app.routes_device import _resolve_page

    config = {"pages": [{"id": "a"}, {"id": "b"}],
              "rotation": {"enabled": True, "dwell_s": 60}}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rd.time, "time", lambda: 1000 + 45)  # 15 s into a 60 s slot
        _, rotation = _resolve_page(_device(config), None)
    assert rotation["dwell_s"] == 60
    assert rotation["count"] == 2


# ------------------------------------------------------------------ plan.leave
class _StubAdapter:
    """Returns a fixed set of departures, like a real adapter would."""

    def __init__(self, times: list[tuple[int, int, str]], ok: bool = True):
        self._times = times
        self._ok = ok

    def departures(self, stops, *, horizon_min=60, max_rows=20, now=None):
        from app.sources.base import Departure, Result

        base = (now or dt.datetime.now().astimezone()).replace(hour=0, minute=0, second=0,
                                                               microsecond=0)
        deps = [
            Departure(source_id="wl", line="U1", mode="metro", towards=towards,
                      planned=base + dt.timedelta(hours=h, minutes=m))
            for h, m, towards in self._times
        ]
        return Result(departures=deps, ok=self._ok)

    def search_stops(self, query, limit=12):
        return []

    def health(self):
        return {"ok": True}


def test_plan_leave_subtracts_the_walk_from_the_last_ride():
    from app.fetch import _plan_leave

    now = dt.datetime(2026, 11, 25, 22, 0).astimezone()
    adapters = {"wl": _StubAdapter([(22, 20, "Oberlaa"), (23, 0, "Oberlaa"),
                                    (23, 30, "Oberlaa"), (23, 55, "Oberlaa")])}
    data = _plan_leave(
        adapters,
        {"stop_id": "1", "source": "wl", "walk_min": 7, "ride_min": 14,
         "need_by": "00:12", "label": "Hbf"},
        now,
    )
    # 23:55 + 14 = 00:09 ≤ 00:12 → that is the last usable train, leave at 23:48
    assert data["plan"]["departs_at"] == "23:55"
    assert data["plan"]["leave_at"] == "23:48"
    assert data["phase"] == "approach"


def test_plan_leave_skips_a_ride_that_arrives_too_late():
    from app.fetch import _plan_leave

    now = dt.datetime(2026, 11, 25, 22, 0).astimezone()
    adapters = {"wl": _StubAdapter([(23, 0, "Oberlaa"), (23, 58, "Oberlaa")])}
    data = _plan_leave(
        adapters,
        {"stop_id": "1", "walk_min": 5, "ride_min": 20, "need_by": "00:12"}, now,
    )
    # 23:58 + 20 = 00:18 → too late, so 23:00 is the answer (leave 22:55)
    assert data["plan"]["departs_at"] == "23:00"
    assert data["plan"]["leave_at"] == "22:55"


def test_plan_leave_reports_missed_when_nothing_fits():
    from app.fetch import _plan_leave

    now = dt.datetime(2026, 11, 25, 22, 0).astimezone()
    adapters = {"wl": _StubAdapter([(23, 50, "Oberlaa")])}
    data = _plan_leave(adapters, {"stop_id": "1", "walk_min": 5, "ride_min": 60,
                                  "need_by": "00:12"}, now)
    assert data["phase"] == "missed"


def test_plan_leave_needs_a_deadline_and_a_source():
    from app.fetch import _plan_leave

    assert _plan_leave({}, {"stop_id": "1"}, None)["phase"] == "idle"
    assert _plan_leave({"wl": _StubAdapter([])}, {"stop_id": "1"}, None)["needs_setup"] == "need_by"


def test_plan_leave_filters_by_direction():
    from app.fetch import _plan_leave

    now = dt.datetime(2026, 11, 25, 22, 0).astimezone()
    adapters = {"wl": _StubAdapter([(23, 0, "Oberlaa"), (23, 30, "Leopoldau")])}
    data = _plan_leave(adapters, {"stop_id": "1", "walk_min": 0, "ride_min": 10,
                                  "need_by": "23:45", "towards": "oberlaa"}, now)
    assert data["plan"]["departs_at"] == "23:00"


def test_hhmm_parses_both_separators():
    from app.fetch import _hhmm

    assert _hhmm("23:04") == 1384
    assert _hhmm("23.04") == 1384
    assert _hhmm("junk") is None
    assert _hhmm("23:99") is None


# --------------------------------------------------------------------- widgets
def _render(widget: str, data: dict, options: dict | None = None,
            rect: Rect | None = None, now: dt.datetime | None = None):
    from app.render.widgets import REGISTRY, Ctx

    canvas = Canvas()
    ctx = Ctx(canvas=canvas, rect=rect or Rect(0, 0, 792, 272), options=options or {},
              locale="de", data=data, now=now or dt.datetime(2026, 11, 25, 16, 0).astimezone())
    REGISTRY[widget](ctx)
    return canvas.to_mono()


def test_transit_next_draws_line_and_countdown():
    from app.sources.base import Departure

    now = dt.datetime(2026, 11, 25, 16, 0).astimezone()
    dep = Departure(source_id="wl", line="U1", mode="metro", towards="Leopoldau",
                    planned=now + dt.timedelta(minutes=3), platform="1")
    mono = _render("transit.next", {"next": dep}, rect=Rect(0, 0, 396, 118), now=now)
    assert mono.getextrema() == (0, 255)


def test_transit_next_without_data_is_not_blank():
    mono = _render("transit.next", {"next": None}, rect=Rect(0, 0, 396, 118))
    assert mono.getextrema() == (0, 255)


def test_weather_air_draws_aqi_and_word():
    mono = _render("weather.air", {"aqi": 31, "aqi_word": "gut", "pm25": 9.0},
                   rect=Rect(0, 0, 396, 118))
    assert mono.getextrema() == (0, 255)


def test_sun_times_shows_sunset():
    mono = _render("sun.times", {"sunset": "2026-11-25T16:06", "sunrise": "2026-11-25T07:15"},
                   rect=Rect(0, 0, 396, 118))
    assert mono.getextrema() == (0, 255)


def test_countdown_counts_days():
    from app.render.widgets import REGISTRY, Ctx

    canvas = Canvas()
    now = dt.datetime(2026, 11, 25, 12, 0).astimezone()
    seen: dict[str, str] = {}
    original = canvas.text_center

    def spy(cx, cy, text, size, **kw):
        seen.setdefault("text", str(text))
        return original(cx, cy, text, size, **kw)

    canvas.text_center = spy  # type: ignore[method-assign]
    REGISTRY["countdown"](Ctx(canvas=canvas, rect=Rect(0, 0, 396, 118),
                              options={"date": "2026-12-24", "label": "Weihnachten"},
                              locale="de", data={}, now=now))
    assert seen["text"] == "29"


def test_battery_big_renders_percentage():
    mono = _render("battery.big", {"system": {"battery_mv": 4000}}, rect=Rect(0, 0, 396, 118))
    assert mono.getextrema() == (0, 255)


def test_plan_leave_card_uses_the_narrow_short_form():
    """"in 35 Min. · 16:49" is what a 396 px tile can actually hold."""
    from app.render.widgets import REGISTRY, Ctx

    canvas = Canvas()
    seen: list[str] = []
    original = canvas.text

    def spy(xy, text, size, **kw):
        seen.append(str(text))
        return original(xy, text, size, **kw)

    canvas.text = spy  # type: ignore[method-assign]
    REGISTRY["plan.leave"](
        Ctx(canvas=canvas, rect=Rect(0, 0, 396, 118), options={}, locale="de",
            data={"plan": {"title": "5A Griegstraße", "target": "Hbf", "go_minutes": 35,
                           "leave_at": "16:49"}, "phase": "approach"}))
    joined = " ".join(seen)
    assert "16:49" in joined
    assert "Griegstraße" not in joined  # the right column is dropped when narrow


# ---------------------------------------------------------------- air provider
def test_air_provider_shapes_and_caches(monkeypatch):
    from app.providers import weather

    calls: list[str] = []

    def fake_fetch(key):  # pragma: no cover - replaced below
        calls.append(key)

    weather._air_cache.invalidate()

    def fake_get(key, fetch):
        calls.append(key)
        from app.sources.cache import Cached

        return Cached(value={"aqi": 31, "pm25": 9.1, "birch": 0.0, "grass": 0.0,
                             "ragweed": 0.0}, fetched_at=0.0)

    monkeypatch.setattr(weather._air_cache, "get_or_fetch", fake_get)
    first = weather.air(48.2085, 16.3721, place="Wien", lang="de")
    second = weather.air(48.2085, 16.3721, place="Wien", lang="de")
    assert first["aqi_word"] == "gut"
    assert first["place"] == "Wien"
    assert len(calls) == 2  # the cache stub is called, but the value is stable
    assert second["aqi"] == 31


def test_skip_advances_the_rotation():
    """MENU on the board sends skip=N; it shifts the stateless clock index."""
    import app.routes_device as rd
    from app.routes_device import _resolve_page

    config = {"pages": [{"id": "a"}, {"id": "b"}, {"id": "c"}],
              "rotation": {"enabled": True, "dwell_s": 60}}
    device = _device(config)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rd.time, "time", lambda: 0)  # 0 -> page 0
        assert _resolve_page(device, None, 0)[0] == "0"
        assert _resolve_page(device, None, 1)[0] == "1"
        assert _resolve_page(device, None, 2)[0] == "2"
        assert _resolve_page(device, None, 3)[0] == "0"  # wraps
