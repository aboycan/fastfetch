from __future__ import annotations

import hashlib

import pytest

from conftest import download, run
from fastfetch.core.errors import HTTPStatusError, NetworkError, URLValidationError
from fastfetch.core.retry_manager import RetryPolicy, is_throttling
from fastfetch.network.headers import parse_retry_after


def test_backoff_grows_and_is_capped():
    p = RetryPolicy(base_delay=1, max_delay=8, jitter=0)
    assert [p.delay(i) for i in range(1, 6)] == [1, 2, 4, 8, 8]


def test_retry_after_overrides_backoff():
    p = RetryPolicy(base_delay=1, jitter=0, max_retry_after=60)
    assert p.delay(1, HTTPStatusError(503, retry_after=7)) == 7
    assert p.delay(1, HTTPStatusError(429, retry_after=10_000)) == 60


def test_retryable_classification():
    p = RetryPolicy(max_attempts=3)
    assert p.should_retry(HTTPStatusError(503), 1)
    assert p.should_retry(HTTPStatusError(429), 3)
    assert not p.should_retry(HTTPStatusError(429), 4)
    assert not p.should_retry(HTTPStatusError(404), 1)
    assert p.should_retry(NetworkError("x"), 1)
    assert not p.should_retry(URLValidationError("x"), 1)
    assert is_throttling(HTTPStatusError(429)) and not is_throttling(HTTPStatusError(500))


def test_parse_retry_after():
    assert parse_retry_after("5") == 5.0
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert parse_retry_after("garbage") is None


@pytest.fixture(scope="module")
def rfile(server):
    return server.add_random_file("retry.bin", 1_500_000, seed=21)


@pytest.mark.parametrize("status", [503, 429, 500])
def test_temporary_errors_are_retried(server, rfile, tmp_path, status):
    url = server.url("retry.bin", fail=2, status=status, retry_after=0)
    result, job = run(download(url, tmp_path))
    assert hashlib.sha256(result.path.read_bytes()).hexdigest() == rfile.sha256
    assert job.retries >= 2


def test_retries_are_bounded(server, rfile, tmp_path):
    url = server.url("retry.bin", fail=100, status=503, retry_after=0)
    with pytest.raises(HTTPStatusError) as ei:
        run(download(url, tmp_path, retry=RetryPolicy(max_attempts=2, base_delay=0.01)))
    assert ei.value.status == 503


def test_throttling_reduces_connection_count(server, tmp_path):
    f = server.add_random_file("throttle.bin", 4 * 1024 * 1024, seed=22)
    events = []
    url = server.url("throttle.bin", maxconn=2, rate=8_000_000)
    result, job = run(download(url, tmp_path, connections=8, on_event=events.append,
                               retry=RetryPolicy(max_attempts=6, base_delay=0.2, max_delay=1.0)))
    assert hashlib.sha256(result.path.read_bytes()).hexdigest() == f.sha256
    assert job._limit < 8
    assert any("reducing" in e for e in events)
