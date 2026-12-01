"""How long the ride between two stops takes — an estimate, honestly labelled.

Perron has no journey planner: the Wiener Linien OGD feed answers "what leaves
this platform", not "how do I get from A to B", and the ÖBB gate's TripSearch is
still unsolved (docs/EXTENDING.md). So a route plan estimates the ride from the
straight-line distance between the two stops at a city average, plus a boarding
allowance, and the UI says so. The user can always type the minutes they know.

The leave time is what the board shows; the estimate only has to be close enough
to make you leave on time, and being a few minutes early is the safe direction.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from app.providers.geocode import distance_m

#: Door-to-door average for inner-city U-Bahn/tram, including the stop dwell.
AVG_KMH = 20.0
#: Waiting for the next service and walking inside the station.
BOARDING_MIN = 5
MIN_RIDE = 4
MAX_RIDE = 120


def ride_minutes(origin: dict[str, Any] | None, dest: dict[str, Any] | None) -> int | None:
    """Estimated minutes from `origin` to `dest`, or None without coordinates."""
    if not origin or not dest:
        return None
    try:
        lat1, lon1 = float(origin["lat"]), float(origin["lon"])
        lat2, lon2 = float(dest["lat"]), float(dest["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (lat1 and lon1 and lat2 and lon2):
        return None
    km = distance_m(lat1, lon1, lat2, lon2) / 1000.0
    minutes = round(km / AVG_KMH * 60 + BOARDING_MIN)
    return max(MIN_RIDE, min(MAX_RIDE, minutes))


def leave_time(arrive_by: time, walk_min: int, ride_min: int) -> time:
    """Wall-clock time to walk out: arrival minus the walk and the ride."""
    base = datetime.combine(datetime.now().date(), arrive_by)
    return (base - timedelta(minutes=max(0, walk_min) + max(0, ride_min))).time()


__all__ = ["AVG_KMH", "BOARDING_MIN", "leave_time", "ride_minutes"]