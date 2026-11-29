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
from typing import Any

from PIL import Image

from app.render.canvas import HEIGHT, WIDTH, Canvas, Rect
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
    "fullscreen": {"main": Rect(0, 0, WIDTH, HEIGHT)},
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


# --------------------------------------------------------------------- render
def _draw_slot_guides(canvas: Canvas, layout_name: str, slots: dict[str, Rect]) -> None:
    """Hairlines between slots, drawn *under* the widgets.

    Four tiles of text with nothing between them read as one jumble on a 1-bit
    panel (seen on the real board). Drawing the guides first means a widget that
    fills its slot (the plan band) simply covers them, while text-only slots get a
    visible frame for free.
    """
    if len(slots) < 2:
        return
    footer = slots.get("footer")
    bottom = footer.y - 1 if footer is not None else HEIGHT
    if footer is not None:
        canvas.hline(0, WIDTH, bottom, width=1)
    if layout_name == "tiles":
        canvas.vline(WIDTH // 2, 0, bottom, width=1)
        canvas.hline(0, WIDTH, 118, width=1)


def render_page(
    page: dict[str, Any],
    *,
    fetch: Fetch | None = None,
    system: dict[str, Any] | None = None,
    now: datetime | None = None,
    locale: str = "en",
    full_refresh: bool = False,
    band: dict[str, Any] | None = None,
) -> Frame:
    fetch = fetch or _default_fetch
    now = now or datetime.now().astimezone()
    layout_name = str(page.get("layout", "board"))
    slots = LAYOUTS.get(layout_name)
    if slots is None:
        raise ValueError(f"unknown layout {layout_name!r}; known: {sorted(LAYOUTS)}")

    canvas = Canvas()
    _draw_slot_guides(canvas, layout_name, slots)
    used: list[str] = []
    slot_names = list(slots)
    page_label = ""

    for index, widget in enumerate(page.get("widgets") or []):
        wtype = str(widget.get("type", ""))
        handler = REGISTRY.get(wtype)
        if handler is None:
            raise ValueError(f"unknown widget type {wtype!r}; known: {sorted(REGISTRY)}")
        slot = widget.get("slot") or (slot_names[index] if index < len(slot_names) else None)
        if slot not in slots:
            raise ValueError(f"widget wants slot {slot!r}, layout {layout_name!r} has "
                             f"{slot_names}")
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
                        locale=locale, now=now, data=data))
        except Exception as exc:  # one widget must never blank the board
            log.warning("widget %s failed on page %s: %s", wtype, page.get("id"), exc)
            _draw_failed(canvas, slots[slot])
        used.append(wtype)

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
