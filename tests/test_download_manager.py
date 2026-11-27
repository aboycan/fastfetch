from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path

import pytest

from conftest import make_client
from fastfetch.config.settings import Settings
from fastfetch.core.categories import categorize, is_short_form
from fastfetch.core.download_manager import DownloadManager
from fastfetch.core.errors import DuplicateDownloadError
from fastfetch.core.runtime import ManagerRuntime
from fastfetch.database.database import Database
from fastfetch.database.models import DownloadStatus
from fastfetch.utils.credentials import CredentialStore

MB = 1024 * 1024


def make_manager(tmp_path, **settings_kw) -> DownloadManager:
    settings_kw.setdefault("download_dir", str(tmp_path / "dl"))
    settings_kw.setdefault("min_segment_size", 64 * 1024)
    settings_kw.setdefault("checkpoint_interval", 0.1)
    settings_kw.setdefault("temp_cleanup_days", 7)
    s = Settings(**settings_kw)
    return DownloadManager(s, Database(tmp_path / "ff.db"), client=make_client(),
                           credentials=CredentialStore(use_keyring=False))


async def wait_for(pred, timeout=20.0, interval=0.02):
    t0 = time.monotonic()
    while not pred():
        if time.monotonic() - t0 > timeout:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(interval)


def status(m, rid):
    return m.record(rid).status


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def mfiles(server):
    return {i: server.add_random_file(f"m{i}.bin", 3 * MB + i, seed=100 + i) for i in range(6)}


def test_add_download_complete_and_history_persists(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        await m.start()
        rec = await m.add(server.url("m0.bin"))
        assert rec.category == "Other Files"
        await wait_for(lambda: status(m, rec.id) == DownloadStatus.COMPLETED)
        r = m.record(rec.id)
        assert sha(r.final_path) == mfiles[0].sha256 == r.sha256
        assert Path(r.final_path).parent == tmp_path / "dl" / "Other Files"
        events = [e["message"] for e in m.events(rec.id)]
        assert any("Completed" in e for e in events)
        await m.shutdown()
        return rec.id
    rid = asyncio.run(go())
    db = Database(tmp_path / "ff.db")
    assert db.get(rid).status == DownloadStatus.COMPLETED


def test_max_simultaneous_downloads_and_priority(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path, max_simultaneous_downloads=2)
        await m.start()
        slow = [await m.add(server.url(f"m{i}.bin", rate=3_000_000), connections=1) for i in (1, 2)]
        low = await m.add(server.url("m3.bin"), priority=0)
        high = await m.add(server.url("m4.bin"), priority=10)
        await asyncio.sleep(0.2)
        assert len(m.active_ids()) == 2
        assert status(m, low.id) == status(m, high.id) == DownloadStatus.QUEUED
        await wait_for(lambda: status(m, high.id) in (DownloadStatus.DOWNLOADING, DownloadStatus.COMPLETED))
        assert status(m, low.id) == DownloadStatus.QUEUED or m.record(high.id).started_at <= m.record(low.id).started_at
        await wait_for(lambda: all(status(m, r.id) == DownloadStatus.COMPLETED for r in slow + [low, high]))
        await m.shutdown()
    asyncio.run(go())


def test_pause_resume_cancel_retry_delete(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        await m.start()
        rec = await m.add(server.url("m5.bin", rate=2_000_000), connections=2)
        await wait_for(lambda: m.record(rec.id).downloaded > 300_000)
        await m.pause(rec.id)
        r = m.record(rec.id)
        assert r.status == DownloadStatus.PAUSED and 0 < r.downloaded < r.total_size
        assert r.transfer_state and Path(r.transfer_state["temp_path"]).exists()
        await m.resume(rec.id)
        await wait_for(lambda: status(m, rec.id) == DownloadStatus.COMPLETED)
        assert sha(m.record(rec.id).final_path) == mfiles[5].sha256

        rec2 = await m.add(server.url("m5.bin", rate=1_000_000), allow_duplicate=True, connections=1)
        await wait_for(lambda: m.record(rec2.id).downloaded > 100_000 and m.record(rec2.id).transfer_state)
        temp = Path(m.record(rec2.id).transfer_state["temp_path"])
        await m.cancel(rec2.id)
        assert status(m, rec2.id) == DownloadStatus.CANCELLED and not temp.exists()
        await m.retry(rec2.id)
        await wait_for(lambda: status(m, rec2.id) == DownloadStatus.COMPLETED)
        final2 = Path(m.record(rec2.id).final_path)
        assert final2.name == "m5 (1).bin"
        await m.delete(rec2.id, delete_files=True)
        assert not final2.exists()
        with pytest.raises(Exception):
            m.record(rec2.id)
        await m.shutdown()
    asyncio.run(go())


def test_duplicate_detection(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        rec = await m.add(server.url("m0.bin"), start=False)
        with pytest.raises(DuplicateDownloadError) as ei:
            await m.add(server.url("m0.bin"))
        assert ei.value.existing_id == rec.id
        dup = await m.add(server.url("m0.bin"), allow_duplicate=True, start=False)
        assert dup.id != rec.id
    asyncio.run(go())


def test_restart_recovery_resumes_queue(server, mfiles, tmp_path):
    async def first():
        m = make_manager(tmp_path)
        await m.start()
        rec = await m.add(server.url("m1.bin", rate=2_000_000), connections=2)
        queued = await m.add(server.url("m2.bin"), start=False)
        await wait_for(lambda: m.record(rec.id).downloaded > 300_000)
        await m.shutdown()
        return rec.id, queued.id

    rid, qid = asyncio.run(first())
    db = Database(tmp_path / "ff.db")
    assert db.get(rid).status == DownloadStatus.QUEUED and db.get(rid).downloaded > 0
    assert db.get(qid).status == DownloadStatus.PAUSED

    async def second():
        m = make_manager(tmp_path)
        await m.start()
        await wait_for(lambda: status(m, rid) == DownloadStatus.COMPLETED)
        assert sha(m.record(rid).final_path) == mfiles[1].sha256
        await m.shutdown()
    asyncio.run(second())


def test_failed_download_reports_error_and_auto_retries(server, tmp_path):
    server.add_random_file("flaky.bin", 200_000, seed=7)

    async def go():
        m = make_manager(tmp_path, retry_attempts=0, auto_retry_failed_downloads=1)
        await m.start()
        bad = await m.add(server.url("does-not-exist.bin"))
        await wait_for(lambda: status(m, bad.id) == DownloadStatus.FAILED)
        r = m.record(bad.id)
        assert "404" in r.last_error and r.error_category == "http"
        flaky = await m.add(server.url("flaky.bin", fail=1, status=503))
        await wait_for(lambda: status(m, flaky.id) == DownloadStatus.SCHEDULED)
        assert m.record(flaky.id).auto_retries == 1
        rr = m.record(flaky.id)
        rr.scheduled_start = time.time()  # skip the real back-off delay
        m.db.update(rr)
        await wait_for(lambda: status(m, flaky.id) == DownloadStatus.COMPLETED, timeout=10)
        await m.shutdown()
    asyncio.run(go())


def test_scheduled_start_and_pause(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        m.scheduler.interval = 0.05
        await m.start()
        rec = await m.add(server.url("m3.bin"), scheduled_start=time.time() + 0.6)
        assert rec.status == DownloadStatus.SCHEDULED
        await asyncio.sleep(0.3)
        assert status(m, rec.id) == DownloadStatus.SCHEDULED
        await wait_for(lambda: status(m, rec.id) == DownloadStatus.COMPLETED)
        slow = await m.add(server.url("m4.bin", rate=500_000), connections=1, allow_duplicate=True)
        await m.set_schedule(slow.id, None, time.time() + 0.3)
        await wait_for(lambda: status(m, slow.id) == DownloadStatus.PAUSED)
        await m.shutdown()
    asyncio.run(go())


def test_rename_before_and_after_completion(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        await m.start()
        rec = await m.add(server.url("m2.bin"), start=False, allow_duplicate=True)
        await m.rename(rec.id, "renamed:before?.bin")
        await m.resume(rec.id)
        await wait_for(lambda: status(m, rec.id) == DownloadStatus.COMPLETED)
        assert Path(m.record(rec.id).final_path).name == "renamed_before_.bin"
        await m.rename(rec.id, "after.bin")
        r = m.record(rec.id)
        assert Path(r.final_path).name == "after.bin" and Path(r.final_path).exists()
        await m.shutdown()
    asyncio.run(go())


def test_sensitive_headers_not_stored_in_database(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        rec = await m.add(server.url("m0.bin"), headers={"Authorization": "Bearer t0k", "Referer": "https://r"},
                          start=False, allow_duplicate=True)
        raw = (tmp_path / "ff.db").read_bytes()
        assert b"t0k" not in raw
        assert m.record(rec.id).headers == {"Referer": "https://r"}
        assert m.credentials.get(f"download:{rec.id}") == {"Authorization": "Bearer t0k"}
    asyncio.run(go())


def test_queue_reordering_and_pause_all(server, mfiles, tmp_path):
    async def go():
        m = make_manager(tmp_path)
        recs = [await m.add(server.url(f"m{i}.bin"), start=False, allow_duplicate=True) for i in range(3)]
        await m.move(recs[2].id, -2)
        assert [r.id for r in m.list()][:3] == [recs[2].id, recs[0].id, recs[1].id]
        await m.resume_all()
        assert all(status(m, r.id) == DownloadStatus.QUEUED for r in recs)
        await m.pause_all()
        assert all(status(m, r.id) == DownloadStatus.PAUSED for r in recs)
    asyncio.run(go())


def test_runtime_thread_bridge(server, mfiles, tmp_path):
    m = make_manager(tmp_path)
    events = []
    m.add_listener(lambda kind, rid, payload: events.append(kind))
    rt = ManagerRuntime(m).start()
    try:
        rec = rt.call_sync(m.add, server.url("m0.bin"), allow_duplicate=True)
        t0 = time.monotonic()
        while rt.call_sync(m.record, rec.id).status != DownloadStatus.COMPLETED:
            assert time.monotonic() - t0 < 20
            time.sleep(0.05)
        stats = rt.call_sync(m.stats)
        assert stats["completed"] >= 1 and stats["disk_free"] > 0
    finally:
        rt.stop()
    assert "added" in events and "updated" in events


@pytest.mark.parametrize("args,expected", [
    (("a.mp4", None, "https://e.com/a.mp4"), "Videos"),
    (("a.FLAC", None, None), "Audio"),
    (("r.docx", None, None), "Documents"),
    (("x.tar.gz", None, None), "Archives"),
    (("setup.msi", None, None), "Software"),
    (("p.webp", None, None), "Images"),
    ((None, "image/png", "https://e.com/img"), "Images"),
    (("blob", None, None), "Other Files"),
])
def test_categorize_files(args, expected):
    assert categorize(*args) == expected


def test_categorize_media():
    assert categorize(url="https://www.youtube.com/shorts/abc", engine="mediacore") == "Reels and Shorts"
    assert categorize(url="https://www.instagram.com/reel/xyz/", engine="mediacore") == "Reels and Shorts"
    assert categorize(url="https://www.facebook.com/watch?v=1", engine="mediacore") == "Social Media"
    assert categorize(url="https://vimeo.com/1", engine="mediacore") == "Videos"
    assert categorize(url="https://vimeo.com/1", engine="mediacore", audio_only=True) == "Audio"
    assert is_short_form("https://www.tiktok.com/@u/video/1")
