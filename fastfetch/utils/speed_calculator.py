"""Rolling-average speed, ETA and human-readable unit formatting."""

from __future__ import annotations

import time
from collections import deque
from typing import Callable

_UNITS = ("B", "KB", "MB", "GB", "TB")


class SpeedCalculator:
    """Speed over a sliding time window of cumulative byte counts.

    A window (default 5 s) smooths the bursty arrival of network chunks while
    still reacting to real changes, which an all-time average never does.
    """

    def __init__(self, window: float = 5.0, clock: Callable[[], float] = time.monotonic):
        self.window = window
        self._clock = clock
        self._samples: deque[tuple[float, int]] = deque()
        self.peak = 0.0

    def reset(self) -> None:
        self._samples.clear()

    def update(self, total_bytes: int, now: float | None = None) -> float:
        now = self._clock() if now is None else now
        self._samples.append((now, total_bytes))
        cutoff = now - self.window
        while len(self._samples) > 2 and self._samples[1][0] <= cutoff:
            self._samples.popleft()
        speed = self.speed()
        self.peak = max(self.peak, speed)
        return speed

    def speed(self) -> float:
        if len(self._samples) < 2:
            return 0.0
        (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
        dt = t1 - t0
        if dt <= 0:
            return 0.0
        return max(0.0, (b1 - b0) / dt)


def eta_seconds(remaining: int | None, speed: float) -> float | None:
    if remaining is None or speed <= 0:
        return None
    return remaining / speed


def format_size(n: float | None) -> str:
    if n is None:
        return "Unknown"
    value = float(n)
    for unit in _UNITS:
        if abs(value) < 1024 or unit == _UNITS[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TB"


def format_speed(bps: float) -> str:
    if bps <= 0:
        return "0 KB/s"
    value = bps / 1024
    for unit in ("KB/s", "MB/s", "GB/s"):
        if value < 1024 or unit == "GB/s":
            return f"{value:.1f} {unit}" if unit == "KB/s" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} GB/s"


def format_eta(seconds: float | None) -> str:
    if seconds is None:
        return "--"
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {minutes:02d}m"
    return f"{hours // 24}d {hours % 24}h"
