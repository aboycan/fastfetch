from __future__ import annotations

import asyncio
import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import fast_options, make_client, run
from fastfetch.core.fastcore import FastCoreJob, TransferState
from fastfetch.core.hypercache import HyperCache
from fastfetch.core.resume_manager import check_identity, if_range_value
from fastfetch.database.database import Database
from fastfetch.database.models import DownloadRecord, DownloadStatus

MB = 1024 * 1024


async def run_until(job: FastCoreJob, min_bytes: int, timeout: float = 20.0):
    task = asyncio.create_task(job.run())
    t0 = time.monotonic()
    while job.downloaded < min_bytes:
        if task.done():
            raise AssertionError(f"finished before pause point: {task.result()}")
        if time.monotonic() - t0 > timeout:
            raise AssertionError("never reached pause point")
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def make_job(url, dest, state=None, saved=None, **kw):
    client = make_client()
    saved = saved if saved is not None else []
    job = FastCoreJob(client, url, dest, job_key="p", state=state, options=fast_options(**kw),
                      on_checkpoint=lambda st: saved.append(TransferState.from_dict(st.to_dict())))
    return client, job


@pytest.mark.parametrize("norange", [False, True])
def test_pause_and_resume(server, tmp_path, norange):
    f = server.add_random_file(f"pause{int(norange)}.bin", 6 * MB, seed=11)
    url = server.url(f"pause{int(norange)}.bin", rate=12_000_000, norange=int(norange))

    async def go():
        saved = []
        c1, job1 = make_job(url, tmp_path, saved=saved, connections=4)
        await run_until(job1, 2 * MB)
        await c1.aclose()
        state = saved[-1]
        partial = state.downloaded
        assert 0 < partial < 6 * MB
        assert Path(state.temp_path).exists()
        before = server.stats.bytes_sent
        c2, job2 = make_job(url, tmp_path, state=state, connections=4)
        result = await job2.run()
        await c2.aclose()
        return result, partial, server.stats.bytes_sent - before
    result, partial, refetched = run(go())
    assert hashlib.sha256(result.path.read_bytes()).hexdigest() == f.sha256
    if norange:
        assert refetched >= 6 * MB  # no ranges: must start over
    else:
        assert refetched <= 6 * MB - partial + 2 * MB  # only the missing part (+ in-flight slack)


def test_remote_change_detected_before_resume(server, tmp_path):
    f = server.add_random_file("change.bin", 4 * MB, seed=12)
    url = server.url("change.bin", rate=8_000_000)
    events = []

    async def go():
        saved = []
        c1, job1 = make_job(url, tmp_path, saved=saved, connections=4)
        await run_until(job1, 1 * MB)
        await c1.aclose()
        new_data = os.urandom(4 * MB + 1000)
        server.change_file("change.bin", new_data)
        c2 = make_client()
        job2 = FastCoreJob(c2, url, tmp_path, job_key="p", state=saved[-1], options=fast_options(connections=4),
                           on_event=events.append)
        result = await job2.run()
        await c2.aclose()
        return result, new_data
    result, new_data = run(go())
    assert result.path.read_bytes() == new_data
    assert any("Cannot resume" in e and "size changed" in e for e in events)


def test_remote_change_same_size_detected_by_etag(server, tmp_path):
    server.add_random_file("etag.bin", 3 * MB, seed=13)
    url = server.url("etag.bin", rate=6_000_000)
    events = []

    async def go():
        saved = []
        c1, job1 = make_job(url, tmp_path, saved=saved, connections=2)
        await run_until(job1, 1 * MB)
        await c1.aclose()
        new_data = os.urandom(3 * MB)
        server.change_file("etag.bin", new_data)
        c2 = make_client()
        job2 = FastCoreJob(c2, url, tmp_path, job_key="p", state=saved[-1], options=fast_options(connections=2),
                           on_event=events.append)
        result = await job2.run()
        await c2.aclose()
        return result, new_data
    result, new_data = run(go())
    assert result.path.read_bytes() == new_data
    assert any("ETag changed" in e for e in events)


def test_missing_temp_file_restarts(server, tmp_path):
    f = server.add_random_file("gone.bin", 2 * MB, seed=14)
    url = server.url("gone.bin", rate=4_000_000)
    events = []

    async def go():
        saved = []
        c1, job1 = make_job(url, tmp_path, saved=saved)
        await run_until(job1, 512 * 1024)
        await c1.aclose()
        Path(saved[-1].temp_path).unlink()
        c2 = make_client()
        job2 = FastCoreJob(c2, url, tmp_path, job_key="p", state=saved[-1], options=fast_options(),
                           on_event=events.append)
        r = await job2.run()
        await c2.aclose()
        return r
    r = run(go())
    assert hashlib.sha256(r.path.read_bytes()).hexdigest() == f.sha256
    assert any("missing" in e for e in events)


def test_crash_recovery_after_sigkill(server, tmp_path):
    f = server.add_random_file("crash.bin", 8 * MB, seed=15)
    url = server.url("crash.bin", rate=6_000_000)
    db_path = tmp_path / "ff.db"
    db = Database(db_path)
    rec = DownloadRecord(url=url, normalized_url=url, dest_dir=str(tmp_path), status=DownloadStatus.DOWNLOADING)
    db.insert(rec)
    worker = Path(__file__).with_name("helpers") / "crash_worker.py"
    proc = subprocess.Popen([sys.executable, str(worker), str(db_path), str(rec.id), url, str(tmp_path)])
    try:
        t0 = time.monotonic()
        while True:
            r = db.get(rec.id)
            if r.downloaded >= 2 * MB:
                break
            assert proc.poll() is None, "worker exited early"
            assert time.monotonic() - t0 < 30
            time.sleep(0.05)
    finally:
        if sys.platform == "win32":
            proc.kill()
        else:
            os.kill(proc.pid, signal.SIGKILL)
        proc.wait()
    cache = HyperCache(db)
    assert cache.recover_interrupted() == [rec.id]
    rec = db.get(rec.id)
    assert rec.status == DownloadStatus.QUEUED
    state = cache.load_state(rec)
    assert 2 * MB <= state.downloaded < 8 * MB

    async def resume():
        c = make_client()
        job = FastCoreJob(c, url, tmp_path, job_key=f"r{rec.id}", state=state, options=fast_options(connections=4))
        res = await job.run()
        await c.aclose()
        return res
    result = run(resume())
    assert hashlib.sha256(result.path.read_bytes()).hexdigest() == f.sha256


@pytest.mark.parametrize("stored,remote,same", [
    ((10, '"a"', "Mon"), (10, '"a"', "Mon"), True),
    ((10, '"a"', "Mon"), (11, '"a"', "Mon"), False),
    ((10, '"a"', "Mon"), (10, '"b"', "Mon"), False),
    ((10, '"a"', None), (10, None, None), False),
    ((10, None, "Mon"), (10, None, "Tue"), False),
    ((10, 'W/"a"', None), (10, '"a"', None), True),
    ((10, None, None), (None, None, None), False),
    ((10, None, None), (10, None, None), True),
])
def test_check_identity(stored, remote, same):
    assert check_identity(*stored, *remote).same is same


def test_if_range_uses_only_strong_validators():
    assert if_range_value('"x"', "Mon") == '"x"'
    assert if_range_value('W/"x"', "Mon") == "Mon"
    assert if_range_value('W/"x"', None) is None
