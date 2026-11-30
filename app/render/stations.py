"""Station signatures: a small 1-bit emblem for the stations everyone knows.

The departure widget already prints the station name in its header when the cell
is tall enough. This module gives the well-known ones a face: the spire for
Stephansplatz, the wheel for Praterstern, the mask for Nestroyplatz. They are
drawn with primitives (no image files, no fonts), so a 1-bit frame stays
deterministic and the wheel is 12 circles' worth of ink, not a bitmap.

Matching is by the watch entry's name: `find("Wien Stephansplatz")` finds the
same signature as `find("Stephansplatz")`, and an unknown name simply gets no
emblem — the widget never invents one.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.render.canvas import Canvas, Rect


@dataclass(frozen=True)
class Station:
    slug: str
    name: str
    motif: str
    aliases: tuple[str, ...]


STATIONS: tuple[Station, ...] = (
    Station("stephansplatz", "Stephansplatz", "Stephansdom",
            ("stephansplatz", "stephanplatz", "stephansdom")),
    Station("karlsplatz", "Karlsplatz", "Karlskirche",
            ("karlsplatz", "karlskirche")),
    Station("praterstern", "Praterstern", "Riesenrad",
            ("praterstern", "riesenrad")),
    Station("westbahnhof", "Westbahnhof", "Westbahnsteig",
            ("westbahnhof", "westbahnhof u3")),
    Station("hauptbahnhof", "Hauptbahnhof", "Hauptbahnhof",
            ("hauptbahnhof", "wien hbf", "hbf", "wien hauptbahnhof")),
    Station("schoenbrunn", "Schönbrunn", "Schloss Schönbrunn",
            ("schönbrunn", "schoenbrunn", "schonbrunn", "schloss schönbrunn")),
    Station("donauinsel", "Donauinsel", "Donauinsel",
            ("donauinsel", "u donauinsel")),
    Station("nestroyplatz", "Nestroyplatz", "Nestroy",
            ("nestroyplatz", "nestroy")),
)

_BY_SLUG = {station.slug: station for station in STATIONS}


def _norm(text: str) -> str:
    """Casefold, strip accents and punctuation, collapse spaces."""
    folded = unicodedata.normalize("NFKD", str(text).casefold())
    plain = "".join(ch for ch in folded if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() else " " for ch in plain)
    return " ".join(cleaned.split())


def find(label: str | None) -> Station | None:
    """The station whose name appears in `label`, or None."""
    text = f" {_norm(label or '')} "
    if not text.strip():
        return None
    best: Station | None = None
    best_len = 0
    for station in STATIONS:
        for alias in station.aliases:
            if f" {_norm(alias)} " in text and len(alias) > best_len:
                # longest alias wins: "wien hauptbahnhof" beats "hbf"
                best, best_len = station, len(alias)
    return best


def _stephansplatz(canvas: Canvas, r: Rect) -> None:
    cx = r.cx
    canvas.draw.polygon([(cx, r.y + 1), (r.x + 4, r.bottom - 2), (r.right - 4, r.bottom - 2)],
                        outline=0, width=2)
    canvas.draw.line([(cx, r.y + 1), (cx, r.y + 8)], fill=0, width=2)      # cross stem
    canvas.draw.line([(cx - 3, r.y + 4), (cx + 3, r.y + 4)], fill=0, width=2)
    canvas.draw.line([(r.x + 2, r.bottom - 1), (r.right - 2, r.bottom - 1)], fill=0, width=2)


def _karlsplatz(canvas: Canvas, r: Rect) -> None:
    cx = r.cx
    canvas.draw.arc([r.x + 4, r.y + 2, r.right - 4, r.y + 16], 180, 360, fill=0, width=2)
    canvas.draw.rectangle([r.x + 3, r.y + 11, r.right - 3, r.bottom - 3], outline=0, width=2)
    canvas.draw.line([(cx - 6, r.y + 12), (cx - 6, r.bottom - 4)], fill=0, width=2)
    canvas.draw.line([(cx + 6, r.y + 12), (cx + 6, r.bottom - 4)], fill=0, width=2)
    canvas.draw.line([(cx, r.y), (cx, r.y + 4)], fill=0, width=2)


def _praterstern(canvas: Canvas, r: Rect) -> None:
    cx, cy = r.cx, r.cy - 1
    radius = min(r.w, r.h) // 2 - 3
    canvas.draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                        outline=0, width=2)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (0.7, 0.7), (-0.7, 0.7),
                   (0.7, -0.7), (-0.7, -0.7)):
        canvas.draw.line([(cx, cy), (cx + dx * radius, cy + dy * radius)], fill=0, width=1)
    canvas.draw.line([(cx - 5, r.bottom - 1), (cx, cy + 2)], fill=0, width=2)
    canvas.draw.line([(cx + 5, r.bottom - 1), (cx, cy + 2)], fill=0, width=2)
    canvas.draw.line([(cx - 8, r.bottom - 1), (cx + 8, r.bottom - 1)], fill=0, width=2)


def _westbahnhof(canvas: Canvas, r: Rect) -> None:
    canvas.draw.rounded_rectangle([r.x + 6, r.y + 3, r.right - 6, r.bottom - 7],
                                  radius=3, outline=0, width=2)
    canvas.draw.rectangle([r.x + 10, r.y + 7, r.right - 10, r.y + 12], outline=0, width=2)
    for x in (r.x + 10, r.right - 14):
        canvas.draw.ellipse([x, r.bottom - 8, x + 6, r.bottom - 2], fill=0)


def _hauptbahnhof(canvas: Canvas, r: Rect) -> None:
    canvas.draw.rectangle([r.x + 2, r.y + 6, r.right - 3, r.bottom - 8], outline=0, width=2)
    for i in range(3):
        x = r.x + 6 + i * 7
        canvas.draw.rectangle([x, r.y + 9, x + 4, r.y + 13], fill=0)
    for x in (r.x + 7, r.right - 13):
        canvas.draw.ellipse([x, r.bottom - 6, x + 6, r.bottom], fill=0)
    canvas.draw.line([(r.x + 2, r.y + 3), (r.right - 3, r.y + 3)], fill=0, width=2)


def _schoenbrunn(canvas: Canvas, r: Rect) -> None:
    canvas.draw.rectangle([r.x + 2, r.y + 12, r.right - 2, r.bottom - 2], outline=0, width=2)
    canvas.draw.polygon([(r.cx, r.y + 4), (r.x + 8, r.y + 12), (r.right - 8, r.y + 12)],
                        outline=0, width=2)
    for i in range(3):
        x = r.x + 6 + i * 7
        canvas.draw.rectangle([x, r.y + 15, x + 4, r.y + 19], fill=0)
    canvas.draw.line([(r.cx, r.y + 4), (r.cx, r.y + 1)], fill=0, width=2)
    canvas.draw.rectangle([r.cx, r.y + 1, r.cx + 5, r.y + 4], fill=0)


def _donauinsel(canvas: Canvas, r: Rect) -> None:
    deck = r.y + 7
    canvas.draw.line([(r.x + 1, deck), (r.right - 1, deck)], fill=0, width=2)
    canvas.draw.arc([r.x + 4, deck - 1, r.right - 4, r.bottom - 4], 0, 180, fill=0, width=2)
    for i in range(3):
        y = r.bottom - 8 + i * 3
        canvas.draw.line([(r.x + 4, y), (r.x + 15, y)], fill=0, width=2)
        canvas.draw.line([(r.x + 19, y), (r.right - 4, y)], fill=0, width=2)


def _nestroyplatz(canvas: Canvas, r: Rect) -> None:
    """A comedy mask: oval head, two eyes, a smile. No ribbons — at 30 px they
    read as noise, and the smile is what makes the shape a mask."""
    canvas.draw.ellipse([r.x + 4, r.y + 1, r.right - 4, r.bottom - 1], outline=0, width=2)
    for x in (r.cx - 6, r.cx + 3):
        canvas.draw.ellipse([x, r.y + 7, x + 4, r.y + 11], fill=0)
    canvas.draw.arc([r.x + 7, r.y + 8, r.right - 7, r.bottom - 4], 15, 165,
                    fill=0, width=2)


_DRAW: dict[str, Callable[[Canvas, Rect], None]] = {
    "stephansplatz": _stephansplatz,
    "karlsplatz": _karlsplatz,
    "praterstern": _praterstern,
    "westbahnhof": _westbahnhof,
    "hauptbahnhof": _hauptbahnhof,
    "schoenbrunn": _schoenbrunn,
    "donauinsel": _donauinsel,
    "nestroyplatz": _nestroyplatz,
}


def draw(canvas: Canvas, rect: Rect, slug: str) -> bool:
    """Draw the emblem into `rect`; False when the slug has no drawing."""
    painter = _DRAW.get(slug)
    if painter is None:
        return False
    # 2 px of air: a 2 px stroke is centred on its coordinate, so a line on the
    # edge of the box would otherwise grow one pixel into the header text
    painter(canvas, rect.inset(2))
    return True


def as_rows() -> list[dict[str, Any]]:
    """What the web UI shows as the list of signatures (name + motif)."""
    return [{"slug": s.slug, "name": s.name, "motif": s.motif} for s in STATIONS]


__all__ = ["STATIONS", "Station", "as_rows", "draw", "find"]