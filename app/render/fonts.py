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


@lru_cache(maxsize=64)
def font(size: int, *, condensed: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = condensed_path() if condensed else regular_path()
    if path is None:
        log.warning("no TrueType font found — falling back to the PIL bitmap font")
        return ImageFont.load_default()
    return ImageFont.truetype(path, size=size)


def font_info() -> dict[str, str | None]:
    return {"regular": regular_path(), "condensed": condensed_path(),
            "dir": str(Path(regular_path()).parent) if regular_path() else None}
