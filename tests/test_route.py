"""Route maths and stop lookup, without the network.

A route plan is only as good as the two lookups behind it: which stop the typed
name means, and how long the ride plausibly takes. Both are pure and pinned
here; the estimate is explicitly a distance heuristic, not a journey planner.
"""

from __future__ import annotations

from datetime import time

import pytest

from app import route
from app.providers import geocode

STOPS = (
    ("60200916", "Nestroyplatz", 48.2153, 16.3855),
    ("60200994", "Volkstheater", 48.2053, 16.3590),
    ("60201430", "Parlament", 48.2075, 16.3580),
    ("60201510", "Volksoper", 48.2220, 16.3500),
)


@pytest.fixture(autouse=True)
def stop_list(monkeypatch):
    monkeypatch.setattr(geocode, "_stops", lambda: STOPS)


def test_find_stop_prefers_an_exact_name():
    stop = geocode.find_stop("Volkstheater")
    assert stop is not None and stop["stop_id"] == "60200994"


def test_find_stop_accepts_a_single_partial_name():
    stop = geocode.find_stop("Nestroy")
    assert stop is not None and stop["name"] == "Nestroyplatz"


def test_find_stop_refuses_an_ambiguous_name():
    assert geocode.find_stop("Volks") is None  # Volkstheater or Volksoper
    names = [hit["name"] for hit in geocode.suggest_stops("Volks")]
    assert set(names) == {"Volkstheater", "Volksoper"}


def test_find_stop_is_none_for_nonsense():
    assert geocode.find_stop("Hintertupfing") is None
    assert geocode.find_stop("") is None


def test_stop_by_id_finds_the_platform():
    assert geocode.stop_by_id("60201430")["name"] == "Parlament"
    assert geocode.stop_by_id("999") is None


def test_the_ride_estimate_is_plausible():
    origin = geocode.find_stop("Nestroyplatz")
    dest = geocode.find_stop("Volkstheater")
    minutes = route.ride_minutes(origin, dest)
    assert minutes is not None
    assert 4 <= minutes <= 30


def test_the_ride_estimate_needs_coordinates():
    assert route.ride_minutes({"lat": None, "lon": None},
                              {"lat": 48.2, "lon": 16.3}) is None
    assert route.ride_minutes(None, {"lat": 48.2, "lon": 16.3}) is None


def test_leave_time_crosses_midnight():
    assert route.leave_time(time(0, 10), walk_min=5, ride_min=20) == time(23, 45)


def test_leave_time_never_goes_negative():
    assert route.leave_time(time(0, 5), walk_min=0, ride_min=0) == time(0, 5)
