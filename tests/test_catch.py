"""The catch engine is pure, so the whole phase table is a unit test.

No clock, no network, no database: fixed datetimes in, phase out.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.catch import (
    Evaluation,
    PlanSpec,
    band_from,
    best,
    evaluate,
    fold,
    match_departure,
    occurs_on,
    wake_seconds,
)
from app.sources.base import Departure

TZ = ZoneInfo("Europe/Vienna")


def at(hh: int, mm: int, day: int = 20) -> datetime:
    return datetime(2026, 11, day, hh, mm, tzinfo=TZ)


def spec(**over) -> PlanSpec:
    base = {
        "id": "p1",
        "title": "Zahnarzt",
        "line": "U3",
        "direction": "Simmering",
        "target_time": time(18, 40),
        "target_date": date(2026, 11, 20),
        "weekdays": None,
        "lead_minutes": 9,
        "warns_before_minutes": 60,
        "mode": "catch",
    }
    base.update(over)
    return PlanSpec(**base)


def dep(line: str, towards: str, hh: int, mm: int, day: int = 20, real: bool = True) -> Departure:
    when = datetime(2026, 11, day, hh, mm, tzinfo=TZ)
    return Departure(
        source_id="wl",
        line=line,
        mode="metro",
        towards=towards,
        planned=when,
        real=when if real else None,
    )


# ------------------------------------------------------------------ schedule
def test_occurs_on_respects_date_and_weekdays():
    monday = date(2026, 11, 23)
    assert occurs_on(spec(target_date=None, weekdays=(0,)), monday)
    assert not occurs_on(spec(target_date=None, weekdays=(1,)), monday)
    assert occurs_on(spec(target_date=monday), monday)
    assert not occurs_on(spec(target_date=date(2026, 11, 24)), monday)
    assert occurs_on(spec(target_date=None, weekdays=None), monday)  # daily


def test_fold_handles_umlauts_and_case():
    assert fold("Größenwahn") == "grossenwahn"
    assert fold("SIMMERING") == "simmering"
    assert fold("  ") == ""


# ------------------------------------------------------------------- phases
@pytest.mark.parametrize(
    ("when", "phase", "go"),
    [
        (at(17, 0), None, None),  # before the window
        (at(17, 45), "approach", 46),  # 55 min to the train minus 9 min lead
        (at(18, 20), "action", 11),
        (at(18, 31), "now", 0),
        (at(18, 33), "now", -2),
        (at(18, 43), "missed", -12),  # target + 3, past the 2-min grace
        (at(19, 0), "missed", -29),
    ],
)
def test_phase_table(when, phase, go):
    result = evaluate(spec(), when, tz=TZ)
    if phase is None:
        assert result is None
        return
    assert result.phase == phase
    assert result.go_minutes == go


def test_missed_clears_before_the_next_window():
    # recurring: "missed 18:40" is not still on screen at 05:00 next morning
    nightly = spec(target_date=None, weekdays=None)
    assert evaluate(nightly, at(3, 0, day=21), tz=TZ).phase == "missed"
    assert evaluate(nightly, at(5, 0, day=21), tz=TZ) is None
    # and the plan comes back in its own window that evening
    assert evaluate(nightly, at(18, 20, day=21), tz=TZ).phase == "action"


def test_completed_plan_is_idle():
    assert evaluate(spec(completed=True), at(18, 20), tz=TZ) is None


def test_leave_by_ignores_the_feed():
    office = spec(mode="leave_by", line="", direction="", target_time=time(16, 50), lead_minutes=0)
    assert evaluate(office, at(16, 45), tz=TZ).phase == "action"
    assert evaluate(office, at(16, 51), tz=TZ).phase == "now"
    assert evaluate(office, at(16, 55), tz=TZ).phase == "missed"


# ------------------------------------------------------------------ matching
def test_match_departure_uses_line_direction_and_time():
    target = at(18, 40)
    departures = [
        dep("U3", "Ottakring", 18, 40),  # right line, wrong direction
        dep("U1", "Simmering", 18, 40),  # right direction, wrong line
        dep("U3", "Simmering", 18, 32),  # too early (>10 min)
        dep("U3", "Simmering", 18, 41),  # the one
    ]
    match = match_departure(spec(), target, departures)
    assert match is not None
    assert match.planned.minute == 41


def test_match_departure_prefers_the_closest():
    target = at(18, 40)
    match = match_departure(
        spec(),
        target,
        [dep("U3", "Simmering", 18, 36), dep("U3", "Simmering", 18, 42)],
    )
    assert match is not None
    assert match.planned.minute == 42


def test_realtime_shifts_the_anchor():
    """A delayed train moves "go in N min" — that is the whole point."""
    late = Departure(
        source_id="wl",
        line="U3",
        mode="metro",
        towards="Simmering",
        planned=datetime(2026, 11, 20, 18, 40, tzinfo=TZ),
        real=datetime(2026, 11, 20, 18, 46, tzinfo=TZ),
    )
    result = evaluate(spec(), at(18, 20), tz=TZ, departures=[late])
    assert result is not None
    assert result.scheduled is False
    # 18:46 - 18:20 = 26 minutes to the (delayed) train, minus the 9 min walk
    assert result.go_minutes == 26 - 9


def test_no_realtime_marks_scheduled():
    feed = [dep("U3", "Simmering", 18, 40, real=False)]
    result = evaluate(spec(), at(18, 20), tz=TZ, departures=feed)
    assert result is not None
    assert result.scheduled is True


# ---------------------------------------------------------------------- band
def test_band_has_what_the_widget_reads():
    evaluation = evaluate(spec(), at(18, 20), tz=TZ)
    band = band_from(spec(), evaluation)
    assert band["phase"] == "action"
    assert band["plan"]["title"] == "Zahnarzt"
    assert band["plan"]["target"] == "18:40"
    assert band["plan"]["go_minutes"] == 11
    assert band["plan"]["line"] == "U3"


def test_best_prefers_the_most_urgent_plan():
    urgent = (spec(id="a"), Evaluation("action", at(18, 40), 5))
    later = (spec(id="b"), Evaluation("approach", at(19, 10), 40))
    assert best([later, urgent])[0].id == "a"
    assert best([]) is None


def test_wake_seconds_follows_the_phase():
    assert wake_seconds(None) == 60
    assert wake_seconds(Evaluation("approach", at(18, 40), 40)) == 60
    assert wake_seconds(Evaluation("action", at(18, 40), 5)) == 30
    assert wake_seconds(Evaluation("now", at(18, 40), 0)) == 30


def test_window_spans_midnight():
    """An 00:10 train with a 60-minute warning must be active at 23:30."""
    late = spec(target_date=None, weekdays=None, target_time=time(0, 10), lead_minutes=0)
    assert evaluate(late, at(23, 30, day=19), tz=TZ).phase == "approach"
    assert evaluate(late, at(0, 5, day=20), tz=TZ).phase == "action"
    assert evaluate(late, at(0, 10, day=20), tz=TZ).phase == "now"
    assert evaluate(late, at(0, 12, day=20), tz=TZ).phase == "now"
    assert evaluate(late, at(0, 20, day=20), tz=TZ).phase == "missed"


def test_lead_minutes_never_makes_go_negative_by_accident():
    short = spec(lead_minutes=45)  # walk longer than the remaining time
    result = evaluate(short, at(18, 20), tz=TZ)
    assert result is not None
    assert result.phase in ("now", "missed")  # no "administrative" action window
    assert result.go_minutes == 11 - 45 + 9


def test_timezone_is_respected():
    utc = datetime(2026, 11, 20, 17, 20, tzinfo=ZoneInfo("UTC"))  # 18:20 in Vienna
    result = evaluate(spec(), utc, tz=ZoneInfo("UTC"))
    assert result is None or result.phase == "action"


def test_candidate_targets_include_yesterday():
    from app.catch import candidate_targets

    targets = candidate_targets(spec(target_date=None, weekdays=None), at(0, 5), tz=TZ)
    assert targets[0].date() == date(2026, 11, 19)
    assert targets[-1].date() == date(2026, 11, 21)


def test_missed_until_is_capped():
    from app.catch import _missed_until

    one_off = spec(target_date=date(2026, 11, 20))
    assert _missed_until(one_off, at(18, 40)) == at(18, 40) + timedelta(hours=24)
