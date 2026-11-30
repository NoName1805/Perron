"""1-bit canvas helpers.

Everything is drawn on an 8-bit ("L") canvas and thresholded to 1 bit at the
end: antialiased glyphs + a fixed threshold look far better on e-ink than
drawing directly into a bitonal image, and the output stays exactly
99 bytes/row × 272 rows = 26 928 bytes (decision D11).
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw

from app.render.fonts import font

WIDTH = 792
HEIGHT = 272
THRESHOLD = 140          # >140 -> white, else black. Tuned for DejaVu Bold.
BYTES_PER_ROW = WIDTH // 8  # 99, exact


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    def inset(self, dx: int, dy: int | None = None) -> Rect:
        dy = dx if dy is None else dy
        return Rect(self.x + dx, self.y + dy, self.w - 2 * dx, self.h - 2 * dy)


class Canvas:
    def __init__(self, width: int = WIDTH, height: int = HEIGHT, *,
                 family: str = "sans") -> None:
        self.image = Image.new("L", (width, height), 255)
        self.draw = ImageDraw.Draw(self.image)
        # the board theme's typeface; every text call below goes through it
        self.family = family
        # dark board themes: invert *after* thresholding, so a glyph in dark mode
        # has exactly the pixels it has in light mode, just the other way round
        self.inverted = False

    def font(self, size: int):
        return font(size, family=self.family)

    # ---------------------------------------------------------------- primitives
    def text(self, xy: tuple[int, int], text: str, size: int, *, fill: int = 0,
             anchor: str = "la", bold_size: bool = False) -> None:
        self.draw.text(xy, text, font=self.font(size), fill=fill, anchor=anchor)

    def text_right(self, x_right: int, cy: int, text: str, size: int, *,
                   fill: int = 0) -> None:
        """Right-aligned, vertically centred on `cy` — the counterpart of `lm`."""
        self.text((x_right, cy), text, size, fill=fill, anchor="rm")

    def text_center(self, cx: int, cy: int, text: str, size: int, *,
                    fill: int = 0) -> None:
        self.text((cx, cy), text, size, fill=fill, anchor="mm")

    def rect(self, r: Rect, *, fill: int | None = 0, outline: int | None = None,
             width: int = 1) -> None:
        self.draw.rectangle([r.x, r.y, r.right - 1, r.bottom - 1],
                            fill=fill, outline=outline, width=width)

    def rounded(self, r: Rect, radius: int = 4, *, fill: int | None = 0) -> None:
        self.draw.rounded_rectangle([r.x, r.y, r.right - 1, r.bottom - 1],
                                    radius=radius, fill=fill)

    def hline(self, x0: int, x1: int, y: int, *, width: int = 2) -> None:
        self.draw.rectangle([x0, y, x1 - 1, y + width - 1], fill=0)

    def vline(self, x: int, y0: int, y1: int, *, width: int = 2) -> None:
        self.draw.rectangle([x, y0, x + width - 1, y1 - 1], fill=0)

    # ---------------------------------------------------------------- measuring
    def measure(self, text: str, size: int) -> int:
        box = self.draw.textbbox((0, 0), text, font=self.font(size))
        return box[2] - box[0]

    def fit(self, text: str, size: int, max_w: int) -> str:
        """Truncate with an ellipsis until it fits `max_w` pixels."""
        if self.measure(text, size) <= max_w:
            return text
        ell = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.measure(text[:mid] + ell, size) <= max_w:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + ell

    # ---------------------------------------------------------------- output
    def to_mono(self) -> Image.Image:
        """Threshold to 1-bit; 1 = black in the wire format, so invert PIL's '1'."""
        mono = self.image.point(lambda p: 255 if p > THRESHOLD else 0).convert("1",
                                                                              dither=Image.NONE)
        if self.inverted:
            mono = ImageChops.invert(mono)
        return mono

    def to_device_bytes(self) -> bytes:
        """Wire format: 1 bit/pixel, MSB first, 1 = black, 99 bytes per row."""
        mono = self.to_mono()
        raw = mono.tobytes()          # PIL: bit set = white
        inverted = bytes(b ^ 0xFF for b in raw)
        expected = BYTES_PER_ROW * HEIGHT
        assert len(inverted) == expected, f"frame is {len(inverted)} B, expected {expected} B"
        return inverted
