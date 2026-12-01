"""Widgets: each one draws inside its rect and nothing else.

A widget never sees the network, the database or the device — only its rect,
its options, the locale and the slice of data the page composer handed it. That
is what makes "add weather later" a config change (decision D13).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from babel.dates import format_date

from app.i18n import t
from app.render import stations
from app.render.canvas import Canvas, Rect
from app.render.theme import CLASSIC, BoardTheme
from app.sources.base import Departure

# --------------------------------------------------------------------- style
F_LINE = 34          # line badge text
F_DEST = 34          # destination
F_COUNT = 40         # countdown
F_SMALL = 20
F_BIG = 96
BADGE_MIN_W = 66
BADGE_MAX_W = 108
COUNT_COL = 76       # px per countdown column
RADIUS = 5


@dataclass
class Ctx:
    canvas: Canvas
    rect: Rect
    options: dict[str, Any] = field(default_factory=dict)
    locale: str = "en"
    now: datetime | None = None
    data: dict[str, Any] = field(default_factory=dict)
    theme: BoardTheme = CLASSIC

    def t(self, key: str, **params: object) -> str:
        return t(key, self.locale, **params)


# --------------------------------------------------------------------- helpers
def _countdown_text(ctx: Ctx, minutes: int, style: str) -> str:
    return ctx.t("countdown_minutes" if style == "minutes" else "countdown", n=minutes)


def _badge(ctx: Ctx, r: Rect, label: str, *, max_w: int = BADGE_MAX_W) -> Rect:
    """The line number as a badge; returns the rect it occupied.

    Line names are not all "U1": a train board says "REX21", "ICE 1214" or
    "WB 963". The type shrinks until the label fits the pill instead of
    overflowing it. The board theme picks the shape: filled (classic), pill,
    outline or square.
    """
    size = F_LINE
    text_w = ctx.canvas.measure(label, size)
    style = ctx.theme.badge
    pad = 30 if style == "pill" else 22  # the round ends eat into the label
    while text_w + pad > max_w and size > 18:
        size -= 4
        text_w = ctx.canvas.measure(label, size)
    width = max(BADGE_MIN_W, min(max_w, text_w + pad))
    pill = Rect(r.x, r.y + (r.h - min(46, r.h)) // 2, width, min(46, r.h))
    box = [pill.x, pill.y, pill.right - 1, pill.bottom - 1]
    if style == "outline":
        # 3 px: a 1-2 px ring breaks up at the panel's threshold
        ctx.canvas.draw.rounded_rectangle(box, radius=RADIUS + 3, outline=0, width=3)
        ctx.canvas.text_center(pill.cx, pill.cy, label, size, fill=0)
        return pill
    radius = {"pill": pill.h // 2, "square": 0}.get(style, RADIUS)
    ctx.canvas.rounded(pill, radius, fill=0)
    ctx.canvas.text_center(pill.cx, pill.cy, label, size, fill=255)
    return pill


def _is_night(d: Departure) -> bool:
    return bool(d.extra.get("night"))


# --------------------------------------------------------------------- widgets
def transit_monitor(ctx: Ctx) -> None:
    """The departure board. Options: rows, countdown_style, show_platform."""
    label = str(ctx.data.get("label") or "")
    rows: list[tuple[str, Departure]] = ctx.data.get("departures") or []
    if not rows:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy - 12, ctx.t("no_service"), 34)
        if label:
            ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 28, label, F_SMALL)
        return

    # The stations everyone knows get a header: name on the left, a small
    # emblem on the right (Stephansdom, Riesenrad, the mask for Nestroyplatz).
    # It only exists where there is room for it; short cells keep all rows.
    area = ctx.rect
    station = stations.find(label) if ctx.rect.h >= 170 and ctx.rect.w >= 300 else None
    if station is not None:
        header_h = 34
        name = ctx.canvas.fit(label, F_SMALL, ctx.rect.w - 66)
        ctx.canvas.text((ctx.rect.x + 8, ctx.rect.y + 6), name, F_SMALL, anchor="la")
        motif = Rect(ctx.rect.right - 46, ctx.rect.y + 3, 38, 28)
        stations.draw(ctx.canvas, motif, station.slug)
        ctx.canvas.hline(ctx.rect.x + 6, ctx.rect.right - 6, ctx.rect.y + header_h - 3)
        area = Rect(ctx.rect.x, ctx.rect.y + header_h, ctx.rect.w, ctx.rect.h - header_h)

    n = max(1, min(int(ctx.options.get("rows", 3)), len(rows)))
    rows = rows[:n]
    # never stretch a row beyond 78 px — two rows then sit at the top instead of
    # sliding apart, which keeps the look identical for 2, 3 or 4 rows
    row_h = min(78, area.h // n)
    style = str(ctx.options.get("countdown_style", "apostrophe"))
    # 4+ rows get a tighter type scale; only tall rows carry a sub-line
    roomy = row_h >= 66
    f_dest = F_DEST if roomy else 28
    f_count = F_COUNT if roomy else 34
    show_platform = bool(ctx.options.get("show_platform", False)) and row_h >= 78
    max_cols = 3 if area.w >= 600 else 2
    col_w = COUNT_COL if area.w >= 600 else COUNT_COL - 8

    for i, (_label, d) in enumerate(rows):
        top = area.y + i * row_h
        row = Rect(area.x + 6, top, area.w - 12, row_h)

        pill = _badge(ctx, row, d.line)

        # countdown block: up to 3 columns, soonest on the LEFT
        slots = (ctx.data.get("upcoming", {}).get((d.line, d.towards)) or [d])[:max_cols]
        cols = len(slots)
        block_w = cols * col_w
        block_left = row.right - 8 - block_w
        for j, dep in enumerate(slots):
            minutes = dep.minutes_until(ctx.now) if ctx.now else 0
            text = _countdown_text(ctx, minutes, style)
            cell_left = block_left + j * col_w
            cell_right = cell_left + col_w - 8
            ctx.canvas.text_right(cell_right, row.cy, text, f_count)
            if j == 0 and roomy:
                # bar under the soonest departure: "this is the one". Positioned
                # from the real glyph box — PIL's anchor is metric-based, not visual.
                bb = ctx.canvas.draw.textbbox((cell_right, row.cy), text,
                                              font=ctx.canvas.font(f_count), anchor="rm")
                y = min(bb[3] + 6, top + row_h - 5)
                ctx.canvas.hline(cell_left + 6, cell_right, y, width=3)

        # destination
        dest_x = pill.right + 14
        dest = ctx.canvas.fit(d.towards, f_dest, max(60, block_left - dest_x - 10))
        ctx.canvas.text((dest_x, row.cy - (8 if show_platform else 0)), dest, f_dest,
                        anchor="lm")

        if show_platform:
            bits: list[str] = []
            if d.platform:
                bits.append(ctx.t("platform", p=d.platform))
            if _is_night(d):
                bits.append("N")
            if not d.is_realtime:
                bits.append(ctx.t("scheduled"))
            if bits:
                ctx.canvas.text((dest_x, row.cy + 22), " · ".join(bits), F_SMALL, anchor="lm")


def clock_time(ctx: Ctx) -> None:
    """Wall clock. Options: seconds, date."""
    now = ctx.now or datetime.now()
    big = f"{now:%H:%M}" + (f":{now:%S}" if ctx.options.get("seconds") else "")
    default_size = F_BIG if ctx.rect.h >= 140 else 52
    size = int(ctx.options.get("size", default_size))
    while size > 24 and ctx.canvas.measure(big, size) > ctx.rect.w - 12:
        size -= 2
    ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy - (12 if ctx.options.get("date", True) else 0),
                           big, size)
    if ctx.options.get("date", True):
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.bottom - 22,
                               format_date(now, "EEE dd.MM.", locale=ctx.locale), F_SMALL)


def system_status(ctx: Ctx) -> None:
    """Station label · last update · battery/RSSI · attribution — the footer.

    In a narrow cell (the split layout's 270 px column) only the label and the
    timestamp are drawn: cramming icons in 250 px produces overlapping text,
    which on a 1-bit panel reads as a rendering bug.
    """
    sysdata = ctx.data.get("system") or {}
    now = ctx.now or datetime.now()
    y = ctx.rect.cy
    x = ctx.rect.x + 6

    if ctx.rect.w < 420:
        # bare "16:35" instead of "Stand 16:35": at 20 px the prefix costs ~55 px,
        # which is exactly what pushes the station name into "Nestro…" in the
        # split layout's 270 px column
        stamp_text = f"{now:%H:%M}"
        stamp_w = ctx.canvas.measure(stamp_text, F_SMALL)
        label = ctx.data.get("label") or sysdata.get("device_label") or ""
        if label:
            room = ctx.rect.w - 12 - stamp_w - 8
            text = ctx.canvas.fit(label, F_SMALL, room)
            ctx.canvas.text((x, y), text, F_SMALL, anchor="lm")
        ctx.canvas.text_right(ctx.rect.right - 6, y, stamp_text, F_SMALL)
        return

    label = ctx.data.get("label") or sysdata.get("device_label") or ""
    if label:
        text = ctx.canvas.fit(label, F_SMALL, ctx.rect.w // 3)
        ctx.canvas.text((x, y), text, F_SMALL, anchor="lm")
        x += ctx.canvas.measure(text, F_SMALL) + 12

    stamp = ctx.t("updated", time=f"{now:%H:%M}")
    if sysdata.get("stale"):
        stamp = ctx.t("offline_since", time=sysdata.get("last_ok", "?"))
    ctx.canvas.text((x, y), stamp, F_SMALL, anchor="lm")

    right = ctx.rect.right - 6
    if ctx.options.get("attribution"):
        ctx.canvas.text_right(right, y, ctx.t("attribution"), 14)
        right -= 300
    mv = sysdata.get("battery_mv")
    if mv:
        pct = _lipo_percent(int(mv))
        txt = f"{mv / 1000:.2f} V"
        if pct <= 15:
            txt = ctx.t("charge_me")
        ctx.canvas.text_right(right, y, txt, F_SMALL)
        right -= ctx.canvas.measure(txt, F_SMALL) + 14
        _battery_icon(ctx, right - 26, y, pct)
        right -= 40
    rssi = sysdata.get("rssi")
    if rssi is not None:
        _rssi_bars(ctx, right - 22, y, int(rssi))


def text_static(ctx: Ctx) -> None:
    """A free text block (notes, a reminder, a name)."""
    lines = str(ctx.options.get("text", "")).splitlines() or [""]
    size = int(ctx.options.get("size", 28))
    total = len(lines) * (size + 6)
    y = ctx.rect.cy - total // 2 + (size + 6) // 2
    align = ctx.options.get("align", "center")
    for line in lines:
        if align == "left":
            ctx.canvas.text((ctx.rect.x + 8, y), line, size, anchor="lm")
        else:
            ctx.canvas.text_center(ctx.rect.cx, y, line, size)
        y += size + 6


def banner(ctx: Ctx) -> None:
    """Inverted bar — used for the catch-plan card and for alerts."""
    ctx.canvas.rect(ctx.rect, fill=0)
    text = str(ctx.options.get("text") or ctx.data.get("text") or "")
    right = str(ctx.data.get("right") or "")
    narrow = ctx.rect.w < 600
    size = 22 if narrow else 30
    reserve = 0 if (narrow or not right) else 200
    ctx.canvas.text((ctx.rect.x + 12, ctx.rect.cy),
                    ctx.canvas.fit(text, size, ctx.rect.w - 24 - reserve),
                    size, fill=255, anchor="lm")
    if right and not narrow:
        ctx.canvas.text_right(ctx.rect.right - 12, ctx.rect.cy, right, size, fill=255)


def weather_now(ctx: Ctx) -> None:
    """Current conditions. Options: place/lat/lon (chosen in the UI).

    Layout is chosen from the rect, not from a mode switch: in an `aside` cell
    the place line and the high/low are dropped, because at 270x90 px a fourth
    line is just mush.
    """
    w = ctx.data or {}
    if w.get("needs_location"):
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy - 8, "Wetter", 26)
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 22, ctx.t("pick_place"), F_SMALL)
        return
    temp = w.get("temp")
    if temp is None:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, "—", 40)
        return

    roomy = ctx.rect.h >= 130 and ctx.rect.w >= 240
    # A 78 px cell fits description + number, not three lines: the place is dropped
    # and the number shrinks, instead of the place line colliding with the cell
    # below (design review 2026-11-29, split layout).
    tight = ctx.rect.h < 96
    big = 72 if ctx.rect.w >= 300 else 56
    if tight:
        big = 40 if ctx.rect.h < 86 else 48
    elif not roomy:
        big = 44

    desc = str(w.get("desc") or "")
    if desc:
        ctx.canvas.text(
            (ctx.rect.x + 10, ctx.rect.y + 10),
            ctx.canvas.fit(desc, F_SMALL, ctx.rect.w - 20),
            F_SMALL,
            anchor="la",
        )

    # the number is the point of the widget: centre it and let it breathe
    cy = ctx.rect.cy + (6 if roomy else (10 if tight else 4))
    ctx.canvas.text_center(ctx.rect.cx, cy, f"{temp:.0f}°", big)

    if roomy:
        hi, lo = w.get("tmax"), w.get("tmin")
        if isinstance(hi, (int, float)) and isinstance(lo, (int, float)):
            ctx.canvas.text_right(ctx.rect.right - 10, ctx.rect.y + 20,
                                  f"{hi:.0f}° / {lo:.0f}°", F_SMALL)
        bits: list[str] = []
        if isinstance(w.get("precip_prob"), (int, float)):
            bits.append(f"{int(w['precip_prob'])}% Regen")
        if isinstance(w.get("wind_kmh"), (int, float)):
            bits.append(f"{w['wind_kmh']:.0f} km/h")
        if bits:
            ctx.canvas.text((ctx.rect.x + 10, ctx.rect.bottom - 10),
                            ctx.canvas.fit(" · ".join(bits), F_SMALL - 2,
                                           ctx.rect.w - 20),
                            F_SMALL - 2, anchor="ls")
    if w.get("place") and not tight:
        if roomy:
            # bottom row already has rain/wind on the left, so the place balances it
            ctx.canvas.text_right(ctx.rect.right - 10, ctx.rect.bottom - 10,
                                  ctx.canvas.fit(str(w["place"]), F_SMALL, ctx.rect.w // 2),
                                  F_SMALL)
        else:
            # in a 270x90 cell the place is the only bottom line: left, where the
            # eye already is after reading the description above it
            ctx.canvas.text((ctx.rect.x + 10, ctx.rect.bottom - 8),
                            ctx.canvas.fit(str(w["place"]), F_SMALL, ctx.rect.w - 20),
                            F_SMALL, anchor="ls")


def weather_days(ctx: Ctx) -> None:
    """Two or three days side by side. Options: place/lat/lon, days (2-5)."""
    w = ctx.data or {}
    if w.get("needs_location"):
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, ctx.t("pick_place"), F_SMALL)
        return
    forecast = list(w.get("forecast") or [])
    if not forecast:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, "—", 40)
        return
    cols = min(len(forecast), max(2, min(5, int(ctx.options.get("days") or 3))))
    step = ctx.rect.w // cols
    for index, day in enumerate(forecast[:cols]):
        cx = ctx.rect.x + step * index + step // 2
        try:
            stamp = datetime.fromisoformat(str(day.get("date"))).date()
            label = format_date(stamp, format="EEE", locale=ctx.locale)
        except (TypeError, ValueError):
            label = ""
        ctx.canvas.text_center(cx, ctx.rect.y + 16, label, F_SMALL)
        # the rain chance, not the condition word: a number needs no language and
        # no glyph, and "Sprühregen" does not fit 90 px at any size worth reading
        if isinstance(day.get("precip_prob"), (int, float)):
            ctx.canvas.text_center(cx, ctx.rect.cy + 6, f"{int(day['precip_prob'])}%", F_SMALL)
        hi, lo = day.get("tmax"), day.get("tmin")
        if isinstance(hi, (int, float)) and isinstance(lo, (int, float)):
            ctx.canvas.text_center(cx, ctx.rect.bottom - 14, f"{hi:.0f}°/{lo:.0f}°", F_SMALL)
        if index:
            # start below the weekday label: a 1 px line through "So." reads as a
            # crossed-out word rather than as a column separator
            top = max(ctx.rect.y + 34, int(ctx.rect.cy - 4))
            ctx.canvas.vline(ctx.rect.x + step * index, top, ctx.rect.bottom - 8, width=1)


def stocks_quote(ctx: Ctx) -> None:
    quotes = ctx.data.get("stocks") or []
    if not quotes:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, "—", 40)
        return
    n = min(len(quotes), 3 if ctx.rect.h >= 150 else 2)
    step = ctx.rect.h // max(1, n)
    size = 26 if ctx.rect.w >= 260 else 22
    y = ctx.rect.y + step // 2
    for q in quotes[:n]:
        sym = str(q.get("symbol", ""))
        val = q.get("price")
        chg = q.get("change_pct")
        label = ctx.canvas.fit(sym, size, 80)
        ctx.canvas.text((ctx.rect.x + 6, y), label, size, anchor="lm")
        if isinstance(chg, (int, float)):
            # ASCII sign, not ▲/▼: a missing glyph in whichever bold face the
            # host happens to have renders as a tofu box, and the panel is read
            # from three metres away.
            ctx.canvas.text((ctx.rect.x + 84, y), f"{chg:+.1f}%", F_SMALL - 2, anchor="lm")
        if isinstance(val, (int, float)):
            ctx.canvas.text_right(ctx.rect.right - 6, y, f"{val:,.2f}", size)
        y += step


def plan_catch(ctx: Ctx) -> None:
    """'leave in 7 min' card. Data: {"plan": {...}, "phase": "action"}."""
    plan = ctx.data.get("plan") or {}
    if not plan:
        return
    phase = ctx.data.get("phase", "approach")
    ctx.canvas.rect(ctx.rect, fill=0)
    title = str(plan.get("title") or "")
    target = str(plan.get("target") or "")
    right = ""
    if phase == "action":
        left = f"{ctx.t('go_now')}  {plan.get('go_minutes', '?')}'"
        if ctx.rect.w < 560:
            # a tile has no room for a right column; the leave time is the point
            if plan.get("leave_at"):
                left = f"{left} · {plan['leave_at']}"
        else:
            right = " · ".join(x for x in (plan.get("dest"), plan.get("leave_at")) if x)
    elif phase == "now":
        detail = " ".join(x for x in (plan.get("line", ""), plan.get("direction", "")) if x)
        left = f"{ctx.t('now')}  {detail}".rstrip()
        right = str(plan.get("dest") or "")
    elif phase == "missed":
        left = ctx.t("missed", time=plan.get("target", ""))
        right = str(plan.get("dest") or "")
    else:
        # a route plan names where you are going; a catch plan the arrival time
        right = " · ".join(x for x in (title, plan.get("dest") or target) if x)
        # A 396 px tile cannot hold "in 36 Min. losgehen" *and* "5A Griegstraße ·
        # Hbf". Narrow: show the two things you act on — how long you have and
        # the clock time to walk out — and drop the line/target column. Only the
        # "approach" phase gets this rewrite, so "verpasst"/"jetzt los" keep
        # their own short wording.
        if ctx.rect.w < 560:
            left = ctx.t("leave_in_short", n=plan.get("go_minutes", "?"))
            if plan.get("leave_at"):
                left = f"{left} · {plan['leave_at']}"
            right = ""
        else:
            left = ctx.t("leave_in", n=plan.get("go_minutes", "?"))
    reserve = 260 if right else 24
    ctx.canvas.text((ctx.rect.x + 14, ctx.rect.cy), ctx.canvas.fit(left, 34, ctx.rect.w - reserve),
                    34, fill=255, anchor="lm")
    if right:
        ctx.canvas.text_right(ctx.rect.right - 14, ctx.rect.cy,
                              ctx.canvas.fit(right, F_SMALL, 240), F_SMALL, fill=255)


def transit_next(ctx: Ctx) -> None:
    """One huge "next train" card — the widget for a rotation page.

    Options: `show_platform` (default true). The point of this widget is legibility
    from across a room: one line, one destination, one number.
    """
    dep = ctx.data.get("next")
    if dep is None:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, ctx.t("no_service"), 34)
        return
    pad = 16
    # budget the row before drawing: badge, then the countdown (fixed by its
    # glyph size), and whatever is left belongs to the destination. Sizing the
    # destination from the *leftover* is what keeps "Leopoldau" from becoming
    # "Leop…" on a 396 px tile.
    minutes = dep.minutes_until(ctx.now) if ctx.now else 0
    style = str(ctx.options.get("countdown_style", "apostrophe"))
    count_text = _countdown_text(ctx, minutes, style)
    count_size = 84 if ctx.rect.w >= 600 else 60
    count_w = ctx.canvas.measure(count_text, count_size)

    badge_w = 96 if ctx.rect.w >= 600 else 74
    badge_rect = Rect(ctx.rect.x + pad, ctx.rect.y + 12, badge_w, 56)
    _badge(ctx, badge_rect, dep.line)
    ctx.canvas.text_right(ctx.rect.right - pad, ctx.rect.cy - 2, count_text, count_size)

    dest_x = badge_rect.right + 14
    room = ctx.rect.right - pad - count_w - 10 - dest_x
    # shrink to fit rather than truncate: "Alaudaga…" is useless on a board
    dest_size = 40
    while dest_size > 22 and ctx.canvas.measure(dep.towards, dest_size) > max(60, room):
        dest_size -= 4
    ctx.canvas.text((dest_x, ctx.rect.cy - 8),
                    ctx.canvas.fit(dep.towards, dest_size, max(60, room)), dest_size, anchor="lm")
    line_bits = []
    if ctx.options.get("show_platform", True) and dep.platform:
        line_bits.append(ctx.t("platform", p=dep.platform))
    if not dep.is_realtime:
        line_bits.append(ctx.t("scheduled"))
    if line_bits:
        ctx.canvas.text((dest_x, ctx.rect.cy + 20),
                        ctx.canvas.fit(" · ".join(line_bits), F_SMALL - 2, max(60, room)),
                        F_SMALL - 2, anchor="lm")


def weather_air(ctx: Ctx) -> None:
    """Air quality and pollen. Options: place/lat/lon."""
    a = ctx.data or {}
    if a.get("needs_location"):
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, ctx.t("pick_place"), F_SMALL)
        return
    aqi = a.get("aqi")
    if aqi is None:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, "—", 40)
        return
    # a 396x118 tile fits three lines at most: title, number, ONE caption line
    ctx.canvas.text((ctx.rect.x + 10, ctx.rect.y + 10), ctx.t("air"), F_SMALL - 2, anchor="la")
    big = 56 if ctx.rect.h >= 130 else 44
    word = str(a.get("aqi_word") or "")
    if ctx.rect.w < 300 and ctx.canvas.measure(word, F_SMALL) > ctx.rect.w - 90:
        # "sehr schlecht" does not fit beside the number in a 270 px cell
        ctx.canvas.text_center(ctx.rect.cx - 24, ctx.rect.cy - 2, str(int(aqi)), big)
        ctx.canvas.text_center(ctx.rect.cx - 24, ctx.rect.cy + 26, word, F_SMALL - 2)
    else:
        ctx.canvas.text_center(ctx.rect.cx - 30, ctx.rect.cy + 4, str(int(aqi)), big)
        ctx.canvas.text((ctx.rect.cx + 34, ctx.rect.cy + 4), word, F_SMALL, anchor="lm")

    bits: list[str] = []
    if isinstance(a.get("pm25"), (int, float)):
        bits.append(f"PM2.5 {a['pm25']:.0f}")
    pollen = max((v for v in (a.get("birch"), a.get("grass"), a.get("ragweed"))
                  if isinstance(v, (int, float))), default=0)
    if pollen and pollen > 0:
        bits.append(f"{ctx.t('pollen')} {pollen:.0f}")
    if bits:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.bottom - 10,
                               ctx.canvas.fit(" · ".join(bits), F_SMALL - 3,
                                              ctx.rect.w - 16), F_SMALL - 3)


def sun_times(ctx: Ctx) -> None:
    """Sunset big (when it gets dark), sunrise small. Options: place/lat/lon."""
    w = ctx.data or {}
    sunset, sunrise = w.get("sunset"), w.get("sunrise")
    if not sunset:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, "—", 40)
        return

    def clock(value: str) -> str:
        return str(value)[11:16] if len(str(value)) >= 16 else str(value)

    ctx.canvas.text((ctx.rect.x + 10, ctx.rect.y + 10), ctx.t("sunset"), F_SMALL, anchor="la")
    big = 52 if ctx.rect.w >= 260 else 40
    ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 8, clock(sunset), big)
    if sunrise:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.bottom - 10,
                               f"{ctx.t('sunrise')} {clock(sunrise)}", F_SMALL)


def _wrap(ctx: Ctx, text: str, size: int, max_w: int, max_lines: int) -> list[str]:
    """Greedy wrap by measured width, with a trailing ellipsis when it overflows.

    `fit()` truncates to one line; a sentence needs lines. Words that do not fit
    in the last allowed line are dropped and the line gets an ellipsis, so a long
    title never runs under a caption.
    """
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    used = 0
    for word in words:
        candidate = f"{current} {word}".strip()
        if not current or ctx.canvas.measure(candidate, size) <= max_w:
            current = candidate
            used += 1
        else:
            lines.append(current)
            current = word
            used += 1
            if len(lines) == max_lines:
                break
    if len(lines) < max_lines and current:
        lines.append(current)
    elif len(lines) == max_lines and used < len(words):
        lines[-1] = ctx.canvas.fit(f"{lines[-1]} …", size, max_w)
    return lines[:max_lines]


def activity_today(ctx: Ctx) -> None:
    """One free, group-friendly idea for today. Options: offset, tag, area."""
    act = (ctx.data or {}).get("activity")
    if not act:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy - 8, ctx.t("activity"), 26)
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 20, ctx.t("no_idea"), F_SMALL)
        return

    roomy = ctx.rect.w >= 460 and ctx.rect.h >= 120
    title_size = 34 if roomy else 24
    detail_size = 18 if roomy else 14
    area_size = 14

    # Layout bottom-up: the area line is fixed at the bottom, the title takes what
    # it needs (a long name wraps to two lines), and the detail only gets the room
    # that is actually left — otherwise a two-line title pushes it through the
    # caption (seen on a 396x118 tile: "Trabrennbahn Krieau, Zuschauerbereich").
    area = str(act.get("area") or "")
    bottom_reserve = 22 if area else 4
    ctx.canvas.text((ctx.rect.x + 10, ctx.rect.y + 8), ctx.t("activity"), area_size, anchor="la")

    y = ctx.rect.y + 28
    # A title that needs two lines eats the detail line; one size down often fits
    # it on one line, which reads better than a squeezed block.
    title_size_now = title_size
    title_lines = _wrap(ctx, act.get("title", ""), title_size_now, ctx.rect.w - 20, 2)
    if len(title_lines) == 2 and title_size > 20:
        smaller = title_size - 6
        candidate = _wrap(ctx, act.get("title", ""), smaller, ctx.rect.w - 20, 1)
        if len(candidate) == 1 and "…" not in candidate[0]:
            title_size_now, title_lines = smaller, candidate
    title_line_h = int(title_size_now * 1.2)
    # the title itself must fit the cell: in a 78 px split cell a two-line title
    # ran 4 px past the bottom edge (design lint, activity.today in split/aside1)
    fits_lines = max(1, (ctx.rect.bottom - bottom_reserve - y) // title_line_h)
    title_lines = title_lines[:fits_lines]
    for line in title_lines:
        ctx.canvas.text((ctx.rect.x + 10, y), line, title_size_now, anchor="la")
        y += title_line_h

    detail_line_h = int(detail_size * 1.3)
    detail_room = ctx.rect.bottom - bottom_reserve - y
    max_lines = max(0, min(3 if roomy else 2, detail_room // detail_line_h))
    if max_lines:
        for line in _wrap(ctx, act.get("detail", ""), detail_size, ctx.rect.w - 20, max_lines):
            ctx.canvas.text((ctx.rect.x + 10, y), line, detail_size, anchor="la")
            y += detail_line_h

    if area:
        ctx.canvas.text((ctx.rect.x + 10, ctx.rect.bottom - 8),
                        ctx.canvas.fit(area, area_size, ctx.rect.w - 20), area_size, anchor="ls")


def todo_list(ctx: Ctx) -> None:
    """The owner's own list for today. Options: `items` (one per line).

    An item that starts with "x " or "[x] " counts as done and gets a filled
    box; everything else gets an empty box. The list is read-only on the board —
    ticking happens in the page builder, where typing is possible.
    """
    items = [str(item) for item in (ctx.options.get("items") or []) if str(item).strip()]
    ctx.canvas.text((ctx.rect.x + 10, ctx.rect.y + 6), ctx.t("todo"), F_SMALL, anchor="la")
    if not items:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 6, ctx.t("no_todos"), 22)
        return

    line_h = 34 if ctx.rect.h >= 170 else 30
    top = ctx.rect.y + 28
    room = int(max(1, (ctx.rect.bottom - 6 - top) // line_h))
    shown = items[: min(room, 8)]
    size = 26 if ctx.rect.w >= 380 else 22
    box = 14
    text_w = ctx.rect.w - 10 - box - 10 - 10
    for index, raw in enumerate(shown):
        y = top + index * line_h
        done, text = False, raw.strip()
        for prefix in ("[x] ", "x ", "[X] ", "X "):
            if text.startswith(prefix):
                done, text = True, text[len(prefix):]
                break
        box_y = y + (line_h - box) // 2 - 1
        ctx.canvas.rect(Rect(ctx.rect.x + 10, box_y, box, box),
                        fill=0 if done else None, outline=0)
        ctx.canvas.text((ctx.rect.x + 10 + box + 10, y),
                        ctx.canvas.fit(text, size, text_w), size, anchor="la")

    hidden = len(items) - len(shown)
    if hidden > 0:
        ctx.canvas.text_right(ctx.rect.right - 10, ctx.rect.y + 12, f"+{hidden}", F_SMALL)


def countdown(ctx: Ctx) -> None:
    """Days until a date. Options: `date` (YYYY-MM-DD), `label`."""
    try:
        parsed = datetime.fromisoformat(str(ctx.options.get("date") or "")).date()
    except ValueError:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, ctx.t("set_date"), F_SMALL)
        return
    today = (ctx.now or datetime.now()).date()
    days = (parsed - today).days
    label = str(ctx.options.get("label") or "")
    if label:
        ctx.canvas.text((ctx.rect.x + 10, ctx.rect.y + 10),
                        ctx.canvas.fit(label, F_SMALL, ctx.rect.w - 20), F_SMALL, anchor="la")
    body = ctx.t("today") if days == 0 else (ctx.t("tomorrow") if days == 1 else str(days))
    size = 64 if (isinstance(body, str) and len(body) <= 3) else 44
    ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 6, str(body), size)
    if days > 1:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.bottom - 10, ctx.t("days"), F_SMALL)


def battery_big(ctx: Ctx) -> None:
    """Battery percent, voltage and signal — the "is it healthy" card."""
    sysdata = ctx.data.get("system") or {}
    mv = sysdata.get("battery_mv")
    if not mv:
        ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy, "—", 40)
        return
    pct = _lipo_percent(int(mv))
    ctx.canvas.text((ctx.rect.x + 10, ctx.rect.y + 10), ctx.t("battery"), F_SMALL, anchor="la")
    ctx.canvas.text_center(ctx.rect.cx, ctx.rect.cy + 4, f"{pct}%", 64)
    ctx.canvas.text_center(ctx.rect.cx, ctx.rect.bottom - 10, f"{mv / 1000:.2f} V", F_SMALL)
    _battery_icon(ctx, ctx.rect.right - 44, ctx.rect.y + 24, pct)


_WISDOM = {
    "de": [
        "Der Zug fährt pünktlich.\nDu nicht.",
        "Wer zuletzt kommt,\nwartet am längsten.",
        "Ein Board, das lügt,\nist schlimmer als keins.",
        "Heute schon gelächelt?\nDer 5A auch nicht.",
        "Abfahren ist auch\neine Form von Ankommen.",
        "Kein Stress. Die U1\nkommt alle 2 Minuten.",
    ],
    "en": [
        "The train is on time.\nYou are not.",
        "Last to arrive,\nlongest to wait.",
        "A board that lies\nis worse than none.",
        "Smiled today?\nThe 5A didn't either.",
        "Departing is also\na way of arriving.",
        "No rush. The U1\ncomes every 2 minutes.",
    ],
}


def _draw_train(ctx: Ctx) -> None:
    """A little U-Bahn, drawn from rectangles — no font involved, so it looks the
    same on any host. This is the easter egg that always renders."""
    r = ctx.rect
    # A 250x40 cell has no room for a train: clamp everything, and below a
    # threshold say so with type instead of drawing a negative-height rectangle
    # (PIL raises on y1 < y0, which the feature matrix caught at 270x76).
    if r.h < 78 or r.w < 150:
        ctx.canvas.text_center(r.cx, r.cy - 4, "U1", 26)
        ctx.canvas.text_center(r.cx, r.cy + 20, ctx.t("next"), F_SMALL - 4)
        return
    w = max(120, min(r.w - 40, 300))
    h = max(40, min(r.h - 60, 84))
    left = r.cx - w // 2
    top = r.cy - h // 2 - 6
    body = Rect(left, top, w, h)
    ctx.canvas.rounded(body, 12, fill=0)
    # windows
    win_w = max(8, (w - 6 * 14) // 4)
    # on a short body (h ~32) "top + 16 .. top + h - 26" inverts; keep a 4 px band
    win_top = top + 16
    win_bottom = max(win_top + 4, top + h - 26)
    for i in range(4):
        x = left + 14 + i * (win_w + 14)
        ctx.canvas.draw.rectangle([x, win_top, x + win_w, win_bottom], fill=255)
    # wheels
    for cx in (left + w // 4, left + 3 * w // 4):
        ctx.canvas.draw.ellipse([cx - 11, top + h - 4, cx + 11, top + h + 18], fill=0)
    # no caption: the train is the joke, and a label only competed with the tile edge


def egg(ctx: Ctx) -> None:
    """A small surprise. Options: `chance` (0-100, default 15).

    Deterministic per hour, so a frame is stable inside its minute (the ETag would
    otherwise change on every render and defeat the 304 path), but it changes as
    the day goes on. It never draws nothing: when the dice miss, the train shows.
    """
    chance = int(ctx.options.get("chance") or 15)
    stamp = ctx.now or datetime.now()
    roll = (stamp.toordinal() * 13 + stamp.hour) % 100
    if roll < chance:
        lines = _WISDOM["de" if ctx.locale.startswith("de") else "en"]
        text = lines[(stamp.toordinal() + stamp.hour) % len(lines)]
        y = ctx.rect.cy - 20
        for line in text.split("\n"):
            ctx.canvas.text_center(ctx.rect.cx, y, line, 30)
            y += 38
        return
    _draw_train(ctx)


# One German line per widget type: what it shows and which data it needs. The
# device page prints it in the Add-widget dropdown (title=) and at the top of
# every widget's <details> block, so the editor explains itself (task T1).
#: Minimum cell (w, h) a widget can be drawn into without painting outside itself.
#: Enforced by `validate_page`, and the reason the design lint only tests combos
#: that a user can actually configure.
MIN_SIZE: dict[str, tuple[int, int]] = {
    "transit.monitor": (320, 90),
    "transit.next": (300, 88),
    "weather.now": (170, 72),
    "weather.days": (210, 64),
    "weather.air": (170, 64),
    "sun.times": (150, 64),
    "clock.time": (140, 60),
    "system.status": (200, 30),
    "text.static": (90, 24),
    "banner": (200, 24),
    "plan.catch": (260, 40),
    "plan.leave": (260, 40),
    "countdown": (150, 64),
    "battery.big": (150, 64),
    "activity.today": (200, 64),
    "todo.list": (220, 84),
    "egg": (120, 40),
}

WIDGET_DESCRIPTIONS: dict[str, str] = {
    "transit.monitor": "Abfahrten: die nächsten Züge, Busse oder Bims an deinen "
                       "Haltestellen, mit Countdown. Bekannte Stationen bekommen ein "
                       "kleines Symbol im Kopf (Stephansdom, Riesenrad, Nestroy-Maske). "
                       "Braucht mindestens eine Haltestelle.",
    "transit.next": "Der nächste Abgang als große Karte: eine Linie, ein Ziel, ein "
                    "Countdown. Braucht eine Haltestelle mit Linien.",
    "clock.time": "Uhrzeit, optional mit Sekunden und Datum. Braucht keine weiteren Angaben.",
    "system.status": "Fußzeile: Stationsname, letzte Aktualisierung, Akkustand und "
                     "WLAN-Signal. Braucht keine weiteren Angaben.",
    "text.static": "Freier Text für Notizen, Namen oder Erinnerungen. Braucht nur den Text.",
    "banner": "Schwarzer Balken für eine kurze Meldung, zum Beispiel eine Erinnerung. "
              "Braucht nur den Text.",
    "weather.now": "Aktuelles Wetter: Temperatur, Regenchance und Wind. Braucht einen Ort.",
    "weather.days": "Vorhersage für 2 bis 5 Tage mit Regenchance und Höchst- und "
                    "Tiefstwerten. Braucht einen Ort.",
    "weather.air": "Luftqualität und Pollen. Braucht einen Ort.",
    "sun.times": "Sonnenuntergang groß, Sonnenaufgang klein. Braucht einen Ort.",
    "stocks.quote": "Aktienkurse mit Tagesänderung. Braucht eine Liste von Symbolen, "
                    "zum Beispiel AAPL, MSFT.",
    "plan.catch": "Losgeh-Karte für einen Anschluss: zeigt, wann du losgehen musst, "
                  "damit du ihn noch erreichst. Braucht eine Haltestelle und eine "
                  "Ankunftszeit (need_by).",
    "plan.leave": "Losgeh-Karte: rechnet aus der Ankunftszeit (need_by) zurück, wann du "
                  "losgehen musst. Braucht eine Haltestelle mit Linien.",
    "countdown": "Tage bis zu einem Datum, zum Beispiel noch 12 Tage. Braucht ein Datum "
                 "und optional eine Beschriftung.",
    "battery.big": "Akkustand in Prozent und Volt plus Signalstärke. Braucht keine "
                   "weiteren Angaben.",
    "egg": "Kleine Überraschung: mal ein Spruch, mal eine gezeichnete U-Bahn. Braucht "
           "keine weiteren Angaben.",
    "activity.today": "Eine kostenlose Gruppen-Idee für heute in Wien: Parks, freie "
                      "Museen, Wanderungen, Märkte. Aus einer gepflegten Liste, nach "
                      "Wochentag und Jahreszeit gefiltert — keine Live-Events.",
    "todo.list": "Deine eigene Liste für heute: offene Punkte mit leerem Kästchen, "
                 "erledigte mit gefülltem. Braucht nur die Einträge aus dem Editor.",
}


# One German sentence per option field, keyed by widget type and input name. The
# device page prints it as <span class="help"> next to the field, with an example
# wherever a bare number or id would be ambiguous ("z. B. 00:12"), so nobody has
# to guess what a form wants (task T2). A field that is not listed here renders
# without a hint — and the test in tests/test_option_hints.py fails on it.
_PLACE_HINT = "Ort suchen und den Treffer anklicken — z. B. St. Pölten."

WIDGET_OPTION_HINTS: dict[str, dict[str, str]] = {
    "transit.monitor": {
        "source": "Welches Netz durchsucht wird, z. B. Wiener Linien — bei "
                  "Haltestellen außerhalb Wiens das passende Netz wählen.",
        "lines": "Nur die angehakten Linien anzeigen, z. B. nur U2 — Haken weg "
                 "heißt: die Linie verschwindet vom Board.",
        "lines_text": "Weitere Linien mit Komma ergänzen, z. B. 4, 7 — für Linien, "
                      "die oben noch fehlen.",
        "rows": "Wie viele Abfahrten untereinander stehen, z. B. 3 (erlaubt sind 1 bis 6).",
        "direction": "Nur Abfahrten in diese Richtung, z. B. Hütteldorf — leer lassen "
                     "zeigt beide Richtungen.",
        "q": "Haltestelle suchen und in der Trefferliste „Hinzufügen“ drücken — "
             "z. B. Volkstheater.",
    },
    "weather.now": {"q": _PLACE_HINT},
    "weather.days": {
        "q": _PLACE_HINT,
        "days": "Wie viele Tage die Vorhersage zeigt, z. B. 3 (erlaubt sind 2 bis 5).",
    },
    "weather.air": {"q": _PLACE_HINT},
    "sun.times": {"q": _PLACE_HINT},
    "stocks.quote": {
        "symbols": "Bis zu vier Yahoo-Kürzel mit Komma, z. B. AAPL, ^GSPC, EURUSD=X — "
                   "das Dach ^ steht für Indizes.",
    },
    "plan.leave": {
        "stop_id": "Haltestelle, an der du einsteigst, als Kennung — z. B. 60200916 "
                   "(nicht der Name).",
        "label": "Was auf der Karte als Ziel steht, z. B. Hbf.",
        "walk_min": "Fußweg zur Haltestelle in Minuten, z. B. 10 — wird von der "
                    "Abfahrtszeit abgezogen.",
        "ride_min": "Fahrzeit bis zum Ziel in Minuten, z. B. 15 — so früh muss der "
                    "Zug dort sein.",
        "need_by": "Späteste Ankunft am Ziel als Uhrzeit, z. B. 00:12 = letzter Zug "
                   "nach St. Pölten.",
        "towards": "Nur Züge in diese Richtung zählen, z. B. Reumannplatz — leer "
                   "lassen nimmt alle.",
    },
    "countdown": {
        "date": "Zieldatum, z. B. 24.12.2026 — das Board zählt die Tage bis dahin.",
        "label": "Was über der Zahl steht, z. B. Weihnachten.",
    },
    "egg": {
        "chance": "Wie oft die Überraschung gewinnt, in Prozent, z. B. 15 — sonst "
                  "zeichnet das Board die U-Bahn.",
    },
    "todo.list": {
        "items": "Eine Aufgabe pro Zeile, z. B. Müll rausbringen — ein „x “ "
                 "davor heißt: erledigt.",
    },
}


REGISTRY: dict[str, Callable[[Ctx], None]] = {
    "transit.monitor": transit_monitor,
    "transit.next": transit_next,
    "clock.time": clock_time,
    "system.status": system_status,
    "text.static": text_static,
    "banner": banner,
    "weather.now": weather_now,
    "weather.days": weather_days,
    "weather.air": weather_air,
    "sun.times": sun_times,
    "stocks.quote": stocks_quote,
    "plan.catch": plan_catch,
    "plan.leave": plan_catch,  # same card, data computed by app/fetch.py
    "countdown": countdown,
    "activity.today": activity_today,
    "todo.list": todo_list,
    "battery.big": battery_big,
    "egg": egg,
}


# --------------------------------------------------------------------- icons
def _battery_icon(ctx: Ctx, x: int, cy: int, pct: int) -> None:
    w, h = 26, 13
    top = cy - h // 2
    ctx.canvas.draw.rectangle([x, top, x + w - 1, top + h - 1], outline=0, width=2)
    ctx.canvas.draw.rectangle([x + w, top + 4, x + w + 3, top + h - 5], fill=0)
    fill_w = int((w - 6) * max(0, min(100, pct)) / 100)
    if fill_w > 0:
        ctx.canvas.draw.rectangle([x + 3, top + 3, x + 2 + fill_w, top + h - 4], fill=0)


def _rssi_bars(ctx: Ctx, x: int, cy: int, rssi: int) -> None:
    # -50 dBm -> 4 bars, -90 dBm -> 1 bar
    level = 4 if rssi > -60 else 3 if rssi > -70 else 2 if rssi > -80 else 1
    for i in range(4):
        h = 4 + i * 3
        left = x + i * 7
        if i < level:
            ctx.canvas.draw.rectangle([left, cy + 7 - h, left + 5, cy + 7], fill=0)
        else:
            ctx.canvas.draw.rectangle([left, cy + 7 - h, left + 5, cy + 7], outline=0)


_LIPO = [(4200, 100), (4100, 92), (4000, 80), (3900, 68), (3800, 55),
         (3700, 42), (3600, 28), (3500, 15), (3400, 6), (3300, 0)]


def _lipo_percent(mv: int) -> int:
    for threshold, pct in _LIPO:
        if mv >= threshold:
            return pct
    return 0
