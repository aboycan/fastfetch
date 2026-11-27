"""Retry policy: exponential backoff with jitter, honouring Retry-After."""

from __future__ import annotations

import random
from dataclasses import dataclass

from fastfetch.core.errors import HTTPStatusError, is_retryable


@dataclass
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 0.5
    max_delay: float = 30.0
    jitter: float = 0.25
    max_retry_after: float = 300.0

    def should_retry(self, exc: BaseException, attempt: int) -> bool:
        return attempt <= self.max_attempts and is_retryable(exc)

    def delay(self, attempt: int, exc: BaseException | None = None) -> float:
        raw = min(self.max_delay, self.base_delay * (2 ** max(0, attempt - 1)))
        spread = raw * self.jitter
        backoff = max(0.0, raw + random.uniform(-spread, spread))
        if isinstance(exc, HTTPStatusError) and exc.retry_after is not None:
            # Retry-After is a floor: "0" must not turn retries into a tight loop.
            return min(self.max_retry_after, max(exc.retry_after, backoff))
        return backoff


def is_throttling(exc: BaseException) -> bool:
    """429/503 mean the server wants fewer requests, not just a retry."""
    return isinstance(exc, HTTPStatusError) and exc.status in (429, 503)
