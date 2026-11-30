"""Fonts for the 1-bit renderer.

Only bold weights: e-ink at 0.1755 mm pitch eats hairlines. DejaVu Sans Bold is
present on every Linux and reproduces the look of a station display; the
condensed variant buys extra characters for long destination names.
"""

from __future__ import annotations

import glob
import logging
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

log = logging.getLogger(__name__)

_SEARCH = (
    "/usr/share/fonts/dejavu*/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu*/DejaVuSansCondensed-Bold.ttf",
    "/usr/share/fonts/**/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/**/NotoSans-Bold.ttf",
    "/usr/share/fonts/**/*Bold*.ttf",
)
_CONDENSED_SEARCH = (
    "/usr/share/fonts/dejavu*/DejaVuSansCondensed-Bold.ttf",
    "/usr/share/fonts/**/DejaVuSansCondensed-Bold.ttf",
)
# Board themes (app/render/theme.py). fonts-dejavu-core ships Mono and Serif
# bold; Condensed needs fonts-dejavu-extra. A family that is missing falls back
# to the regular bold sans, so a theme never breaks a frame — it only looks
# less distinct.
_MONO_SEARCH = (
    "/usr/share/fonts/dejavu*/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/**/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/**/LiberationMono-Bold.ttf",
    "/usr/share/fonts/**/NotoSansMono-Bold.ttf",
)
_SERIF_SEARCH = (
    "/usr/share/fonts/dejavu*/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/**/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/**/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/**/NotoSerif-Bold.ttf",
)
FAMILIES = ("sans", "condensed", "mono", "serif")


def _find(patterns: tuple[str, ...]) -> str | None:
    for pattern in patterns:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return hits[0]
    return None


@lru_cache(maxsize=1)
def regular_path() -> str | None:
    return _find(_SEARCH)


@lru_cache(maxsize=1)
def condensed_path() -> str | None:
    return _find(_CONDENSED_SEARCH) or regular_path()


@lru_cache(maxsize=1)
def mono_path() -> str | None:
    return _find(_MONO_SEARCH) or regular_path()


@lru_cache(maxsize=1)
def serif_path() -> str | None:
    return _find(_SERIF_SEARCH) or regular_path()


def family_path(family: str) -> str | None:
    if family == "condensed":
        return condensed_path()
    if family == "mono":
        return mono_path()
    if family == "serif":
        return serif_path()
    return regular_path()


@lru_cache(maxsize=256)
def font(size: int, *, condensed: bool = False,
         family: str = "sans") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = family_path("condensed" if condensed else family)
    if path is None:
        log.warning("no TrueType font found — falling back to the PIL bitmap font")
        return ImageFont.load_default()
    return ImageFont.truetype(path, size=size)


def font_info() -> dict[str, str | None]:
    return {"regular": regular_path(), "condensed": condensed_path(),
            "dir": str(Path(regular_path()).parent) if regular_path() else None}
