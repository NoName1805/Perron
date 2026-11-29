"""Background plan sweeper.

Every `PERRON_SWEEP_INTERVAL_S` (default 20 s) it evaluates each active plan and
logs phase transitions into `plan_events`. It runs in a thread, because the
adapters are synchronous (httpx), and it never renders.

Why a sweeper at all when the device already renders the band on request?

* the phase history is what tells you "my board did warn me at 18:32";
* housekeeping (expiring one-off plans) has to happen without a device awake;
* the heartbeat can answer "you are in the action phase" without a frame fetch.

One process, one task: this is a two-board deployment (see PLAN.md §10).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from app.config import settings
from app.db import session_scope
from app.plans_service import sweep

log = logging.getLogger(__name__)


class PlanSweeper:
    def __init__(self, interval_s: int | None = None) -> None:
        self.interval_s = interval_s or settings().sweep_interval_s
        self._task: asyncio.Task | None = None

    # ---------------------------------------------------------------- internals
    def tick(self) -> list[tuple[str, str, str]]:
        with session_scope() as db:
            return sweep(db)

    async def _run(self) -> None:
        log.info("plan sweeper started (every %s s)", self.interval_s)
        while True:
            try:
                changes = await asyncio.to_thread(self.tick)
                for plan_id, previous, current in changes:
                    log.info("plan %s: %s -> %s", plan_id, previous, current)
            except asyncio.CancelledError:  # pragma: no cover - shutdown path
                raise
            except Exception:  # the sweeper must outlive its bugs
                log.exception("plan sweep failed")
            await asyncio.sleep(self.interval_s)

    # -------------------------------------------------------------------- api
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        log.info("plan sweeper stopped")


class RetentionJob:
    """Deletes rows that are pure history, on a slow timer.

    `audit_log` and `plan_events` grow one row per login, save and phase change —
    nothing reads them after the fact, and without a job they grow forever (an
    open item in docs/AUDIT.md). Also sweeps expired WebAuthn challenges, which
    are otherwise only cleaned when a new ceremony starts.
    """

    def __init__(self, days: int | None = None, interval_h: int | None = None) -> None:
        self.days = settings().retention_days if days is None else days
        base_h = settings().retention_interval_h
        self.interval_s = (base_h if interval_h is None else interval_h) * 3600
        self._task: asyncio.Task | None = None

    def tick(self) -> dict[str, int]:
        from datetime import timedelta

        from sqlalchemy import delete

        from app import passkeys
        from app.models import AuditLog, PlanEvent, utcnow

        if self.days <= 0:
            return {"disabled": 1}
        cutoff = utcnow() - timedelta(days=self.days)
        with session_scope() as db:
            audit = db.execute(delete(AuditLog).where(AuditLog.at < cutoff))
            events = db.execute(delete(PlanEvent).where(PlanEvent.occurred_at < cutoff))
            db.commit()
            challenges = passkeys.purge_expired(db)
        return {
            "audit_log": int(audit.rowcount or 0),
            "plan_events": int(events.rowcount or 0),
            "challenges": challenges,
        }

    async def _run(self) -> None:
        log.info("retention started (keep %s days, every %s s)", self.days, self.interval_s)
        while True:
            try:
                removed = await asyncio.to_thread(self.tick)
                if any(removed.values()):
                    log.info("retention removed %s", removed)
            except asyncio.CancelledError:  # pragma: no cover - shutdown path
                raise
            except Exception:
                log.exception("retention tick failed")
            await asyncio.sleep(self.interval_s)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


__all__ = ["PlanSweeper", "RetentionJob"]
