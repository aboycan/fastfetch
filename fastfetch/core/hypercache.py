"""HyperCache: persistence of transfer state, crash recovery and temp cleanup."""

from __future__ import annotations

import time
from pathlib import Path

from fastfetch.core.fastcore import TransferState
from fastfetch.database.database import Database
from fastfetch.database.models import ACTIVE_STATUSES, DownloadRecord, DownloadStatus
from fastfetch.utils.file_utils import TEMP_SUFFIX, safe_unlink
from fastfetch.utils.logger import get_logger

log = get_logger("hypercache")


class HyperCache:
    def __init__(self, db: Database):
        self.db = db

    def load_state(self, rec: DownloadRecord) -> TransferState | None:
        return TransferState.from_dict(rec.transfer_state) if rec.transfer_state else None

    def checkpoint(self, rec: DownloadRecord, state: TransferState) -> None:
        rec.transfer_state = state.to_dict()
        rec.final_url = state.final_url or rec.final_url
        rec.filename = state.filename or rec.filename
        rec.total_size = state.total_size
        rec.downloaded = state.downloaded
        self.db.update(rec)

    def discard_partial(self, rec: DownloadRecord) -> None:
        st = self.load_state(rec)
        if st and st.temp_path:
            safe_unlink(Path(st.temp_path))
        rec.transfer_state = None
        rec.downloaded = 0

    def recover_interrupted(self, resume: bool = True) -> list[int]:
        """Downloads left 'active' were cut off by a crash or forced exit."""
        recovered = []
        for rec in self.db.list():
            if rec.status in ACTIVE_STATUSES:
                rec.status = DownloadStatus.QUEUED if resume else DownloadStatus.PAUSED
                rec.last_error = "FastFetch closed unexpectedly; the download was recovered."
                self.db.update(rec)
                self.db.add_event(rec.id, "Recovered after an unexpected shutdown.", "warning")
                recovered.append(rec.id)
        if recovered:
            log.info("recovered %d interrupted download(s)", len(recovered))
        return recovered

    def cleanup(self, older_than_days: int, scan_dirs: list[Path] | None = None) -> int:
        """Remove partial data of long-dead downloads and orphaned temp files."""
        removed = 0
        cutoff = time.time() - older_than_days * 86400
        referenced: set[str] = set()
        for rec in self.db.list():
            st = self.load_state(rec)
            if not st or not st.temp_path:
                continue
            dead = rec.status in (DownloadStatus.CANCELLED, DownloadStatus.FAILED) and rec.updated_at < cutoff
            if dead and Path(st.temp_path).exists():
                safe_unlink(Path(st.temp_path))
                rec.transfer_state, rec.downloaded = None, 0
                self.db.update(rec)
                removed += 1
            else:
                referenced.add(str(Path(st.temp_path).resolve()))
        for d in scan_dirs or []:
            if not Path(d).is_dir():
                continue
            for p in Path(d).rglob(f"*{TEMP_SUFFIX}"):
                try:
                    if str(p.resolve()) not in referenced and p.stat().st_mtime < cutoff:
                        safe_unlink(p)
                        removed += 1
                except OSError:
                    continue
        return removed
