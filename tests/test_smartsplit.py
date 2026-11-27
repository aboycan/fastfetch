from __future__ import annotations

import random

import pytest

from fastfetch.core.smartsplit import ACTIVE, DONE, PENDING, SegmentPlan


def covered(plan):
    plan.validate()
    return sorted((s.start, s.end) for s in plan.segments)


@pytest.mark.parametrize("total,conns,expected", [
    (100, 4, [(0, 24), (25, 49), (50, 74), (75, 99)]),
    (10, 3, [(0, 3), (4, 6), (7, 9)]),
    (1, 8, [(0, 0)]),
])
def test_create_partitions_exactly(total, conns, expected):
    assert covered(SegmentPlan.create(total, conns, min_segment_size=1)) == expected


def test_min_segment_size_limits_segment_count():
    plan = SegmentPlan.create(3 * 1024 * 1024, 16, min_segment_size=1024 * 1024)
    assert len(plan.segments) == 3


def test_create_rejects_empty():
    with pytest.raises(ValueError):
        SegmentPlan.create(0, 4)


def test_claim_and_release():
    plan = SegmentPlan.create(100, 2, 1)
    a, b = plan.claim_next(), plan.claim_next()
    assert (a.index, b.index) == (0, 1) and plan.claim_next() is None
    a.downloaded = a.length
    plan.release(a)
    plan.release(b)
    assert a.state == DONE and b.state == PENDING
    assert plan.claim_next() is b


def test_split_largest_halves_remaining_and_keeps_partition():
    plan = SegmentPlan.create(1000, 2, 1)
    a, b = plan.claim_next(), plan.claim_next()
    a.downloaded = 100  # a: 400 left, b: 500 left
    new = plan.split_largest(min_split=10)
    assert new is not None and new.state == ACTIVE
    assert b.end == new.start - 1 and new.end == 999
    assert new.start == 500 + 250
    covered(plan)


def test_split_refuses_small_remainders():
    plan = SegmentPlan.create(100, 1, 1)
    plan.claim_next()
    assert plan.split_largest(min_split=60) is None


def test_random_split_storm_never_breaks_partition():
    rng = random.Random(42)
    plan = SegmentPlan.create(10_000_000, 8, 1)
    for s in plan.segments:
        s.state = ACTIVE
    for _ in range(500):
        s = rng.choice(plan.segments)
        if s.state == ACTIVE and s.remaining:
            s.downloaded += rng.randint(0, s.remaining)
            if s.complete:
                plan.release(s)
        plan.split_largest(min_split=rng.randint(1, 50_000))
        covered(plan)
    assert plan.downloaded <= plan.total


def test_roundtrip_and_validation():
    plan = SegmentPlan.create(1000, 4, 1)
    plan.segments[0].downloaded = 250
    plan.segments[1].downloaded = 10
    restored = SegmentPlan.from_list(1000, plan.to_list())
    assert [s.state for s in restored.segments] == [DONE, PENDING, PENDING, PENDING]
    assert restored.downloaded == 260
    bad = plan.to_list()
    bad[1]["start"] += 1
    with pytest.raises(ValueError):
        SegmentPlan.from_list(1000, bad)
    overlong = plan.to_list()
    overlong[0]["downloaded"] = 9999
    with pytest.raises(ValueError):
        SegmentPlan.from_list(1000, overlong)
