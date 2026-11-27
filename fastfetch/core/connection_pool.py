"""Per-host connection limiting shared by every download.

Transports pool sockets; this module caps how many requests FastFetch has in
flight against one host across all downloads, so several 16-connection
downloads from the same server cannot gang up on it.
"""

from __future__ import annotations

import asyncio
import contextlib


class HostConnectionLimiter:
    def __init__(self, max_per_host: int = 16):
        self.max_per_host = max(1, max_per_host)
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._active: dict[str, int] = {}

    def _sem(self, host: str) -> asyncio.Semaphore:
        sem = self._sems.get(host)
        if sem is None:
            sem = self._sems[host] = asyncio.Semaphore(self.max_per_host)
        return sem

    @contextlib.asynccontextmanager
    async def slot(self, host: str):
        sem = self._sem(host)
        await sem.acquire()
        self._active[host] = self._active.get(host, 0) + 1
        try:
            yield
        finally:
            self._active[host] -= 1
            sem.release()

    def active(self, host: str) -> int:
        return self._active.get(host, 0)
