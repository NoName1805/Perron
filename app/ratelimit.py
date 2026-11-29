"""In-process rate limiting for the device API (T-042).

Deliberately a sliding window in memory: one process, two boards, no Redis.
The deployment pins `uvicorn --workers 1` (see docs/DEPLOY.md); with more
workers each worker would keep its own counters, which is acceptable for
abuse protection but not for strict quotas.

Limits (PLAN.md §10):

* `/device/enroll*`     10 per minute per IP
* device endpoints     60 per minute per token (anonymous: 30 per IP)
"""

from __future__ import annotations

import time
from collections import defaultdict, deque


class SlidingWindow:
    def __init__(self, limit: int, window_s: int = 60) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> tuple[bool, int]:
        """(allowed, retry_after_seconds)."""
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            retry = max(1, int(self.window_s - (now - hits[0])) + 1)
            return False, retry
        hits.append(now)
        return True, 0

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._hits.clear()
        else:
            self._hits.pop(key, None)


enroll_limiter = SlidingWindow(limit=10, window_s=60)
device_limiter = SlidingWindow(limit=60, window_s=60)
anon_limiter = SlidingWindow(limit=30, window_s=60)


__all__ = ["SlidingWindow", "anon_limiter", "device_limiter", "enroll_limiter"]
