"""The source contract: everything downstream sees only these types.

Adding a network = one adapter module implementing `SourceAdapter` and one
registry entry. See docs/DATA_SOURCES.md.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger(__name__)

# Canonical modes. The renderer picks the badge/icon from this, nothing else.
MODES = ("metro", "tram", "bus", "train", "other")


class SourceError(RuntimeError):
    """Raised by adapters when a source cannot answer (never leaks upstream)."""

    def __init__(self, source_id: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(f"{source_id}: {message}")
        self.source_id = source_id
        self.retryable = retryable


@dataclass(frozen=True)
class Source:
    """A configured network, e.g. {"id": "wl", "kind": "wienerlinien_ogd"}."""

    id: str
    kind: str
    label: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StopRef:
    """A stop as the device config refers to it. `stop_id` is adapter-local."""

    source_id: str
    stop_id: str
    name: str
    lines: tuple[str, ...] = ()
    station_group: str | None = None  # OGD: the DIVA number
    detail: str = ""                  # e.g. "RBL 5708 · platform 1"


@dataclass(frozen=True)
class Departure:
    source_id: str
    line: str
    mode: str                 # one of MODES
    towards: str
    planned: datetime
    real: datetime | None = None
    countdown_min: int | None = None
    platform: str | None = None
    cancelled: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def when(self) -> datetime:
        """Best known time: realtime if present, else the schedule."""
        return self.real or self.planned

    @property
    def is_realtime(self) -> bool:
        return self.real is not None and not self.cancelled

    def minutes_until(self, now: datetime) -> int:
        if self.countdown_min is not None:
            return self.countdown_min
        return max(0, round((self.when - now).total_seconds() / 60))


@dataclass(frozen=True)
class Result:
    """What every adapter call returns: data *and* how fresh/healthy it is."""

    departures: list[Departure]
    ok: bool = True
    age_s: float = 0.0
    error: str | None = None


@runtime_checkable
class SourceAdapter(Protocol):
    """Sync by design: the API layer runs these in a worker thread.

    Sync keeps the per-source locks, the HAFAS client and the httpx client
    simple, and there is exactly one caller (the scheduler / request handler).
    """

    source: Source
    ttl_s: int

    def departures(
        self,
        stops: list[StopRef],
        *,
        horizon_min: int = 60,
        max_rows: int = 20,
        now: datetime | None = None,
    ) -> Result:
        """Departures for the given stops, sorted by time. Must not raise."""

    def search_stops(self, query: str, limit: int = 12) -> list[StopRef]:
        """Station/stop search for the web UI."""

    def health(self) -> dict[str, Any]:
        """{"ok": bool, "last_ok_s_ago": float|None, "last_error": str|None}"""


class CircuitBreaker:
    """Tiny failure gate: after `threshold` failures stop trying for `cooldown_s`.

    Keeps one dead source from burning the frame budget and from hammering an
    endpoint that is already unhappy (matters for the unofficial HAFAS one).
    """

    def __init__(self, threshold: int = 3, cooldown_s: float = 120.0) -> None:
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if time.monotonic() - self._opened_at >= self.cooldown_s:
            self._failures = 0
            self._opened_at = None
            return False
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.threshold and self._opened_at is None:
            self._opened_at = time.monotonic()
            log.warning("circuit breaker opened after %d failures", self._failures)
