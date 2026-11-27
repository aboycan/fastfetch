"""SmartSplit: byte-range planning, worker assignment and dynamic splitting.

Invariant: the segments always partition [0, total) exactly - no gaps, no
overlap. Every mutation (`split_largest`) preserves it and `validate()`
checks it before a download may complete.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

PENDING, ACTIVE, DONE = "pending", "active", "done"


@dataclass
class Segment:
    index: int
    start: int
    end: int  # inclusive
    downloaded: int = 0
    state: str = PENDING
    retries: int = 0

    @property
    def position(self) -> int:
        return self.start + self.downloaded

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    @property
    def remaining(self) -> int:
        return max(0, self.end - self.position + 1)

    @property
    def complete(self) -> bool:
        return self.position > self.end


class SegmentPlan:
    def __init__(self, total: int, segments: list[Segment]):
        self.total = total
        self.segments = segments

    @classmethod
    def create(cls, total: int, connections: int, min_segment_size: int = 1024 * 1024) -> "SegmentPlan":
        if total <= 0:
            raise ValueError("total must be positive for a segmented download")
        count = max(1, min(connections, math.ceil(total / max(1, min_segment_size))))
        base, extra = divmod(total, count)
        segs, start = [], 0
        for i in range(count):
            size = base + (1 if i < extra else 0)
            segs.append(Segment(i, start, start + size - 1))
            start += size
        return cls(total, segs)

    @property
    def downloaded(self) -> int:
        return sum(min(s.downloaded, s.length) for s in self.segments)

    @property
    def complete(self) -> bool:
        return all(s.complete for s in self.segments)

    def claim_next(self) -> Segment | None:
        for s in self.segments:
            if s.state == PENDING and not s.complete:
                s.state = ACTIVE
                return s
            if s.state == PENDING and s.complete:
                s.state = DONE
        return None

    def release(self, seg: Segment) -> None:
        seg.state = DONE if seg.complete else PENDING

    def split_largest(self, min_split: int) -> Segment | None:
        """Halve the active segment with the most bytes left.

        The active worker keeps the lower half: it re-reads `end` on every
        chunk, so shrinking it takes effect immediately. Returns the new upper
        half, already claimed, or None when nothing is worth splitting.
        """
        candidates = [s for s in self.segments if s.state == ACTIVE and s.remaining >= 2 * min_split]
        if not candidates:
            return None
        victim = max(candidates, key=lambda s: s.remaining)
        mid = victim.position + victim.remaining // 2
        new = Segment(len(self.segments), mid, victim.end, state=ACTIVE)
        victim.end = mid - 1
        self.segments.append(new)
        return new

    def validate(self) -> None:
        ordered = sorted(self.segments, key=lambda s: s.start)
        expected = 0
        for s in ordered:
            if s.start != expected:
                raise ValueError(f"segment gap/overlap at byte {expected} (segment {s.index} starts at {s.start})")
            if s.end < s.start:
                raise ValueError(f"segment {s.index} is empty or inverted")
            if s.downloaded < 0 or s.downloaded > s.length:
                raise ValueError(f"segment {s.index} has impossible progress {s.downloaded}/{s.length}")
            expected = s.end + 1
        if expected != self.total:
            raise ValueError(f"segments cover {expected} bytes, file has {self.total}")

    def to_list(self) -> list[dict]:
        return [asdict(s) for s in self.segments]

    @classmethod
    def from_list(cls, total: int, data: list[dict]) -> "SegmentPlan":
        segs = [Segment(**{k: d[k] for k in ("index", "start", "end", "downloaded", "state", "retries") if k in d})
                for d in data]
        for s in segs:
            s.state = DONE if s.complete else PENDING
        plan = cls(total, segs)
        plan.validate()
        return plan
