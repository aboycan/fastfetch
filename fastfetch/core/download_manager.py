"""DownloadManager: queue, lifecycle and persistence of all downloads.

Runs on one asyncio loop (see runtime.ManagerRuntime). Listeners are called
on that loop; the GUI bridge re-emits them as Qt signals.

While a download runs, the manager and the running task share one in-memory
DownloadRecord (`_live`), so a priority change or rename made mid-download is
not overwritten by the task's next checkpoint.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from fastfetch.config.settings import Settings
from fastfetch.core.bandwidth_manager import BandwidthManager
from fastfetch.core.categories import categorize, extension_of, VIDEO, AUDIO
from fastfetch.core.connection_pool import HostConnectionLimiter
from fastfetch.core.errors import (
    DuplicateDownloadError, ErrorCategory, FastFetchError, FileSystemError, categorize_exception, is_retryable)
from fastfetch.core.fastcore import FastCoreJob, JobOptions, ProbeResult, Progress, probe
from fastfetch.core.hypercache import HyperCache
from fastfetch.core.integrity_manager import normalize_checksum
from fastfetch.core.retry_manager import RetryPolicy
from fastfetch.core.scheduler import Scheduler, auto_retry_delay
from fastfetch.database.database import Database
from fastfetch.database.models import ACTIVE_STATUSES, DownloadRecord, DownloadStatus
from fastfetch.media.formatforge import SHARE, STATUS_MAX_SECONDS, target_label
from fastfetch.network.headers import split_sensitive
from fastfetch.network.http_client import HttpClient
from fastfetch.utils.credentials import CredentialStore
from fastfetch.utils.file_utils import disk_free, ensure_within, safe_unlink, sanitize_filename, unique_path
from fastfetch.utils.logger import get_logger
from fastfetch.utils.validators import normalize_url

log = get_logger("manager")
Listener = Callable[[str, int | None, Any], None]


@dataclass
class Analysis:
    url: str
    engine: str
    category: str
    filename: str | None = None
    size: int | None = None
    content_type: str | None = None
    accept_ranges: bool = False
    probe: ProbeResult | None = None
    media: Any = None  # media.metadata.MediaInfo
    warnings: list[str] = field(default_factory=list)


class DownloadManager:
    def __init__(self, settings: Settings, db: Database, client: HttpClient | None = None, media=None,
                 formatforge=None, credentials: CredentialStore | None = None):
        self.settings = settings
        self.db = db
        self.cache = HyperCache(db)
        self.client = client or HttpClient.from_settings(settings)
        self.media = media
        self.formatforge = formatforge
        self.credentials = credentials or CredentialStore()
        self.bandwidth = BandwidthManager(settings.global_speed_limit)
        self.host_limiter = HostConnectionLimiter(settings.max_connections_per_host)
        self.scheduler = Scheduler(self)
        self._tasks: dict[int, asyncio.Task] = {}
        self._jobs: dict[int, Any] = {}
        self._live: dict[int, DownloadRecord] = {}
        self._stop_reason: dict[int, str] = {}
        self._progress: dict[int, Progress] = {}
        self._listeners: list[Listener] = []
        self._scheduler_task: asyncio.Task | None = None
        self._started = False

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.cache.recover_interrupted(resume=self.settings.resume_on_startup)
        try:
            dirs = {Path(self.settings.download_dir)} | {Path(p) for p in self.settings.category_folders.values()}
            await asyncio.to_thread(self.cache.cleanup, self.settings.temp_cleanup_days, list(dirs))
        except Exception:
            log.exception("temporary file cleanup failed")
        self._scheduler_task = asyncio.create_task(self.scheduler.run())
        self.pump()

    async def shutdown(self) -> None:
        """Stop for application exit; active downloads resume on next start."""
        self._started = False  # before stopping tasks, or their cleanup would relaunch queued work
        if self._scheduler_task:
            self._scheduler_task.cancel()
            await asyncio.gather(self._scheduler_task, return_exceptions=True)
        reason = "shutdown" if self.settings.resume_on_startup else "pause"
        await asyncio.gather(*(self._stop(i, reason) for i in list(self._tasks)), return_exceptions=True)
        await self.client.aclose()

    def add_listener(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def notify(self, download_id: int | None, kind: str = "updated", payload: Any = None) -> None:
        for fn in list(self._listeners):
            try:
                fn(kind, download_id, payload)
            except Exception:
                log.exception("listener failed")

    def event(self, download_id: int, message: str, level: str = "info") -> None:
        try:
            self.db.add_event(download_id, message, level)
        except Exception:
            log.exception("could not store event")
        self.notify(download_id, "event", message)

    def apply_settings(self, settings: Settings) -> None:
        self.settings = settings
        self.bandwidth.set_global_rate(settings.global_speed_limit)
        self.host_limiter.max_per_host = settings.max_connections_per_host
        self.pump()

    # ------------------------------------------------------------------ queries

    def record(self, download_id: int) -> DownloadRecord:
        rec = self._live.get(download_id) or self.db.get(download_id)
        if rec is None:
            raise FastFetchError(f"Download #{download_id} does not exist.")
        return rec

    def list(self, **kw) -> list[DownloadRecord]:
        recs = self.db.list(**kw)
        return [self._live.get(r.id, r) for r in recs]

    def active_ids(self) -> list[int]:
        return list(self._tasks)

    def progress(self, download_id: int) -> Progress | None:
        return self._progress.get(download_id)

    def events(self, download_id: int) -> list[dict]:
        return self.db.events(download_id)

    def stats(self) -> dict:
        counts = self.db.counts()
        speed = sum(p.speed for i, p in self._progress.items() if i in self._tasks)
        try:
            free = disk_free(Path(self.settings.download_dir))
        except OSError:
            free = None
        return {"total": counts["total"], "active": len(self._tasks), "completed": counts["completed"],
                "failed": counts["failed"], "queued": counts["queued"] + counts["scheduled"],
                "bytes": counts["bytes"], "speed": speed, "disk_free": free}

    # ------------------------------------------------------------------ analysis

    async def analyze(self, url: str, headers: dict[str, str] | None = None) -> Analysis:
        norm = normalize_url(url)
        if self.media is not None and self.media.should_handle(norm):
            info = await self.media.analyze(norm, cookies_browser=self._cookie_browser())
            cat = categorize(url=norm, engine="mediacore")
            return Analysis(norm, "mediacore", cat, filename=info.suggested_filename, size=info.best_size,
                            media=info, warnings=list(info.warnings))
        pr = await probe(self.client, norm, headers)
        from fastfetch.core.fastcore import choose_filename
        name = choose_filename(None, pr.filename, pr.content_type)
        warnings = []
        if pr.content_type == "text/html" and self.media is not None and self.media.extractor_available:
            warnings.append("This link is a web page, not a file. No supported media extractor matched it.")
        if not pr.accept_ranges:
            warnings.append("The server does not support resuming or multiple connections.")
        return Analysis(norm, "fastcore", categorize(name, pr.content_type, norm), name, pr.total_size,
                        pr.content_type, pr.accept_ranges, pr, warnings=warnings)

    def _cookie_browser(self) -> str | None:
        s = self.settings
        return s.cookies_browser if s.allow_browser_cookies and s.cookies_browser else None

    # ------------------------------------------------------------------ add

    async def add(self, url: str, *, dest_dir: str | Path | None = None, filename: str | None = None,
                  headers: dict[str, str] | None = None, connections: int | None = None, priority: int = 0,
                  category: str | None = None, expected_sha256: str | None = None, start: bool = True,
                  scheduled_start: float | None = None, scheduled_pause: float | None = None,
                  allow_duplicate: bool = False, engine: str | None = None, media_options: dict | None = None,
                  media_info: dict | None = None, speed_limit: int | None = None) -> DownloadRecord:
        norm = normalize_url(url)
        if not allow_duplicate:
            for existing in self.db.find_by_normalized_url(norm):
                if existing.status != DownloadStatus.CANCELLED:
                    raise DuplicateDownloadError(existing.id)
        if engine is None:
            engine = "mediacore" if self.media is not None and self.media.should_handle(norm) else "fastcore"
        audio_only = bool(media_options and media_options.get("audio_only"))
        category = category or categorize(filename, None, norm, engine, audio_only)
        dest = Path(dest_dir) if dest_dir else self.settings.folder_for_category(category)
        plain, secret = split_sensitive(headers)
        status = DownloadStatus.QUEUED if start else DownloadStatus.PAUSED
        if scheduled_start and scheduled_start > time.time():
            status = DownloadStatus.SCHEDULED
        rec = DownloadRecord(
            url=url.strip(), normalized_url=norm, dest_dir=str(dest), status=status, engine=engine,
            user_filename=sanitize_filename(filename) if filename else None, category=category,
            priority=priority, connections=connections or self.settings.connections_per_file,
            speed_limit=speed_limit if speed_limit is not None else self.settings.per_download_speed_limit,
            headers=plain or None, expected_sha256=normalize_checksum(expected_sha256),
            media_options=media_options, media_info=media_info, scheduled_start=scheduled_start,
            scheduled_pause=scheduled_pause)
        self.db.insert(rec)
        if secret:
            self.credentials.set(f"download:{rec.id}", secret)
        self.event(rec.id, f"Added ({engine}, category {category}).")
        self.notify(rec.id, "added")
        self.pump()
        return rec

    async def add_many(self, urls: list[str], **kw) -> tuple[list[DownloadRecord], list[tuple[str, str]]]:
        added, errors = [], []
        for u in urls:
            if not u.strip():
                continue
            try:
                added.append(await self.add(u, **kw))
            except FastFetchError as exc:
                errors.append((u, exc.user_message()))
        return added, errors

    # ------------------------------------------------------------------ controls

    async def pause(self, download_id: int) -> None:
        if download_id in self._tasks:
            await self._stop(download_id, "pause")
            return
        rec = self.record(download_id)
        if rec.status in (DownloadStatus.QUEUED, DownloadStatus.SCHEDULED):
            rec.status = DownloadStatus.PAUSED
            self.db.update(rec)
            self.notify(download_id)

    async def resume(self, download_id: int) -> None:
        rec = self.record(download_id)
        if rec.status in (DownloadStatus.PAUSED, DownloadStatus.FAILED, DownloadStatus.CANCELLED,
                          DownloadStatus.SCHEDULED):
            if rec.status == DownloadStatus.CANCELLED:
                self.cache.discard_partial(rec)
            rec.status = DownloadStatus.QUEUED
            rec.scheduled_start = None
            rec.last_error = None
            self.db.update(rec)
            self.notify(download_id)
            self.pump()

    start_download = resume

    async def retry(self, download_id: int) -> None:
        rec = self.record(download_id)
        if rec.status in ACTIVE_STATUSES:
            return
        if rec.error_category == ErrorCategory.INTEGRITY.value or rec.status == DownloadStatus.COMPLETED:
            self.cache.discard_partial(rec)
        rec.auto_retries = 0
        rec.error_category = None
        rec.status = DownloadStatus.PAUSED
        self.db.update(rec)
        await self.resume(download_id)

    async def cancel(self, download_id: int) -> None:
        if download_id in self._tasks:
            await self._stop(download_id, "cancel")
            return
        rec = self.record(download_id)
        if rec.status != DownloadStatus.COMPLETED:
            self.cache.discard_partial(rec)
            rec.status = DownloadStatus.CANCELLED
            self.db.update(rec)
            self.notify(download_id)

    async def delete(self, download_id: int, delete_files: bool = False) -> None:
        if download_id in self._tasks:
            await self._stop(download_id, "cancel")
        rec = self.record(download_id)
        self.cache.discard_partial(rec)
        if delete_files and rec.final_path:
            safe_unlink(Path(rec.final_path))
            converted = (rec.media_info or {}).get("converted_path")
            if converted:
                safe_unlink(Path(converted))
        self.credentials.delete(f"download:{download_id}")
        self.db.delete(download_id)
        self._progress.pop(download_id, None)
        self.notify(download_id, "deleted")

    async def pause_all(self) -> None:
        await asyncio.gather(*(self._stop(i, "pause") for i in list(self._tasks)), return_exceptions=True)
        for rec in self.db.list(status=DownloadStatus.QUEUED):
            rec.status = DownloadStatus.PAUSED
            self.db.update(rec)
            self.notify(rec.id)

    async def resume_all(self) -> None:
        for rec in self.db.list(status=DownloadStatus.PAUSED):
            rec.status = DownloadStatus.QUEUED
            self.db.update(rec)
            self.notify(rec.id)
        self.pump()

    async def set_priority(self, download_id: int, priority: int) -> None:
        rec = self.record(download_id)
        rec.priority = int(priority)
        self.db.update(rec)
        self.notify(download_id)
        self.pump()

    async def move(self, download_id: int, delta: int) -> None:
        """Move within the queue order (negative = earlier)."""
        queue = [r for r in self.db.list() if r.status in (DownloadStatus.QUEUED, DownloadStatus.PAUSED,
                                                            DownloadStatus.SCHEDULED)]
        ids = [r.id for r in queue]
        if download_id not in ids:
            return
        i = ids.index(download_id)
        j = max(0, min(len(ids) - 1, i + delta))
        ids.insert(j, ids.pop(i))
        by_id = {r.id: r for r in queue}
        orders = sorted(r.queue_order for r in queue)
        for order, rid in zip(orders, ids):
            r = self._live.get(rid, by_id[rid])
            r.queue_order = order
            self.db.update(r)
        self.notify(None, "reordered")

    async def set_speed_limit(self, download_id: int, rate: int) -> None:
        rec = self.record(download_id)
        rec.speed_limit = max(0, int(rate))
        self.db.update(rec)
        job = self._jobs.get(download_id)
        if job is not None and hasattr(job, "set_speed_limit"):
            job.set_speed_limit(rec.speed_limit)
        self.notify(download_id)

    async def set_schedule(self, download_id: int, start_at: float | None, pause_at: float | None) -> None:
        rec = self.record(download_id)
        rec.scheduled_start, rec.scheduled_pause = start_at, pause_at
        if start_at and rec.status in (DownloadStatus.QUEUED, DownloadStatus.PAUSED):
            rec.status = DownloadStatus.SCHEDULED
        self.db.update(rec)
        self.notify(download_id)

    async def rename(self, download_id: int, new_name: str) -> DownloadRecord:
        rec = self.record(download_id)
        name = sanitize_filename(new_name)
        if rec.status == DownloadStatus.COMPLETED and rec.final_path:
            src = Path(rec.final_path)
            target = ensure_within(src.parent, src.parent / name)
            if target != src:
                if target.exists():
                    raise FileSystemError(f"A file named '{name}' already exists.")
                os.replace(src, target)
            rec.final_path = str(target)
            rec.filename = name
        else:
            job = self._jobs.get(download_id)
            if job is not None and getattr(job, "state", None) is not None:
                job.state.filename = name
        rec.user_filename = name
        self.db.update(rec)
        self.event(download_id, f"Renamed to {name}.")
        self.notify(download_id)
        return rec

    async def set_max_concurrent(self, n: int) -> None:
        self.settings.max_simultaneous_downloads = max(1, int(n))
        self.pump()

    def set_global_speed_limit(self, rate: int) -> None:
        self.settings.global_speed_limit = max(0, int(rate))
        self.bandwidth.set_global_rate(self.settings.global_speed_limit)

    async def convert(self, download_id: int, target_format: str) -> Path:
        rec = self.record(download_id)
        if rec.status != DownloadStatus.COMPLETED or not rec.final_path:
            raise FastFetchError("Only completed downloads can be converted.")
        if self.formatforge is None:
            raise FastFetchError("Media conversion is not available.")
        return await self._convert(rec, target_format)

    # ------------------------------------------------------------------ queue

    def pump(self) -> None:
        if not self._started:
            return
        free = self.settings.max_simultaneous_downloads - len(self._tasks)
        if free <= 0:
            return
        now = time.time()
        for rec in self.db.list(status=DownloadStatus.QUEUED):
            if free <= 0:
                break
            if rec.id in self._tasks or (rec.scheduled_start and rec.scheduled_start > now):
                continue
            self._launch(rec)
            free -= 1

    def _launch(self, rec: DownloadRecord) -> None:
        rec.status = DownloadStatus.DOWNLOADING
        rec.started_at = rec.started_at or time.time()
        rec.last_error = None
        self.db.update(rec)
        self._live[rec.id] = rec
        self._tasks[rec.id] = asyncio.create_task(self._run(rec), name=f"download-{rec.id}")
        self.notify(rec.id)

    async def _stop(self, download_id: int, reason: str) -> None:
        task = self._tasks.get(download_id)
        if task is None:
            return
        self._stop_reason[download_id] = reason
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _run(self, rec: DownloadRecord) -> None:
        rid = rec.id
        try:
            headers = dict(rec.headers or {})
            headers.update(self.credentials.get(f"download:{rid}"))
            job = self._make_job(rec, headers)
            self._jobs[rid] = job
            self.event(rid, "Download started.")
            result = await job.run()
            rec.final_path = str(result.path)
            rec.filename = result.path.name
            rec.final_url = result.final_url
            rec.total_size = result.size
            rec.downloaded = result.size
            rec.sha256 = result.sha256
            rec.transfer_state = None
            convert_to = (rec.media_options or {}).get("convert_to")
            if convert_to and self.formatforge is not None:
                rec.status = DownloadStatus.PROCESSING
                self.db.update(rec)
                self.notify(rid)
                try:
                    await self._convert(rec, convert_to)
                except FastFetchError as exc:
                    self.event(rid, f"Conversion failed; the original download was kept. {exc.user_message()}",
                               "error")
            rec.status = DownloadStatus.COMPLETED
            rec.completed_at = time.time()
            rec.last_error = rec.error_category = None
            self.db.update(rec)
            self.event(rid, f"Completed: {rec.final_path}" + (f" (SHA-256 {rec.sha256})" if rec.sha256 else ""))
        except asyncio.CancelledError:
            reason = self._stop_reason.pop(rid, "pause")
            job = self._jobs.get(rid)
            if reason == "cancel":
                self.cache.discard_partial(rec)
                rec.status = DownloadStatus.CANCELLED
                self.event(rid, "Cancelled; partial data removed.")
            elif reason == "shutdown":
                rec.status = DownloadStatus.QUEUED
                self.event(rid, "Stopped for application exit; will resume on next start.")
            else:
                rec.status = DownloadStatus.PAUSED
                self.event(rid, f"Paused at {rec.downloaded} bytes.")
            if job is not None:
                rec.retry_count += getattr(job, "retries", 0)
            self.db.update(rec)
        except Exception as exc:  # every failure must surface, never silently
            msg = exc.user_message() if isinstance(exc, FastFetchError) else f"Unexpected error: {exc}"
            if not isinstance(exc, FastFetchError):
                log.exception("download %s crashed", rid)
            rec.status = DownloadStatus.FAILED
            rec.last_error = msg
            rec.error_category = categorize_exception(exc).value
            job = self._jobs.get(rid)
            if job is not None:
                rec.retry_count += getattr(job, "retries", 0)
            if rec.error_category == ErrorCategory.INTEGRITY.value:
                self.cache.discard_partial(rec)
            if is_retryable(exc) and rec.auto_retries < self.settings.auto_retry_failed_downloads:
                rec.auto_retries += 1
                delay = auto_retry_delay(rec.auto_retries)
                rec.status = DownloadStatus.SCHEDULED
                rec.scheduled_start = time.time() + delay
                self.event(rid, f"Failed: {msg} Automatic retry {rec.auto_retries} in {delay:.0f}s.", "warning")
            else:
                self.event(rid, f"Failed: {msg}", "error")
            self.db.update(rec)
        finally:
            self._tasks.pop(rid, None)
            self._jobs.pop(rid, None)
            self._live.pop(rid, None)
            self.notify(rid)
            if self._started:
                self.pump()

    def _make_job(self, rec: DownloadRecord, headers: dict[str, str]):
        rid = rec.id
        s = self.settings

        def on_progress(p: Progress) -> None:
            self._progress[rid] = p
            rec.downloaded = p.downloaded
            if p.total:
                rec.total_size = p.total
            self.notify(rid, "progress", p)

        def on_event(msg: str) -> None:
            self.event(rid, msg)

        if rec.engine == "mediacore":
            if self.media is None:
                raise FastFetchError("Media downloads are unavailable: yt-dlp is not installed.")
            return self.media.create_job(rec, Path(rec.dest_dir), on_progress=on_progress, on_event=on_event,
                                         cookies_browser=self._cookie_browser(), headers=headers)

        def on_checkpoint(st) -> None:
            self.cache.checkpoint(rec, st)

        options = JobOptions(
            connections=max(1, min(s.max_connections_per_file, rec.connections or s.connections_per_file)),
            dynamic_segmentation=s.dynamic_segmentation, adaptive_connections=s.adaptive_connections,
            min_segment_size=s.min_segment_size, retry=RetryPolicy(max_attempts=s.retry_attempts),
            checkpoint_interval=s.checkpoint_interval, compute_sha256=s.compute_sha256,
            expected_sha256=rec.expected_sha256, speed_limit=rec.speed_limit, filename_conflict=s.filename_conflict)
        state = self.cache.load_state(rec) if s.resume_support else None
        if not s.resume_support:
            self.cache.discard_partial(rec)
        return FastCoreJob(self.client, rec.normalized_url, Path(rec.dest_dir), job_key=f"ff{rid}",
                           headers=headers, filename=rec.user_filename, state=state, options=options,
                           bandwidth=self.bandwidth, host_limiter=self.host_limiter, on_progress=on_progress,
                           on_checkpoint=on_checkpoint, on_event=on_event)

    async def _convert(self, rec: DownloadRecord, target_format: str) -> Path:
        src = Path(rec.final_path)
        self.event(rec.id, f"Converting to {target_label(target_format)}…")
        out = await self.formatforge.convert(src, target_format)
        info = dict(rec.media_info or {})
        info["converted_path"] = str(out)
        rec.media_info = info
        self.db.update(rec)
        self.event(rec.id, f"Converted copy saved as {out.name}; original kept.")
        if target_format == SHARE and (rec.media_info.get("duration") or 0) > STATUS_MAX_SECONDS:
            self.event(rec.id, f"It is longer than {STATUS_MAX_SECONDS} seconds: WhatsApp may shorten it as a Status. "
                               "It still fits in a chat.")
        return out


def guess_is_media_file(name: str) -> bool:
    return extension_of(name) in VIDEO | AUDIO
