"""Cache behaviour: freshness, single-flight, stale-serving, upstream floor."""

from __future__ import annotations

import threading
import time

from app.sources.cache import TTLCache


def test_fresh_value_does_not_refetch() -> None:
    cache: TTLCache[str] = TTLCache(ttl_s=60)
    calls = []

    def fetch() -> str:
        calls.append(1)
        return "value"

    assert cache.get_or_fetch("k", fetch).value == "value"
    assert cache.get_or_fetch("k", fetch).value == "value"
    assert len(calls) == 1


def test_expired_value_refetches() -> None:
    cache: TTLCache[str] = TTLCache(ttl_s=0.05)
    calls = []

    def fetch() -> str:
        calls.append(1)
        return f"v{len(calls)}"

    assert cache.get_or_fetch("k", fetch).value == "v1"
    time.sleep(0.08)
    assert cache.get_or_fetch("k", fetch).value == "v2"
    assert len(calls) == 2


def test_failure_serves_stale_with_flag() -> None:
    cache: TTLCache[str] = TTLCache(ttl_s=0.01, max_stale_s=60)
    cache.get_or_fetch("k", lambda: "old")
    time.sleep(0.02)

    def boom() -> str:
        raise RuntimeError("upstream down")

    entry = cache.get_or_fetch("k", boom)
    assert entry.value == "old"  # still rendered
    assert entry.ok is False  # but marked stale
    assert "upstream down" in (entry.error or "")


def test_failure_without_previous_value_is_empty() -> None:
    cache: TTLCache[str] = TTLCache(ttl_s=1)

    def boom() -> str:
        raise RuntimeError("nope")

    entry = cache.get_or_fetch("k", boom)
    assert entry.value is None
    assert entry.ok is False


def test_min_interval_floor_is_respected() -> None:
    """Wiener Linien fair use: never hit the same stop group twice in 15 s."""
    cache: TTLCache[str] = TTLCache(ttl_s=0.01, min_interval_s=0.2)
    calls = []

    def fetch() -> str:
        calls.append(1)
        return f"v{len(calls)}"

    cache.get_or_fetch("k", fetch)
    time.sleep(0.05)  # expired, but inside the floor
    cache.get_or_fetch("k", fetch)
    assert len(calls) == 1
    time.sleep(0.2)
    cache.get_or_fetch("k", fetch)
    assert len(calls) == 2


def test_single_flight_under_concurrency() -> None:
    cache: TTLCache[str] = TTLCache(ttl_s=60)
    calls = []
    started = threading.Barrier(8)

    def fetch() -> str:
        calls.append(1)
        time.sleep(0.05)
        return "value"

    results: list[str] = []

    def worker() -> None:
        started.wait()
        entry = cache.get_or_fetch("k", fetch)
        results.append(str(entry.value))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert len(calls) == 1, f"upstream called {len(calls)}x, expected 1"
    assert results == ["value"] * 8
