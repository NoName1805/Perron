"""TTL cache with single-flight and stale-serving.

Why this exists (decision D10/D14): two devices must share one upstream call,
the Wiener Linien fair-use floor must never be violated by a retry storm, and a
dead upstream must produce a *stale* frame with an age marker instead of a 500.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass
class Cached(Generic[T]):
    value: T
    fetched_at: float      # time.monotonic()
    ok: bool = True
    error: str | None = None

    def age_s(self, now: float | None = None) -> float:
        return (now or time.monotonic()) - self.fetched_at


class TTLCache(Generic[T]):
    """Keyed cache: fresh → return, expired → refetch once, failure → serve stale.

    * `ttl_s`      how long a value counts as fresh
    * `min_interval_s` hard floor between two upstream calls for the same key
                   (Wiener Linien asks for >= 15 s; we also honour Retry-After)
    * `max_stale_s` how long a stale value may still be served on failure
    """

    def __init__(self, ttl_s: float, *, min_interval_s: float = 0.0,
                 max_stale_s: float = 3600.0) -> None:
        self.ttl_s = ttl_s
        self.min_interval_s = min_interval_s
        self.max_stale_s = max_stale_s
        self._data: dict[str, Cached[T]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ------------------------------------------------------------------ internals
    def _lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def peek(self, key: str) -> Cached[T] | None:
        return self._data.get(key)

    # ------------------------------------------------------------------ public
    def get_or_fetch(self, key: str, fetch: Callable[[], T]) -> Cached[T]:
        """Return a value for `key`, calling `fetch` at most once at a time."""
        entry = self._data.get(key)
        now = time.monotonic()

        if entry is not None and entry.age_s(now) < self.ttl_s:
            return entry

        # single-flight: only one thread performs the upstream call
        lock = self._lock_for(key)
        with lock:
            entry = self._data.get(key)
            now = time.monotonic()
            if entry is not None and entry.age_s(now) < self.ttl_s:
                return entry  # someone else refreshed while we waited
            if entry is not None and entry.age_s(now) < self.min_interval_s:
                return entry  # respect the upstream floor
            try:
                value = fetch()
            except Exception as exc:
                if entry is not None and entry.age_s(now) < self.max_stale_s:
                    entry.ok = False
                    entry.error = f"{type(exc).__name__}: {exc}"
                    return entry                          # stale-serving
                return Cached(value=None, fetched_at=now, ok=False,
                              error=f"{type(exc).__name__}: {exc}")  # type: ignore[arg-type]
            fresh: Cached[T] = Cached(value=value, fetched_at=time.monotonic())
            self._data[key] = fresh
            return fresh

    def invalidate(self, key: str | None = None) -> None:
        if key is None:
            self._data.clear()
        else:
            self._data.pop(key, None)

    def stats(self) -> dict[str, dict[str, float | bool | str | None]]:
        now = time.monotonic()
        return {
            k: {"age_s": round(v.age_s(now), 1), "ok": v.ok, "error": v.error}
            for k, v in self._data.items()
        }
