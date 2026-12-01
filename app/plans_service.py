"""DB + feed glue for the catch engine.

`app/catch.py` decides the phase from data; this module fetches that data and
writes the result where the renderer and the sweeper can see it.

    band_for_device(db, device, now) -> (band_dict | None, evaluation | None)

The band dict is exactly what `plan.catch` needs; `render_page(..., band=…)`
hands it to the widget without the renderer ever touching the database.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.catch import (
    Evaluation,
    PlanSpec,
    band_from,
    best,
    evaluate,
    wake_seconds,
)
from app.models import Plan, PlanEvent, utcnow
from app.runtime import runtime
from app.sources.base import StopRef

log = logging.getLogger(__name__)


def spec_from_plan(plan: Plan) -> PlanSpec:
    weekdays = tuple(int(d) for d in (plan.weekdays or [])) or None
    return PlanSpec(
        id=str(plan.id),
        title=plan.title,
        line=plan.line,
        direction=plan.direction or "",
        target_time=plan.target_time,
        target_date=plan.target_date,
        weekdays=weekdays,
        lead_minutes=plan.lead_minutes,
        warns_before_minutes=plan.warns_before_minutes,
        mode=plan.mode or "catch",
        stop_name=plan.stop_name or "",
        dest_name=plan.dest_name or "",
        ride_min=int(plan.ride_min or 0),
        walk_min=int(plan.walk_min or 0),
        completed=plan.completed_at is not None,
    )


def _departures_for(plan: Plan, now: datetime) -> list:
    """One adapter call per plan, served from the adapter's own cache."""
    if (plan.mode or "catch") == "leave_by":
        return []  # wall-clock mode never matches a departure
    adapter = runtime.adapters.get(plan.source_id or "wl")
    if adapter is None:
        return []
    ref = StopRef(
        source_id=plan.source_id or "wl",
        stop_id=plan.stop_id,
        name=plan.stop_name,
        lines=(plan.line,) if plan.line else (),
        station_group=plan.stop_id,
    )
    try:
        result = adapter.departures([ref], horizon_min=180, max_rows=30, now=now)
        return list(result.departures)
    except Exception as exc:
        log.warning("catch feed failed for plan %s: %s", plan.id, exc)
        return []


def active_plans(db: OrmSession, device_id) -> list[Plan]:
    return list(
        db.scalars(
            select(Plan)
            .where(Plan.device_id == device_id, Plan.is_active.is_(True))
            .order_by(Plan.target_time)
        )
    )


def band_for_device(
    db: OrmSession,
    device_id,
    *,
    now: datetime,
    locale: str = "de",
) -> tuple[dict[str, Any] | None, Evaluation | None, Plan | None]:
    """The single plan band this device should show right now, if any."""
    tz = now.tzinfo
    rules: list[tuple[PlanSpec, Evaluation]] = []
    plans: dict[str, Plan] = {}

    for plan in active_plans(db, device_id):
        if plan.completed_at is not None:
            continue
        spec = spec_from_plan(plan)
        evaluation = evaluate(spec, now, tz=tz, departures=_departures_for(plan, now))
        if evaluation is None:
            continue
        rules.append((spec, evaluation))
        plans[spec.id] = plan

    chosen = best(rules)
    if chosen is None:
        return None, None, None

    spec, evaluation = chosen
    return band_from(spec, evaluation, locale=locale), evaluation, plans[spec.id]


def next_wake_for_band(evaluation: Evaluation | None, default: int = 300) -> int:
    return wake_seconds(evaluation, default)


# --------------------------------------------------------------------- sweeper
PHASE_EVENT = {
    "approach": "approach",
    "action": "action",
    "now": "now",
    "missed": "missed",
}


def sweep(db: OrmSession, *, now: datetime | None = None) -> list[tuple[str, str, str]]:
    """Evaluate every active plan once; log phase changes and expire one-offs.

    Returns (plan_id, from, to) triples so tests and logs can assert on it.
    """
    # plans are wall-clock: always evaluate in the configured timezone
    now = now or runtime.now()
    changes: list[tuple[str, str, str]] = []

    plans = list(
        db.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.target_time))
    )
    for plan in plans:
        spec = spec_from_plan(plan)
        evaluation = evaluate(spec, now, tz=now.tzinfo, departures=_departures_for(plan, now))
        phase = evaluation.phase if evaluation else None
        previous = plan.last_phase

        if phase is not None and phase != previous:
            plan.last_phase = phase
            if phase in ("action", "now"):
                plan.last_fired_at = now
            db.add(
                PlanEvent(
                    plan_id=plan.id,
                    occurred_at=now,
                    kind=PHASE_EVENT.get(phase, phase),
                    meta={
                        "go_minutes": evaluation.go_minutes,
                        "target": evaluation.target_at.isoformat(),
                        "scheduled": evaluation.scheduled,
                    },
                )
            )
            changes.append((str(plan.id), previous or "-", phase))
        elif phase is None and previous is not None:
            plan.last_phase = None

        # a one-off that is long gone stops being evaluated at all
        if (
            phase is None
            and plan.target_date is not None
            and now.date() > plan.target_date + timedelta(days=1)
            and plan.last_phase is None
        ):
            plan.is_active = False

    db.commit()
    return changes


def complete_plan(db: OrmSession, plan: Plan, *, now: datetime | None = None) -> None:
    plan.completed_at = now or utcnow()
    plan.last_phase = "done"
    db.add(PlanEvent(plan_id=plan.id, occurred_at=plan.completed_at, kind="completed"))
    db.commit()


__all__ = [
    "active_plans",
    "band_for_device",
    "complete_plan",
    "next_wake_for_band",
    "spec_from_plan",
    "sweep",
    "timezone",
]
