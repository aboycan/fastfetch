from __future__ import annotations

import time

from fastfetch.core.fastcore import TransferState
from fastfetch.core.hypercache import HyperCache
from fastfetch.database.database import MAX_EVENTS_PER_DOWNLOAD, Database
from fastfetch.database.models import DownloadRecord, DownloadStatus


def rec(url="https://example.com/a.zip", **kw):
    return DownloadRecord(url=url, normalized_url=url, dest_dir="/tmp", **kw)


def test_migrations_are_idempotent(tmp_path):
    db = Database(tmp_path / "x.db")
    assert db.schema_version() == 1
    db.close()
    db2 = Database(tmp_path / "x.db")
    assert db2.migrate() == 1


def test_crud_and_json_roundtrip(tmp_path):
    db = Database(tmp_path / "x.db")
    r = rec(headers={"Referer": "x"}, media_info={"title": "t"}, category="Archives")
    db.insert(r)
    got = db.get(r.id)
    assert got.headers == {"Referer": "x"} and got.media_info == {"title": "t"}
    assert got.status is DownloadStatus.QUEUED
    got.status = DownloadStatus.COMPLETED
    got.downloaded = 42
    db.update(got)
    assert db.get(r.id).downloaded == 42
    db.delete(r.id)
    assert db.get(r.id) is None


def test_queue_order_priority_and_search(tmp_path):
    db = Database(tmp_path / "x.db")
    a = rec("https://e.com/alpha.zip", filename="alpha.zip")
    b = rec("https://e.com/beta_1%.pdf", filename="beta_1%.pdf", priority=5)
    c = rec("https://e.com/gamma.iso", filename="gamma.iso", category="Software")
    for r in (a, b, c):
        db.insert(r)
    assert [r.id for r in db.list()] == [b.id, a.id, c.id]
    assert [r.id for r in db.list(search="1%")] == [b.id]
    assert [r.id for r in db.list(search="_")] == [b.id]
    assert [r.id for r in db.list(category="Software")] == [c.id]
    assert len(db.find_by_normalized_url("https://e.com/alpha.zip")) == 1
    counts = db.counts()
    assert counts["queued"] == 3 and counts["total"] == 3


def test_events_are_capped(tmp_path):
    db = Database(tmp_path / "x.db")
    r = rec()
    db.insert(r)
    for i in range(MAX_EVENTS_PER_DOWNLOAD + 25):
        db.add_event(r.id, f"m{i}")
    ev = db.events(r.id, limit=10_000)
    assert len(ev) == MAX_EVENTS_PER_DOWNLOAD and ev[-1]["message"] == f"m{MAX_EVENTS_PER_DOWNLOAD + 24}"


def test_hypercache_checkpoint_and_cleanup(tmp_path):
    db = Database(tmp_path / "x.db")
    cache = HyperCache(db)
    r = rec(status=DownloadStatus.FAILED)
    db.insert(r)
    temp = tmp_path / "a.zip.k.ffpart"
    temp.write_bytes(b"partial")
    cache.checkpoint(r, TransferState(temp_path=str(temp), total_size=100, downloaded=7, filename="a.zip"))
    loaded = cache.load_state(db.get(r.id))
    assert loaded.downloaded == 7 and loaded.temp_path == str(temp)
    orphan = tmp_path / "orphan.ffpart"
    orphan.write_bytes(b"x")
    assert cache.cleanup(older_than_days=7, scan_dirs=[tmp_path]) == 0
    r = db.get(r.id)
    r.updated_at = time.time() - 30 * 86400
    db._conn.execute("UPDATE downloads SET updated_at = ? WHERE id = ?", (r.updated_at, r.id))
    import os
    os.utime(orphan, (time.time() - 30 * 86400,) * 2)
    assert cache.cleanup(older_than_days=7, scan_dirs=[tmp_path]) == 2
    assert not temp.exists() and not orphan.exists()
