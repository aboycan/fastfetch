"""SQLite storage with ordered SQL migrations.

One connection guarded by a lock: the engine writes from the asyncio thread,
the GUI reads from the Qt thread. WAL keeps readers from blocking writers and
makes a crash mid-write leave the previous checkpoint intact.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path

from fastfetch.database.models import DownloadRecord, DownloadStatus

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
_MIGRATION_NAME = re.compile(r"^(\d+)_.*\.sql$")
MAX_EVENTS_PER_DOWNLOAD = 500


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        self.migrate()

    # ------------------------------------------------------------------ schema

    def schema_version(self) -> int:
        with self._lock:
            self._conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = self._conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
            return row["v"] or 0

    def migrate(self) -> int:
        current = self.schema_version()
        pending = []
        for p in MIGRATIONS_DIR.glob("*.sql"):
            m = _MIGRATION_NAME.match(p.name)
            if m and int(m.group(1)) > current:
                pending.append((int(m.group(1)), p))
        for version, path in sorted(pending):
            sql = path.read_text(encoding="utf-8")
            with self._lock:
                try:
                    self._conn.execute("BEGIN")
                    for stmt in _split_sql(sql):
                        self._conn.execute(stmt)
                    self._conn.execute("INSERT INTO schema_version(version) VALUES (?)", (version,))
                    self._conn.execute("COMMIT")
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise
            current = version
        return current

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ downloads

    def insert(self, rec: DownloadRecord) -> int:
        row = rec.to_row()
        row.pop("id")
        now = time.time()
        row["created_at"] = row["created_at"] or now
        row["updated_at"] = now
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self._lock:
            if not row.get("queue_order"):
                row["queue_order"] = (self._conn.execute(
                    "SELECT COALESCE(MAX(queue_order), 0) + 1 FROM downloads").fetchone()[0])
            cur = self._conn.execute(f"INSERT INTO downloads ({cols}) VALUES ({marks})", row)
            rec.id = cur.lastrowid
            rec.queue_order = row["queue_order"]
        return rec.id

    def update(self, rec: DownloadRecord) -> None:
        rec.updated_at = time.time()
        row = rec.to_row()
        sets = ", ".join(f"{k} = :{k}" for k in row if k != "id")
        with self._lock:
            self._conn.execute(f"UPDATE downloads SET {sets} WHERE id = :id", row)

    def get(self, download_id: int) -> DownloadRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM downloads WHERE id = ?", (download_id,)).fetchone()
        return DownloadRecord.from_row(row) if row else None

    def list(self, *, status: DownloadStatus | str | None = None, category: str | None = None,
             search: str | None = None, order: str = "queue") -> list[DownloadRecord]:
        sql, args = "SELECT * FROM downloads WHERE 1=1", []
        if status is not None:
            sql += " AND status = ?"
            args.append(status.value if isinstance(status, DownloadStatus) else status)
        if category:
            sql += " AND category = ?"
            args.append(category)
        if search:
            escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            sql += (" AND (filename LIKE ? ESCAPE '\\' OR user_filename LIKE ? ESCAPE '\\' "
                    "OR url LIKE ? ESCAPE '\\')")
            args += [like, like, like]
        sql += {"queue": " ORDER BY priority DESC, queue_order ASC",
                "newest": " ORDER BY created_at DESC, id DESC"}.get(order, " ORDER BY id")
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [DownloadRecord.from_row(r) for r in rows]

    def find_by_normalized_url(self, normalized_url: str) -> list[DownloadRecord]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM downloads WHERE normalized_url = ? ORDER BY id",
                                      (normalized_url,)).fetchall()
        return [DownloadRecord.from_row(r) for r in rows]

    def delete(self, download_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM downloads WHERE id = ?", (download_id,))

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute("SELECT status, COUNT(*) AS n FROM downloads GROUP BY status").fetchall()
            total_bytes = self._conn.execute(
                "SELECT COALESCE(SUM(downloaded), 0) FROM downloads").fetchone()[0]
        out = {s.value: 0 for s in DownloadStatus}
        for r in rows:
            out[r["status"]] = r["n"]
        out["total"] = sum(out[s.value] for s in DownloadStatus)
        out["bytes"] = total_bytes
        return out

    # ------------------------------------------------------------------ events

    def add_event(self, download_id: int, message: str, level: str = "info") -> None:
        with self._lock:
            self._conn.execute("INSERT INTO download_events(download_id, ts, level, message) VALUES (?,?,?,?)",
                               (download_id, time.time(), level, message))
            self._conn.execute(
                "DELETE FROM download_events WHERE download_id = ? AND id NOT IN "
                "(SELECT id FROM download_events WHERE download_id = ? ORDER BY id DESC LIMIT ?)",
                (download_id, download_id, MAX_EVENTS_PER_DOWNLOAD))

    def events(self, download_id: int, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, level, message FROM download_events WHERE download_id = ? ORDER BY id DESC LIMIT ?",
                (download_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]


def _split_sql(sql: str) -> list[str]:
    return [s.strip() for s in sql.split(";") if s.strip()]
