"""Page composition: layout → widgets → 26 928 raw bytes.

    render_page(page, fetch=..., system=..., now=..., locale="de")
        → Frame(bytes, image, etag, next_wake_s)

`fetch` is injected (the API layer owns the adapters), so the whole renderer is
pure and testable without a network, a device or a clock.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from app.render.canvas import HEIGHT, THRESHOLD, WIDTH, Canvas, Rect
from app.render.theme import CLASSIC, BoardTheme
from app.render.widgets import MIN_SIZE, REGISTRY, Ctx
from app.sources.base import Departure

log = logging.getLogger(__name__)

# --------------------------------------------------------------------- layouts
LAYOUTS: dict[str, dict[str, Rect]] = {
    "board": {
        "main": Rect(0, 0, WIDTH, 236),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    "focus": {                                   # plan/event card on top
        "banner": Rect(0, 0, WIDTH, 62),
        "main": Rect(0, 62, WIDTH, 174),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    "split": {                                   # board + 3 small cells + footer
        # the footer used to be missing here, which meant the battery/RSSI/station
        # line vanished as soon as anybody wanted a side cell (2026-11-25)
        "main": Rect(0, 0, 516, 236),
        # 78/78/80 instead of 76/76/84: three cells of almost equal height read as
        # a column, an 8 px jump reads as a mistake (design review 2026-11-29)
        "aside1": Rect(522, 0, 270, 78),
        "aside2": Rect(522, 78, 270, 78),
        "aside3": Rect(522, 156, 270, 80),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    "tiles": {                                   # 2x2 + footer, four equal widgets
        "tile1": Rect(0, 0, 396, 118),
        "tile2": Rect(396, 0, 396, 118),
        "tile3": Rect(0, 118, 396, 118),
        "tile4": Rect(396, 118, 396, 118),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    # The two- and three-widget layouts keep a footer on purpose: without one
    # there is no cell left for the clock/status line once the cells are taken,
    # and a board nobody can date reads as broken even when it is fine.
    "duo": {                                     # two columns + footer
        "main": Rect(0, 0, 516, 236),
        "aside": Rect(522, 0, 270, 236),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    "stack": {                                   # two rows + footer
        "top": Rect(0, 0, WIDTH, 118),
        "bottom": Rect(0, 118, WIDTH, 118),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    "trio": {                                    # full-width row over two + footer
        "top": Rect(0, 0, WIDTH, 118),
        "bottom1": Rect(0, 118, 396, 118),
        "bottom2": Rect(396, 118, 396, 118),
        "footer": Rect(0, 236, WIDTH, 36),
    },
    "fullscreen": {"main": Rect(0, 0, WIDTH, HEIGHT)},
}

# One German line per layout for the page pickers. The names are code (they end
# up in the config), the labels are what a reader chooses from.
LAYOUT_LABELS: dict[str, str] = {
    "board": "Standard — große Fläche, Fußzeile unten",
    "focus": "Plan-Balken oben, Rest darunter",
    "split": "breite Fläche links, drei kleine rechts",
    "tiles": "vier gleich große Kacheln (2 × 2)",
    "duo": "zwei Spalten (z. B. Abfahrten + Idee) mit Statuszeile",
    "stack": "zwei Reihen über die volle Breite, mit Statuszeile",
    "trio": "breite Reihe oben, zwei Kacheln unten, mit Statuszeile",
    "fullscreen": "eine Kachel über das ganze Display",
}

Fetch = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


@dataclass
class Frame:
    data: bytes
    image: Image.Image
    etag: str
    next_wake_s: int
    widget_types: list[str] = field(default_factory=list)
    full_refresh: bool = False


# --------------------------------------------------------------------- helpers
def transit_data(departures: list[Departure], *, max_rows: int = 4,
                 label: str = "", now: datetime | None = None) -> dict[str, Any]:
    """Turn a departure list into board rows.

    One row per unique (line, towards) — that is how a real station display
    reads — with up to 3 upcoming times per row as the countdown columns.
    """
    groups: dict[tuple[str, str], list[Departure]] = {}
    for dep in departures:
        groups.setdefault((dep.line, dep.towards), []).append(dep)
    ordered = sorted(groups.items(), key=lambda kv: kv[1][0].when)
    rows = [(f"{line} {towards}".strip(), deps[0]) for (line, towards), deps in
            ordered[:max_rows]]
    upcoming = {key: sorted(deps, key=lambda d: d.when)[:3] for key, deps in groups.items()}
    return {"departures": rows, "upcoming": upcoming, "label": label, "now": now}


def _default_fetch(_widget: dict[str, Any], _page: dict[str, Any]) -> dict[str, Any]:
    return {}


def _draw_failed(canvas: Canvas, rect: Rect) -> None:
    """Visible-but-quiet marker in a widget's rect when its data failed."""
    canvas.rect(rect.inset(2), fill=None, outline=0)
    canvas.text((rect.x + 10, rect.cy), "—", 20, anchor="lm")


# ------------------------------------------------------------------ fill space
# Two cells count as neighbours when their facing edges are at most this far
# apart. The split layout keeps a 6 px gutter between the columns and the tiles
# touch exactly; both are one visual boundary, not empty space.
NEIGHBOUR_GAP = 8

# The footer is a strip by definition: it may be absorbed by the cell above it,
# but it never grows into the panel — a battery line stretched over 272 px would
# read as a broken page, not as a footer.
NO_GROW = {"footer"}


def _overlaps(a: Rect, b: Rect) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


def _contains(outer: Rect, inner: Rect) -> bool:
    return (outer.x <= inner.x and outer.y <= inner.y
            and inner.right <= outer.right and inner.bottom <= outer.bottom)


def _bbox(a: Rect, b: Rect) -> Rect:
    x0, y0 = min(a.x, b.x), min(a.y, b.y)
    x1, y1 = max(a.right, b.right), max(a.bottom, b.bottom)
    return Rect(x0, y0, x1 - x0, y1 - y0)


def _touching_slice(free: Rect, ocupado: Rect, gap: int = NEIGHBOUR_GAP) -> Rect | None:
    """The part of `free` that shares an edge with `ocupado`, or None.

    Side-by-side cells share a vertical edge, stacked cells a horizontal one.
    When a cell is wider than its neighbour (a 792 px footer above a 396 px
    tile) only the overlapping slice can be taken; the rest has to stay free
    for the next cell.
    """
    x0, x1 = max(free.x, ocupado.x), min(free.right, ocupado.right)
    y0, y1 = max(free.y, ocupado.y), min(free.bottom, ocupado.bottom)
    side_by_side = min(abs(free.right - ocupado.x), abs(ocupado.right - free.x)) <= gap
    stacked = min(abs(free.bottom - ocupado.y), abs(ocupado.bottom - free.y)) <= gap
    side_by_side = side_by_side and y0 < y1
    stacked = stacked and x0 < x1
    if not side_by_side and not stacked:
        return None
    if side_by_side and (not stacked or abs(free.right - ocupado.x)
                         <= abs(free.bottom - ocupado.y)):
        return Rect(free.x, y0, free.w, y1 - y0)
    return Rect(x0, free.y, x1 - x0, free.h)


def _one_remainder(free: Rect, part: Rect) -> Rect | bool | None:
    """What is left of `free` after `part` was taken; False when it is two strips.

    Taking a slice out of the middle would leave a cell on either side, and a
    free cell has one name in the editor. Splitting it in two would invent a
    slot the drop endpoint cannot handle, so such a merge is refused instead.
    """
    if part == free:
        return None
    if part.y > free.y and part.bottom < free.bottom:
        return False
    if part.x > free.x and part.right < free.right:
        return False
    if part.y > free.y:
        return Rect(free.x, free.y, free.w, part.y - free.y)
    if part.bottom < free.bottom:
        return Rect(free.x, part.bottom, free.w, free.bottom - part.bottom)
    if part.x > free.x:
        return Rect(free.x, free.y, part.x - free.x, free.h)
    if part.right < free.right:
        return Rect(part.right, free.y, free.right - part.right, free.h)
    return None


def expand_slots(slots: dict[str, Rect], widgets: list[dict[str, Any]] | None) -> dict[str, Rect]:
    """Give every occupied cell the free space next to it.

    A page rarely uses all cells of its layout: two widgets in "tiles" would sit
    in the top row and leave the bottom half blank. The renderer therefore grows
    an occupied cell into a free neighbour before drawing, repeatedly, until no
    cell can grow any more — the freed area is never left as a hole. Cells are
    only merged when the result stays rectangular, never overlaps an occupied
    cell, and leaves at most one free remainder (which the editor can still show
    as one droppable cell).

    The widget names keep their meaning: a widget with `slot: main` simply gets a
    bigger rect, so no config migration and no new slot names.
    """
    taken = {str(w.get("slot")) for w in widgets or [] if str(w.get("slot")) in slots}
    merged = dict(slots)
    if not taken:
        return merged
    changed = True
    while changed:
        changed = False
        for free_name in [n for n in merged if n not in taken]:
            for ocupado in [n for n in merged if n in taken and n not in NO_GROW]:
                part = _touching_slice(merged[free_name], merged[ocupado])
                if part is None:
                    continue
                grown = _bbox(merged[ocupado], part)
                # a covered free cell is fine (it vanishes); a covered *widget*
                # is not — that would paint two widgets into each other
                covered: list[str] = []
                blocked = False
                for name, rect in merged.items():
                    if name in (free_name, ocupado) or not _overlaps(grown, rect):
                        continue
                    if name in taken or not _contains(grown, rect):
                        blocked = True
                        break
                    covered.append(name)
                remainder = None if blocked else _one_remainder(merged[free_name], part)
                if blocked or remainder is False:
                    continue
                merged[ocupado] = grown
                for name in covered:
                    merged.pop(name, None)
                if remainder is None:
                    merged.pop(free_name, None)
                else:
                    merged[free_name] = remainder
                changed = True
                break
            if changed:
                break
    return merged


def place_widgets(slots: dict[str, Rect], widgets: list[dict[str, Any]] | None
                  ) -> list[tuple[dict[str, Any], str | None]]:
    """Give every widget a unique, existing slot — the render-time self-heal.

    A saved config can name a slot the layout does not have (a hand-edited
    document, or a page whose layout changed before the remap existed). Raising
    there blanked the whole frame; instead the widget falls back to the first
    free cell, in widget order. A widget that finds no free cell at all is
    returned with `None` and skipped by the caller.
    """
    names = list(slots)
    taken: set[str] = set()
    placed: list[tuple[dict[str, Any], str | None]] = []
    for index, widget in enumerate(widgets or []):
        wanted = str(widget.get("slot") or "")
        if not wanted and index < len(names):
            wanted = names[index]
        if wanted in slots and wanted not in taken:
            slot: str | None = wanted
        else:
            slot = next((name for name in names if name not in taken), None)
        if slot is not None:
            taken.add(slot)
        placed.append((widget, slot))
    return placed


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


# --------------------------------------------------------------------- render
def _guide_h(canvas: Canvas, x0: int, x1: int, y: int, style: str) -> None:
    if style == "none":
        return
    if style == "thick":
        canvas.draw.rectangle([x0, y - 1, x1 - 1, y + 1], fill=0)
    elif style == "dotted":
        # 2x2 dots: a 1 px dotted hairline vanishes at the panel threshold
        for x in range(x0 + 2, x1 - 1, 6):
            canvas.draw.rectangle([x, y - 1, x + 1, y], fill=0)
    else:
        canvas.hline(x0, x1, y, width=1)


def _guide_v(canvas: Canvas, x: int, y0: int, y1: int, style: str) -> None:
    if style == "none":
        return
    if style == "thick":
        canvas.draw.rectangle([x - 1, y0, x + 1, y1 - 1], fill=0)
    elif style == "dotted":
        for y in range(y0 + 2, y1 - 1, 6):
            canvas.draw.rectangle([x - 1, y, x, y + 1], fill=0)
    else:
        canvas.vline(x, y0, y1, width=1)


def _draw_slot_guides(canvas: Canvas, layout_name: str, slots: dict[str, Rect],
                      style: str = "line") -> None:
    """Hairlines between cells, drawn *under* the widgets.

    Four tiles of text with nothing between them read as one jumble on a 1-bit
    panel (seen on the real board). Drawing the guides first means a widget that
    fills its slot (the plan band) simply covers them, while text-only slots get a
    visible frame for free. The board theme picks line, thick, dotted or none.

    The lines follow the cells that are actually drawn — a cell that grew into
    free space has no line running through it — instead of a per-layout list.
    Collinear segments are merged, so the tiles cross stays one clean line.
    """
    if len(slots) < 2:
        return
    rects = list(slots.values())
    vertical: dict[int, list[tuple[int, int]]] = {}
    horizontal: dict[int, list[tuple[int, int]]] = {}
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            if a.right == b.x or b.right == a.x:
                x = a.right if a.right == b.x else b.x
                y0, y1 = max(a.y, b.y), min(a.bottom, b.bottom)
                if y0 < y1:
                    vertical.setdefault(x, []).append((y0, y1))
            if a.bottom == b.y or b.bottom == a.y:
                y = a.bottom if a.bottom == b.y else b.y
                x0, x1 = max(a.x, b.x), min(a.right, b.right)
                if x0 < x1:
                    horizontal.setdefault(y, []).append((x0, x1))
    for y, spans in sorted(horizontal.items()):
        for x0, x1 in _merge_spans(spans):
            _guide_h(canvas, x0, x1, max(0, y - 1), style)
    for x, spans in sorted(vertical.items()):
        for y0, y1 in _merge_spans(spans):
            _guide_v(canvas, x, y0, max(y0 + 1, y1 - 1), style)


# --------------------------------------------------------------------- theme
@lru_cache(maxsize=8)
def _pattern(name: str) -> Image.Image:
    """Full-frame ordered pattern: 0 where a texture pixel goes, 255 elsewhere."""
    def ink(x: int, y: int) -> bool:
        if name == "dots":
            return x % 6 == 0 and y % 6 == 0
        if name == "hatch":
            return (x + y) % 6 == 0
        if name == "grid":
            return x % 10 == 0 or y % 10 == 0
        if name == "checker":
            return (x + y) % 2 == 0
        if name == "brick":
            # 12 px courses with the joints offset every other row: an 8-bit wall
            row = y // 12
            return y % 12 == 0 or (x + (12 if row % 2 else 0)) % 24 == 0
        if name == "scanline":
            return y % 4 == 0
        if name == "halftone":
            return x % 4 == 0 and y % 4 == 0
        return False

    image = Image.new("L", (WIDTH, HEIGHT), 255)
    image.putdata([0 if ink(x, y) else 255 for y in range(HEIGHT) for x in range(WIDTH)])
    return image


def _apply_texture(canvas: Canvas, area: Rect, name: str) -> None:
    """Dither the empty background of `area`, keeping a 3 px halo around ink.

    The halo is what keeps a texture legible on a 1-bit panel: a dot pattern
    that touches a glyph merges with it at the threshold and the letter grows
    fuzz. Dilating the ink mask first means the pattern stops short of every
    stroke, badge and line.
    """
    box = (area.x, area.y, area.right, area.bottom)
    region = canvas.image.crop(box)
    clear = region.point(lambda p: 255 if p > THRESHOLD else 0).filter(ImageFilter.MinFilter(7))
    # 255 exactly where the background is clear *and* the pattern wants a pixel
    mask = ImageChops.subtract(clear, _pattern(name).crop(box))
    region.paste(0, mask=mask)
    canvas.image.paste(region, box[:2])


def _apply_frame(canvas: Canvas, style: str) -> None:
    box = [0, 0, WIDTH - 1, HEIGHT - 1]
    if style == "square":
        canvas.draw.rectangle(box, outline=0, width=3)
    elif style == "pixel":
        # 3 px ring plus 12 px corner blocks: the frame of an 8-bit panel
        canvas.draw.rectangle(box, outline=0, width=3)
        block = 12
        for x in (0, WIDTH - block):
            for y in (0, HEIGHT - block):
                canvas.draw.rectangle([x, y, x + block - 1, y + block - 1], fill=0)
    elif style == "rounded":
        radius = 16
        # clear the four corners outside the curve, then draw the ring
        outside = Image.new("L", (WIDTH, HEIGHT), 255)
        ImageDraw.Draw(outside).rounded_rectangle(box, radius=radius, fill=0)
        canvas.image.paste(255, mask=outside)
        canvas.draw.rounded_rectangle(box, radius=radius, outline=0, width=3)


FRAME_INSET = 5  # 3 px ring + 2 px air, so edge text never touches the frame


def _framed_slots(slots: dict[str, Rect], theme: BoardTheme) -> dict[str, Rect]:
    """With a frame, slots on the panel edge give up FRAME_INSET px on that side.

    Widgets place text 6 px from their rect; a 3 px ring would leave 3 px, and
    the rounded frame's corners would cut through the footer's battery reading.
    The top edge keeps its height: rows are vertically centred, and 5 px less
    would drop a 3-row board below the 78 px a row needs for its platform line.
    """
    if theme.frame == "none":
        return slots
    out: dict[str, Rect] = {}
    for name, r in slots.items():
        left = FRAME_INSET if r.x == 0 else 0
        right = FRAME_INSET if r.right == WIDTH else 0
        bottom = FRAME_INSET if r.bottom == HEIGHT else 0
        out[name] = Rect(r.x + left, r.y, r.w - left - right, r.h - bottom)
    return out


def _apply_theme(canvas: Canvas, slots: dict[str, Rect], theme: BoardTheme) -> None:
    """Texture, frame and inversion: everything a theme does after the widgets."""
    if theme.texture != "none":
        page = Rect(0, 0, WIDTH, HEIGHT)
        area = page if theme.texture_area == "page" else slots.get("footer")
        if area is not None:
            _apply_texture(canvas, area, theme.texture)
    _apply_frame(canvas, theme.frame)
    canvas.inverted = theme.dark


def render_page(
    page: dict[str, Any],
    *,
    fetch: Fetch | None = None,
    system: dict[str, Any] | None = None,
    now: datetime | None = None,
    locale: str = "en",
    full_refresh: bool = False,
    band: dict[str, Any] | None = None,
    theme: BoardTheme | None = None,
) -> Frame:
    fetch = fetch or _default_fetch
    theme = theme or CLASSIC
    now = now or datetime.now().astimezone()
    layout_name = str(page.get("layout", "board"))
    if layout_name not in LAYOUTS:
        log.warning("page %s: unknown layout %r, drawing it as board",
                    page.get("id"), layout_name)
        layout_name = "board"
    slots = _framed_slots(LAYOUTS[layout_name], theme)
    placed = place_widgets(slots, page.get("widgets"))
    slots = expand_slots(slots, [{"slot": slot} for _, slot in placed if slot])

    canvas = Canvas(family=theme.font)
    _draw_slot_guides(canvas, layout_name, slots, theme.guides)
    used: list[str] = []
    page_label = ""

    for index, (widget, slot) in enumerate(placed):
        wtype = str(widget.get("type", ""))
        if slot is None:
            log.warning("page %s: widget #%d (%s) finds no free cell",
                        page.get("id"), index, wtype)
            continue
        handler = REGISTRY.get(wtype)
        if handler is None:
            log.warning("page %s: widget #%d has unknown type %r",
                        page.get("id"), index, wtype)
            _draw_failed(canvas, slots[slot])
            continue
        try:
            data = fetch(widget, page) or {}
            if band and wtype == "plan.catch":
                # the catch band belongs to the device, not to the page config
                data = {**data, **band}
            if data.get("label"):
                page_label = str(data["label"])
            if not data.get("label") and page_label:
                data["label"] = page_label
            if system is not None:
                data.setdefault("system", system)
            handler(Ctx(canvas=canvas, rect=slots[slot],
                        options=dict(widget.get("options") or {}),
                        locale=locale, now=now, data=data, theme=theme))
        except Exception as exc:  # one widget must never blank the board
            log.warning("widget %s failed on page %s: %s", wtype, page.get("id"), exc)
            _draw_failed(canvas, slots[slot])
        used.append(wtype)

    _apply_theme(canvas, slots, theme)
    payload = canvas.to_device_bytes()
    return Frame(
        data=payload,
        image=canvas.to_mono(),
        etag=hashlib.sha256(payload).hexdigest()[:16],
        next_wake_s=next_wake_s(page, used, now, band),
        widget_types=used,
        full_refresh=full_refresh,
    )


def next_wake_s(page: dict[str, Any], widget_types: list[str],
                now: datetime | None = None, band: dict[str, Any] | None = None) -> int:
    """Clamp to [20 s, 4 h]. Transit pages wake fast, clock/weather pages slowly."""
    if "plan.catch" in widget_types:
        # 30 s only while you are actually on the clock (D2)
        phase = (band or {}).get("phase")
        return 30 if phase in ("action", "now") else 60
    if any(w.startswith("transit.") for w in widget_types):
        return 60
    if any(w.startswith(("stocks.", "weather.")) for w in widget_types):
        return 300
    return 900


def validate_page(page: dict[str, Any]) -> list[str]:
    """Return human-readable problems; the web UI runs this before saving."""
    problems: list[str] = []
    layout = page.get("layout", "board")
    if layout not in LAYOUTS:
        problems.append(f"unknown layout {layout!r}")
        return problems
    slots = LAYOUTS[layout]
    seen: set[str] = set()
    for i, widget in enumerate(page.get("widgets") or []):
        wtype = widget.get("type")
        if wtype not in REGISTRY:
            problems.append(f"widget #{i}: unknown type {wtype!r}")
            continue
        slot = widget.get("slot") or (list(slots)[i] if i < len(slots) else None)
        if slot not in slots:
            problems.append(f"widget #{i} ({wtype}): no free slot {slot!r}")
        elif slot in seen:
            problems.append(f"widget #{i} ({wtype}): slot {slot!r} already taken")
        else:
            seen.add(slot)
            # a widget needs a minimum cell, or it paints outside itself — found by
            # the design lint (tests/test_design_bounds.py), which is why the UI must
            # refuse the combination instead of producing an unreadable frame
            rect = slots[slot]
            min_w, min_h = MIN_SIZE.get(wtype, (0, 0))
            if rect.w < min_w or rect.h < min_h:
                problems.append(
                    f"widget #{i} ({wtype}): slot {slot!r} is {rect.w}×{rect.h}, "
                    f"it needs at least {min_w}×{min_h}")
    return problems
