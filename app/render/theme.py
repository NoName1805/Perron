"""Board themes: how a frame *looks*, independent of what it shows.

The panel is 1-bit, so a theme cannot be a colour palette. It is a small set of
monochrome decisions, each one cheap to render and safe for legibility:

* ``mode``     light (black on white) or dark (the whole frame inverted)
* ``font``     sans / condensed / mono / serif — all bold, e-ink eats hairlines
* ``badge``    how a line number is drawn: filled, pill, outline, square
* ``guides``   the separators between slots: line, thick, dotted, none
* ``texture``  an ordered-dither pattern for empty background, kept away from
               ink by a halo so it never touches a glyph
* ``texture_area``  where the texture goes: the footer strip or the whole page
* ``frame``    an outer border: none, square or rounded

A theme lives in the device config as ``config["theme"]`` (plain JSON, no
migration). Anything missing or unknown falls back to the classic look, so an
old config, a hand-edited one or a malicious form post all render as before.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

# field -> {value: German label}; the first value is the classic default
OPTIONS: dict[str, dict[str, str]] = {
    "mode": {"light": "Hell (schwarz auf weiß)", "dark": "Dunkel (weiß auf schwarz)"},
    "font": {"sans": "Sans", "condensed": "Schmal", "mono": "Monospace", "serif": "Serif"},
    "badge": {"filled": "Gefüllt", "pill": "Pille (rund)", "outline": "Umriss",
              "square": "Eckig"},
    "guides": {"line": "Linie", "thick": "Dick", "dotted": "Gepunktet", "none": "Keine"},
    "texture": {"none": "Keine", "dots": "Punkte", "hatch": "Schraffur",
                "grid": "Raster", "checker": "Schachbrett", "brick": "Ziegel",
                "scanline": "Zeilen", "halftone": "Halbton"},
    "texture_area": {"footer": "Fußzeile", "page": "Ganze Seite"},
    "frame": {"none": "Kein Rahmen", "square": "Eckig", "rounded": "Abgerundet",
              "pixel": "Pixel"},
}

LABELS: dict[str, str] = {
    "mode": "Hintergrund",
    "font": "Schrift",
    "badge": "Linien-Badge",
    "guides": "Trennlinien",
    "texture": "Textur",
    "texture_area": "Texturbereich",
    "frame": "Rahmen",
}


@dataclass(frozen=True)
class BoardTheme:
    mode: str = "light"
    font: str = "sans"
    badge: str = "filled"
    guides: str = "line"
    texture: str = "none"
    texture_area: str = "footer"
    frame: str = "none"

    @property
    def dark(self) -> bool:
        return self.mode == "dark"

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


CLASSIC = BoardTheme()

# id -> (name, one-line description, theme)
PRESETS: dict[str, tuple[str, str, BoardTheme]] = {
    "klassisch": (
        "Klassisch",
        "Der bisherige Look: schwarz auf weiß, gefüllte Badges.",
        CLASSIC,
    ),
    "catppuccin": (
        "Catppuccin",
        "Mocha in 1 Bit: dunkler Grund, weiche Pillen, sanft gepunktete Flächen.",
        BoardTheme(mode="dark", font="sans", badge="pill", guides="dotted",
                   texture="dots", texture_area="footer", frame="rounded"),
    ),
    "anzeigetafel": (
        "Anzeigetafel",
        "Wie die alte Bahnsteiganzeige: Monospace, eckige Felder, kein Schnickschnack.",
        BoardTheme(mode="dark", font="mono", badge="square", guides="none",
                   texture="none", texture_area="footer", frame="square"),
    ),
    "melange": (
        "Melange",
        "Kaffeehaus: Serifen, Umriss-Badges, feine Schraffur wie auf Zeitungspapier.",
        BoardTheme(mode="light", font="serif", badge="outline", guides="dotted",
                   texture="hatch", texture_area="footer", frame="rounded"),
    ),
    "nachtlinie": (
        "Nachtlinie",
        "Nachtbus: schmale Schrift, Leuchtröhren-Umrisse, Sternenhimmel im Hintergrund.",
        BoardTheme(mode="dark", font="condensed", badge="outline", guides="thick",
                   texture="dots", texture_area="page", frame="none"),
    ),
    # The theme pack of 2026-11-30: five looks people recognise from a screen or
    # a poster, all of them built from the same knobs (no new fonts, no colours).
    "arcade": (
        "Arcade",
        "8-Bit wie ein Level: Ziegelwand im Hintergrund, eckige Badges, Pixel-Rahmen.",
        BoardTheme(mode="light", font="condensed", badge="square", guides="thick",
                   texture="brick", texture_area="page", frame="pixel"),
    ),
    "gameboy": (
        "Game Boy",
        "Handheld: Schachbrett-LCD, runde Ecken, Monospace wie auf dem kleinen Display.",
        BoardTheme(mode="light", font="mono", badge="outline", guides="dotted",
                   texture="checker", texture_area="footer", frame="rounded"),
    ),
    "terminal": (
        "Terminal",
        "Konsole: Monospace, dicke Trennlinien, technisches Raster in der Fußzeile.",
        BoardTheme(mode="dark", font="mono", badge="square", guides="thick",
                   texture="grid", texture_area="footer", frame="square"),
    ),
    "plakat": (
        "Plakat",
        "Bauhaus: schmale fette Schrift, klare Linien, viel Weißraum.",
        BoardTheme(mode="light", font="condensed", badge="filled", guides="thick",
                   texture="none", texture_area="footer", frame="none"),
    ),
    "comic": (
        "Comic",
        "Pop-Art: Halbton-Punkte im Hintergrund, runde Pillen, kräftiger Rahmen.",
        BoardTheme(mode="light", font="sans", badge="pill", guides="thick",
                   texture="halftone", texture_area="page", frame="square"),
    ),
}


def preset_id(theme: BoardTheme) -> str:
    """The preset this theme equals, or "eigen" for a custom combination."""
    for key, (_name, _note, preset) in PRESETS.items():
        if preset == theme:
            return key
    return "eigen"


def from_dict(raw: Any) -> BoardTheme:
    """Untrusted dict (config, form, query) -> a valid theme.

    A ``preset`` key seeds the values, explicit fields override it, and any value
    that is not in OPTIONS is dropped in favour of the seed. Never raises.
    """
    if not isinstance(raw, dict):
        return CLASSIC
    base = CLASSIC
    preset = raw.get("preset")
    if isinstance(preset, str) and preset in PRESETS:
        base = PRESETS[preset][2]
    changes: dict[str, str] = {}
    for field_name, allowed in OPTIONS.items():
        value = raw.get(field_name)
        if isinstance(value, str) and value in allowed:
            changes[field_name] = value
    return replace(base, **changes)


def to_config(theme: BoardTheme) -> dict[str, str]:
    """What gets stored: every field, plus the preset it came from (for the UI)."""
    return {"preset": preset_id(theme), **theme.as_dict()}


__all__ = ["CLASSIC", "LABELS", "OPTIONS", "PRESETS", "BoardTheme", "from_dict",
           "preset_id", "to_config"]
