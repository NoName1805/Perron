"""Catch engine — pure phase evaluation (no DB, no network, no clock).

A plan says "I need the U3 towards Simmering at 18:40, and I need 9 minutes to
get to the platform". Everything here is a function of (plan, now, departures):

    idle → approach → action → now → missed → done

Keeping it pure is what makes the phase table testable: the tests feed fixed
datetimes and assert the phase, never sleeping or hitting the network.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Protocol

log = logging.getLogger(__name__)

#: window after the target in which a plan still counts as "active"
GRACE_MIN = 15
#: how late a departure still counts as "yours" when matching the feed
MATCH_MIN = 10
#: after this many minutes past the departure the plan is "missed"
MISSED_AFTER_MIN = 2
#: rows above this are "act now", at or below it you are on the clock
ACTION_MIN = 15

_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"})


def fold(text: str) -> str:
    """"Simmering" vs "SIMERING" vs "Größenwahn" — same thing to a human."""
    return (text or "").casefold().translate(_UMLAUTS).strip()


class _Departure(Protocol):
    line: str
    towards: str
    planned: datetime
    real: datetime | None


@dataclass(frozen=True)
class PlanSpec:
    """The fields the engine needs — the DB model maps onto this."""

    id: str
    title: str
    line: str
    direction: str | None
    target_time: time
    # route plans: where the trip ends and how long it takes (0 = not a route)
    stop_name: str = ""
    dest_name: str = ""
    ride_min: int = 0
    walk_min: int = 0
    target_date: date | None = None
    weekdays: tuple[int, ...] | None = None  # 0 = Monday … 6 = Sunday
    lead_minutes: int = 10
    warns_before_minutes: int = 60
    mode: str = "catch"  # catch | leave_by
    completed: bool = False


@dataclass(frozen=True)
class Evaluation:
    phase: str  # approach | action | now | missed | done
    target_at: datetime
    go_minutes: int | None
    departure_at: datetime | None = None
    scheduled: bool = False  # no realtime feed for this departure


# ------------------------------------------------------------------ schedule
def occurs_on(spec: PlanSpec, day: date) -> bool:
    if spec.target_date is not None:
        return spec.target_date == day
    if spec.weekdays:
        return day.weekday() in spec.weekdays
    return True  # daily


def _target_at(spec: PlanSpec, day: date, tz) -> datetime:
    return datetime.combine(day, spec.target_time, tzinfo=tz)


def _missed_until(spec: PlanSpec, target: datetime) -> datetime:
    """How long "missed 18:40" stays on screen."""
    if spec.target_date is not None:
        return target + timedelta(hours=24)  # one-off: a day to notice
    # recurring: reset with the next service day, at 04:00
    reset = (target + timedelta(days=1)).replace(hour=4, minute=0, second=0, microsecond=0)
    return min(target + timedelta(hours=12), reset)


def candidate_targets(spec: PlanSpec, now: datetime, tz) -> list[datetime]:
    """Occurrences near `now`, earliest first (yesterday matters for midnight)."""
    out: list[datetime] = []
    for offset in (-1, 0, 1):
        day = now.date() + timedelta(days=offset)
        if occurs_on(spec, day):
            out.append(_target_at(spec, day, tz))
    return sorted(out)


# -------------------------------------------------------------------- matching
def match_departure(
    spec: PlanSpec, target: datetime, departures: Iterable[_Departure]
) -> _Departure | None:
    """The departure that *is* this plan: same line, right direction, ±10 min."""
    wanted_line = fold(spec.line)
    wanted_dir = fold(spec.direction or "")
    best: tuple[float, _Departure] | None = None
    for dep in departures:
        if fold(dep.line) != wanted_line:
            continue
        if wanted_dir and wanted_dir not in fold(dep.towards):
            continue
        when = dep.real or dep.planned
        delta = abs((when - target).total_seconds())
        if delta > MATCH_MIN * 60:
            continue
        if best is None or delta < best[0]:
            best = (delta, dep)
    return best[1] if best else None


def _minutes_between(a: datetime, b: datetime) -> int:
    return round((a - b).total_seconds() / 60)


# ------------------------------------------------------------------ evaluation
def evaluate(
    spec: PlanSpec,
    now: datetime,
    *,
    tz,
    departures: Iterable[_Departure] = (),
) -> Evaluation | None:
    """Phase for this plan at `now`, or None when it is idle (off the window)."""
    if spec.completed:
        return None

    live: datetime | None = None
    missed: datetime | None = None
    for target in candidate_targets(spec, now, tz):
        start = target - timedelta(minutes=spec.warns_before_minutes)
        if now < start:
            continue
        if now <= target + timedelta(minutes=GRACE_MIN):
            live = target  # keep the latest live occurrence
        elif now < _missed_until(spec, target):
            missed = target

    if live is not None:
        target, kind = live, "live"
    elif missed is not None:
        target, kind = missed, "missed"
    else:
        return None
    departure = None if spec.mode == "leave_by" else match_departure(spec, target, departures)
    departure_at = (departure.real or departure.planned) if departure else None
    scheduled = departure is None or departure.real is None

    # the wall clock we are counting down to: the real departure when we have it,
    # otherwise the plan's target (and the band is marked "scheduled")
    anchor = departure_at or target
    go_minutes = _minutes_between(anchor, now) - spec.lead_minutes

    if kind == "missed" or now > anchor + timedelta(minutes=MISSED_AFTER_MIN):
        return Evaluation("missed", target, go_minutes, departure_at, scheduled)

    if go_minutes > ACTION_MIN:
        phase = "approach"
    elif go_minutes > 0:
        phase = "action"
    elif go_minutes >= -MISSED_AFTER_MIN:
        phase = "now"
    else:  # anchored in the past but not yet past the missed threshold
        phase = "missed"

    return Evaluation(phase, target, go_minutes, departure_at, scheduled)


# ------------------------------------------------------------------------ band
PHASE_PRIORITY = {"now": 0, "action": 1, "approach": 2, "missed": 3}


def band_from(spec: PlanSpec, evaluation: Evaluation, *, locale: str = "de") -> dict[str, Any]:
    """The dict `plan.catch` expects in its widget data."""
    target_label = evaluation.target_at.strftime("%H:%M")
    return {
        "plan": {
            "id": spec.id,
            "title": spec.title,
            "line": spec.line,
            "direction": spec.direction or "",
            "target": target_label,
            "go_minutes": evaluation.go_minutes,
            "scheduled": evaluation.scheduled,
            "lead_minutes": spec.lead_minutes,
            "origin": spec.stop_name,
            "dest": spec.dest_name,
            "leave_at": (evaluation.target_at
                         - timedelta(minutes=spec.lead_minutes)).strftime("%H:%M"),
            "ride_min": spec.ride_min,
            "walk_min": spec.walk_min,
        },
        "phase": evaluation.phase,
        "locale": locale,
    }


def best(rules: list[tuple[PlanSpec, Evaluation]]) -> tuple[PlanSpec, Evaluation] | None:
    """If two plans overlap, show the one that needs you first."""
    if not rules:
        return None
    return sorted(rules, key=lambda se: (PHASE_PRIORITY.get(se[1].phase, 9), se[1].target_at))[0]


def wake_seconds(evaluation: Evaluation | None, default: int = 60) -> int:
    """The board must wake often while you are on the clock, rarely otherwise."""
    if evaluation is None:
        return default
    if evaluation.phase in ("action", "now"):
        return 30
    if evaluation.phase == "approach":
        return 60
    return default


__all__ = [
    "ACTION_MIN",
    "GRACE_MIN",
    "MATCH_MIN",
    "MISSED_AFTER_MIN",
    "PHASE_PRIORITY",
    "Evaluation",
    "PlanSpec",
    "band_from",
    "best",
    "candidate_targets",
    "evaluate",
    "fold",
    "match_departure",
    "occurs_on",
    "wake_seconds",
]
