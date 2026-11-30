"""Themes: presets, the custom-theme editor shell, and the boot wiring.

Themes live entirely in the browser (localStorage, see static/theme.js), so the
server-side contract is small: every page loads the boot script before paint,
the account page carries the editor shell, the stylesheet routes everything
through the tokens a theme overrides, and the built-in presets stay readable.
No browser runs in this suite; the presets are read straight out of theme.js
and their contrast is checked here in Python.
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
TOKENS = ["bg", "card", "ink", "muted", "line", "accent", "accent-ink", "ok", "warn", "err"]


def _presets() -> list[dict]:
    source = (STATIC / "theme.js").read_text(encoding="utf-8")
    block = source.split("var PRESETS = [", 1)[1].split("\n  ];", 1)[0]
    presets = []
    # one chunk per preset: everything from one `id:` to the next
    for chunk in re.split(r"\n    \{\n", block)[1:]:
        preset = {"id": re.search(r'id: "([^"]+)"', chunk).group(1)}
        colors_src = re.search(r"colors: \{(.*?)\}", chunk, re.S).group(1)
        preset["colors"] = dict(re.findall(r'"?([a-z-]+)"?: "(#[0-9a-fA-F]{6})"', colors_src))
        presets.append(preset)
    return presets


def _lum(hex_: str) -> float:
    def ch(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    n = int(hex_[1:], 16)
    return 0.2126 * ch(n >> 16 & 255) + 0.7152 * ch(n >> 8 & 255) + 0.0722 * ch(n & 255)


def _contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def test_four_presets_including_catppuccin():
    presets = _presets()
    ids = [p["id"] for p in presets]
    assert len(ids) == 4, ids
    assert "catppuccin" in ids
    for preset in presets:
        assert sorted(preset["colors"]) == sorted(TOKENS), preset["id"]


def test_catppuccin_uses_the_official_mocha_palette():
    mocha = next(p for p in _presets() if p["id"] == "catppuccin")["colors"]
    assert mocha["card"] == "#1e1e2e"  # base
    assert mocha["ink"] == "#cdd6f4"  # text
    assert mocha["accent"] == "#cba6f7"  # mauve


def test_presets_are_readable():
    for preset in _presets():
        c = preset["colors"]
        assert _contrast(c["ink"], c["bg"]) >= 4.5, preset["id"]
        assert _contrast(c["ink"], c["card"]) >= 4.5, preset["id"]
        assert _contrast(c["accent-ink"], c["accent"]) >= 4.5, preset["id"]
        assert _contrast(c["muted"], c["card"]) >= 3, preset["id"]


def test_boot_script_runs_before_paint_on_every_page(client):
    html = client.get("/login").text
    head = html.split("</head>", 1)[0]
    tag = re.search(r'<script src="/static/theme.js"[^>]*>', head)
    assert tag, "theme.js must be in <head>"
    assert "defer" not in tag.group(0) and "async" not in tag.group(0)
    # served from 'self', so the CSP needs no 'unsafe-inline' for it
    assert client.get("/static/theme.js").status_code == 200


def test_account_page_has_the_editor(admin):
    html = admin.get("/account").text
    for hook in (
        "data-theme-editor",
        "data-theme-gallery",
        "data-theme-fields",
        "data-theme-save",
        "data-theme-import",
        "data-theme-export",
    ):
        assert hook in html, hook


def test_stylesheet_routes_font_and_radius_through_tokens():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert "--font:" in css
    assert "font: 16px/1.5 var(--font)" in css
    # controls follow the theme's corner radius instead of a fixed 10 px
    assert "border-radius: 10px" not in css


def test_service_worker_caches_theme_script():
    sw = (STATIC / "sw.js").read_text(encoding="utf-8")
    assert "'/static/theme.js'" in sw


def test_sanitizer_only_accepts_plain_hex():
    # the import path must not let arbitrary CSS through a colour value
    source = (STATIC / "theme.js").read_text(encoding="utf-8")
    assert "var HEX = /^#[0-9a-f]{6}$/i;" in source
