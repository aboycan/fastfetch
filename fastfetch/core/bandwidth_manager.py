"""Token-bucket rate limiting for global and per-download speed caps."""

from __future__ import annotations

import asyncio
import time


class TokenBucket:
    """rate=0 means unlimited. The rate can be changed while downloads run."""

    def __init__(self, rate: int = 0, burst_seconds: float = 0.25, clock=time.monotonic):
        self._clock = clock
        self._burst_seconds = burst_seconds
        self._lock = asyncio.Lock()
        self.set_rate(rate)

    def set_rate(self, rate: int) -> None:
        self.rate = max(0, int(rate or 0))
        self.capacity = max(64 * 1024, self.rate * self._burst_seconds) if self.rate else 0
        self._tokens = self.capacity
        self._last = self._clock()

    @property
    def unlimited(self) -> bool:
        return self.rate == 0

    async def consume(self, amount: int) -> None:
        if self.unlimited or amount <= 0:
            return
        async with self._lock:
            while True:
                if self.unlimited:
                    return
                now = self._clock()
                self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= amount or (self._tokens >= self.capacity and amount > self.capacity):
                    self._tokens -= amount  # may go negative for oversize chunks: debt is repaid by waiting
                    return
                need = min(amount, self.capacity) - self._tokens
                await asyncio.sleep(max(0.005, need / self.rate))


class BandwidthManager:
    def __init__(self, global_rate: int = 0):
        self.global_bucket = TokenBucket(global_rate)

    def set_global_rate(self, rate: int) -> None:
        self.global_bucket.set_rate(rate)

    def new_download_bucket(self, rate: int = 0) -> TokenBucket:
        return TokenBucket(rate)

    async def consume(self, amount: int, per_download: TokenBucket | None = None) -> None:
        if per_download is not None:
            await per_download.consume(amount)
        await self.global_bucket.consume(amount)
