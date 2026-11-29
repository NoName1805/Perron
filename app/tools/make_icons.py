"""Generate the PWA/app icons — `python -m app.tools.make_icons`.

The icon is a black "platform board": the panel's own 792x272 proportion in a
small white strip, a bold P, and the two dots a departure row would have. It is
drawn with Pillow, which the project already depends on for rendering, so the
icons are reproducible from the repo instead of being mystery binaries.

Writes into `app/static/icons/`:

    icon-192.png, icon-512.png     the launcher icon, square
    maskable-512.png               same mark, 20 % safe padding for Android masks
    apple-touch-icon.png           180x180, opaque (iOS composites transparency)
    favicon-32.png                 browser tab
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "static" / "icons"

BG = (20, 20, 20)
FG = (255, 255, 255)

_FONT_CANDIDATES = (
    "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/**/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/**/*Bold*.ttf",
)


def _font(size: int) -> ImageFont.FreeTypeFont:
    import glob

    for pattern in _FONT_CANDIDATES:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            try:
                return ImageFont.truetype(hits[0], size)
            except OSError:  # pragma: no cover - unreadable font file
                continue
    return ImageFont.load_default(size)


def draw(size: int, *, padding: float = 0.0) -> Image.Image:
    """One square icon at `size` px. `padding` is the safe margin as a fraction."""
    image = Image.new("RGB", (size, size), BG)
    draw_ctx = ImageDraw.Draw(image)
    inner = size * (1 - 2 * padding)
    left = size * padding

    # the panel: 792x272 is ~2.9:1, so a strip across the middle
    strip_w = inner
    strip_h = strip_w / 2.9
    x0 = left
    y0 = left + (inner - strip_h) / 2
    draw_ctx.rectangle([x0, y0, x0 + strip_w, y0 + strip_h], fill=FG)

    # a departure line and its countdown, at the strip's own scale
    text_x = x0 + strip_w * 0.08
    text_y = y0 + strip_h * 0.34
    try:
        font = _font(int(strip_h * 0.44))
        draw_ctx.text((text_x, text_y), "Perron", font=font, fill=BG, anchor="lm")
    except Exception:  # pragma: no cover - font without glyphs
        pass

    dot_y = y0 + strip_h * 0.78
    radius = max(1, int(strip_h * 0.05))
    for index in range(3):
        cx = x0 + strip_w * (0.62 + index * 0.12)
        draw_ctx.ellipse([cx - radius, dot_y - radius, cx + radius, dot_y + radius], fill=BG)
    return image


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [
        ("icon-192.png", 192, 0.06),
        ("icon-512.png", 512, 0.06),
        ("maskable-512.png", 512, 0.20),
        ("apple-touch-icon.png", 180, 0.04),
        ("favicon-32.png", 32, 0.0),
    ]
    for name, size, padding in jobs:
        image = draw(size, padding=padding)
        image.save(OUT / name, optimize=True)
        print(f"{name:26} {size}x{size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
