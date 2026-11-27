"""Time-based queue control: scheduled starts, scheduled pauses, retry timers."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from fastfetch.database.models import DownloadStatus
from fastfetch.utils.logger import get_logger

if TYPE_CHECKING:
    from fastfetch.core.download_manager import DownloadManager

log = get_logger("scheduler")


def auto_retry_delay(attempt: int, base: float = 15.0, cap: float = 600.0) -> float:
    return min(cap, base * (2 ** max(0, attempt - 1)))


class Scheduler:
    def __init__(self, manager: "DownloadManager", interval: float = 1.0, clock=time.time):
        self.manager = manager
        self.interval = interval
        self.clock = clock
        self.global_start_at: float | None = None
        self.global_pause_at: float | None = None

    def set_global_schedule(self, start_at: float | None, pause_at: float | None) -> None:
        self.global_start_at, self.global_pause_at = start_at, pause_at

    async def tick(self) -> None:
        now = self.clock()
        m = self.manager
        for rec in m.db.list(status=DownloadStatus.SCHEDULED):
            if rec.scheduled_start is None or rec.scheduled_start <= now:
                rec = m.record(rec.id)
                rec.status = DownloadStatus.QUEUED
                rec.scheduled_start = None
                m.db.update(rec)
                m.event(rec.id, "Scheduled start reached; queued.")
                m.notify(rec.id)
        for rid in list(m.active_ids()):
            rec = m.record(rid)
            if rec.scheduled_pause is not None and rec.scheduled_pause <= now:
                rec.scheduled_pause = None
                m.event(rid, "Scheduled pause reached.")
                await m.pause(rid)
        if self.global_pause_at is not None and self.global_pause_at <= now:
            self.global_pause_at = None
            log.info("global scheduled pause")
            await m.pause_all()
        if self.global_start_at is not None and self.global_start_at <= now:
            self.global_start_at = None
            log.info("global scheduled start")
            await m.resume_all()
        m.pump()

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(self.interval)
