"""Board themes: 1-bit looks for the frame on the wall (app/render/theme.py).

What has to hold:

* the classic theme is the old renderer, byte for byte — nobody's board changes
  until its owner picks a theme;
* every preset still produces an exact 26 928-byte frame;
* dark mode is the light frame's exact bitwise inverse (no glyph gets thinner);
* a texture never touches ink: it only adds pixels, and only outside a halo;
* stored and posted values are sanitised, so junk renders as classic;
* the device page offers the presets, the save endpoint follows the
  `_owned_device` + `_check_csrf` rule, and the preview honours the theme.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from PIL import ImageChops, ImageFilter

from app.db import session_scope
from app.models import Device
from app.render import theme as bt
from app.render.canvas import BYTES_PER_ROW, HEIGHT
from app.render.page import LAYOUTS, render_page, transit_data
from app.sources.base import Departure

ORIGIN = {"origin": "http://testserver"}
NOW = datetime(2026, 11, 30, 8, 15, tzinfo=ZoneInfo("Europe/Vienna"))
FRAME_BYTES = BYTES_PER_ROW * HEIGHT


def _dep(line: str, towards: str, minutes: int) -> Departure:
    when = NOW + timedelta(minutes=minutes)
    return Departure(source_id="wl", line=line, mode="metro", towards=towards,
                     planned=when, real=when, countdown_min=minutes, platform="1",
                     extra={"realtime": True})


DEPARTURES = [_dep("U1", "Oberlaa", 2), _dep("U1", "Leopoldau", 4),
              _dep("U3", "Simmering", 6), _dep("U1", "Oberlaa", 9)]


def _fetch(widget: dict, _page: dict) -> dict:
    if str(widget.get("type", "")).startswith("transit."):
        return transit_data(DEPARTURES, label="Stephansplatz", now=NOW)
    return {}


def _page(layout: str = "board") -> dict:
    slots = list(LAYOUTS[layout])
    widgets = [{"slot": slots[0], "type": "transit.monitor",
                "options": {"rows": 3, "show_platform": True}}]
    if "footer" in slots:
        widgets.append({"slot": "footer", "type": "system.status", "options": {}})
    return {"id": "t", "layout": layout, "widgets": widgets}


def _render(theme: bt.BoardTheme | None = None, layout: str = "board"):
    return render_page(_page(layout), fetch=_fetch, now=NOW, locale="de",
                       system={"battery_mv": 4020, "rssi": -60}, theme=theme)


# ------------------------------------------------------------------ renderer
@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_classic_is_the_old_renderer(layout: str):
    without = _render(None, layout)
    assert _render(bt.CLASSIC, layout).data == without.data
    assert _render(bt.from_dict({}), layout).data == without.data
    assert _render(bt.from_dict({"preset": "klassisch"}), layout).data == without.data


@pytest.mark.parametrize("preset", sorted(bt.PRESETS))
@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_every_preset_renders_a_full_frame(preset: str, layout: str):
    frame = _render(bt.PRESETS[preset][2], layout)
    assert len(frame.data) == FRAME_BYTES
    if preset != "klassisch":
        assert frame.data != _render(None, layout).data


def test_all_presets_including_the_theme_pack():
    assert list(bt.PRESETS) == [
        "klassisch", "catppuccin", "anzeigetafel", "melange", "nachtlinie",
        "arcade", "gameboy", "terminal", "plakat", "comic",
    ]
    assert bt.PRESETS["klassisch"][2] == bt.CLASSIC


def test_the_five_new_looks_are_actually_different():
    """A preset that renders like another one is a wasted card in the gallery."""
    frames = {name: _render(bt.PRESETS[name][2]).data
              for name in ("arcade", "gameboy", "terminal", "plakat", "comic")}
    assert len(set(frames.values())) == 5


@pytest.mark.parametrize("preset", ["arcade", "gameboy", "terminal", "plakat", "comic"])
def test_a_preset_round_trips_through_the_config(preset: str):
    theme = bt.PRESETS[preset][2]
    stored = bt.to_config(theme)
    assert stored["preset"] == preset
    assert bt.from_dict(stored) == theme


def test_pixel_frame_draws_corner_blocks():
    pixel = _render(bt.BoardTheme(frame="pixel"))
    plain = _render(bt.CLASSIC)
    assert pixel.image.getpixel((0, 0)) == 0        # block in the corner
    assert pixel.image.getpixel((6, 6)) == 0        # inside the 12 px block
    assert pixel.data != plain.data
    square = _render(bt.BoardTheme(frame="square"))
    assert square.image.getpixel((6, 6)) != 0       # a plain ring, no block


def test_dark_is_the_exact_inverse_of_light():
    for base in (bt.CLASSIC, bt.BoardTheme(badge="outline", font="mono", guides="dotted")):
        light = _render(replace(base, mode="light")).data
        dark = _render(replace(base, mode="dark")).data
        assert dark == bytes(b ^ 0xFF for b in light)


@pytest.mark.parametrize("texture", [t for t in bt.OPTIONS["texture"] if t != "none"])
def test_texture_keeps_its_distance_from_ink(texture: str):
    plain = _render(bt.CLASSIC).image.convert("L")
    textured = _render(bt.BoardTheme(texture=texture, texture_area="page")).image.convert("L")
    # it only ever adds black: every pixel that was ink is still ink
    assert ImageChops.lighter(plain, textured) == plain
    added = ImageChops.subtract(plain, textured)  # 255 where the texture drew
    assert added.getbbox() is not None, "the texture drew nothing"
    near_ink = plain.filter(ImageFilter.MinFilter(5))  # ink grown by 2 px
    # no added pixel lies inside the grown ink
    assert ImageChops.multiply(added, ImageChops.invert(near_ink)).getbbox() is None


def test_footer_texture_stays_in_the_footer():
    plain = _render(bt.CLASSIC).image.convert("L")
    textured = _render(bt.BoardTheme(texture="checker", texture_area="footer")).image.convert("L")
    box = ImageChops.difference(plain, textured).getbbox()
    footer = LAYOUTS["board"]["footer"]
    assert box is not None and box[1] >= footer.y


def test_badge_styles_differ():
    frames = {style: _render(bt.BoardTheme(badge=style)).data
              for style in bt.OPTIONS["badge"]}
    assert len(set(frames.values())) == len(frames)


# ---------------------------------------------------------------- sanitizer
def test_from_dict_drops_junk():
    assert bt.from_dict(None) == bt.CLASSIC
    assert bt.from_dict("dark") == bt.CLASSIC
    assert bt.from_dict({"mode": "neon", "font": "../../etc/passwd", "badge": 3}) == bt.CLASSIC
    seeded = bt.from_dict({"preset": "catppuccin", "mode": "light", "frame": "spiky"})
    assert seeded == replace(bt.PRESETS["catppuccin"][2], mode="light")


def test_config_roundtrip_and_preset_detection():
    for key, (_name, _note, preset) in bt.PRESETS.items():
        stored = bt.to_config(preset)
        assert stored["preset"] == key
        assert bt.from_dict(stored) == preset
    custom = bt.BoardTheme(mode="dark", texture="grid")
    assert bt.to_config(custom)["preset"] == "eigen"
    assert bt.from_dict(bt.to_config(custom)) == custom


# ---------------------------------------------------------------------- web
def _enroll(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"BT-{uuid.uuid4().hex[:6]}"}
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
            "schema": 3, "locale": "de",
            "pages": [{"id": "home", "name": "Küche", "layout": "board",
                       "widgets": [{"slot": "main", "type": "text.static",
                                    "options": {"text": "Hallo"}},
                                   {"slot": "footer", "type": "system.status",
                                    "options": {}}]}],
        }
        db.commit()
    return device_id


def _stored_theme(device_id: str) -> dict | None:
    with session_scope() as db:
        return (db.get(Device, uuid.UUID(device_id)).config or {}).get("theme")


def test_device_page_offers_every_preset(admin, device_id):
    html = admin.get(f"/devices/{device_id}").text
    assert 'id="board-theme"' in html
    for key in bt.PRESETS:
        assert f'name="preset" value="{key}"' in html
    assert "data-bt-form" in html


def test_saving_a_preset(admin, device_id):
    response = admin.post(f"/devices/{device_id}/theme", data={"preset": "catppuccin"},
                          headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].endswith("#board-theme")
    assert bt.from_dict(_stored_theme(device_id)) == bt.PRESETS["catppuccin"][2]


def test_saving_a_custom_theme_sanitises(admin, device_id):
    form = {"mode": "dark", "font": "mono", "badge": "pill", "guides": "none",
            "texture": "grid", "texture_area": "page", "frame": "<script>"}
    admin.post(f"/devices/{device_id}/theme", data=form, headers=ORIGIN)
    stored = _stored_theme(device_id)
    assert stored["preset"] == "eigen"
    assert stored["frame"] == "none"  # junk fell back to the classic value
    assert stored["texture"] == "grid"


def test_theme_endpoint_needs_csrf(admin, device_id):
    response = admin.post(f"/devices/{device_id}/theme", data={"preset": "melange"})
    assert response.status_code == 403
    assert _stored_theme(device_id) is None


def test_theme_endpoint_needs_ownership(admin):
    # a 404 on an HTML route becomes a redirect to the dashboard with the error
    response = admin.post(f"/devices/{uuid.uuid4()}/theme", data={"preset": "melange"},
                          headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert "Board+nicht+gefunden" in response.headers["location"]


def test_preview_follows_saved_theme_and_query_override(admin, device_id):
    url = f"/devices/{device_id}/preview.png?page=home"
    classic = admin.get(url).content
    dark_preview = admin.get(url + "&preset=anzeigetafel").content
    assert dark_preview != classic
    assert _stored_theme(device_id) is None  # previewing saves nothing
    admin.post(f"/devices/{device_id}/theme", data={"preset": "anzeigetafel"}, headers=ORIGIN)
    assert admin.get(url).content == dark_preview
    assert admin.get(url + "&preset=klassisch").content == classic


def test_board_frame_uses_the_theme(admin, device_id, monkeypatch):
    """The frame the board downloads is drawn with the saved theme."""
    import app.runtime as runtime_module
    from app.routes_device import _device_frame

    seen: list = []
    real_render = runtime_module.render_page

    def spy(page, **kwargs):
        seen.append(kwargs.get("theme"))
        return real_render(page, **kwargs)

    monkeypatch.setattr(runtime_module, "render_page", spy)
    admin.post(f"/devices/{device_id}/theme", data={"preset": "nachtlinie"}, headers=ORIGIN)
    with session_scope() as db:
        _device_frame(db, db.get(Device, uuid.UUID(device_id)), None, None)
    assert seen and seen[-1] == bt.PRESETS["nachtlinie"][2]
