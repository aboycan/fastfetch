"""FastCore: the HTTP/HTTPS download engine.

One `FastCoreJob` downloads one URL. It probes the resource, then either runs
SmartSplit workers over byte ranges written in place into a preallocated
temporary file, or a single stream when ranges are not (reliably) supported.
State is checkpointed through `on_checkpoint` so HyperCache can resume after
a pause, a restart or a crash. Nothing reaches the final file name until all
bytes are present and verification has passed.
"""

from __future__ import annotations

import asyncio
import errno
import mimetypes
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from fastfetch.core.bandwidth_manager import BandwidthManager, TokenBucket
from fastfetch.core.connection_pool import HostConnectionLimiter
from fastfetch.core.errors import (
    DiskFullError, FastFetchError, FileSystemError, HTTPStatusError, IntegrityError, NetworkError,
    RangeNotSupportedError, RemoteChangedError, ShortReadError, is_retryable)
from fastfetch.core.integrity_manager import sha256_file_async, verify_sha256, verify_size
from fastfetch.core.resume_manager import check_identity, if_range_value
from fastfetch.core.retry_manager import RetryPolicy, is_throttling
from fastfetch.core.smartsplit import ACTIVE, SegmentPlan
from fastfetch.network.headers import filename_from_url, parse_content_disposition, parse_retry_after
from fastfetch.network.http_client import HttpClient, Response
from fastfetch.network.range_requests import parse_content_range, range_header, validate_partial_response
from fastfetch.utils.file_utils import (
    TEMP_SUFFIX, atomic_finalize, check_disk_space, ensure_within, safe_unlink, sanitize_filename, set_sparse,
    unique_path)
from fastfetch.utils.logger import get_logger
from fastfetch.utils.speed_calculator import SpeedCalculator, eta_seconds
from fastfetch.utils.validators import host_of

log = get_logger("fastcore")

_HTTP_HINTS = {
    401: "This file requires you to sign in.",
    403: "The server refused access. You may not be authorized to download this file.",
    404: "The file was not found on the server. Check the link.",
    410: "The file has been removed from the server.",
    429: "The server is rate-limiting requests. FastFetch will retry later.",
}
_RESPONSE_DETAIL_HEADERS = ("server", "content-type", "content-length", "accept-ranges", "etag",
                            "last-modified", "content-disposition", "content-range")


@dataclass
class ProbeResult:
    url: str
    final_url: str
    status: int
    total_size: int | None
    accept_ranges: bool
    etag: str | None
    last_modified: str | None
    content_type: str | None
    filename: str | None
    response_headers: dict[str, str] = field(default_factory=dict)


@dataclass
class TransferState:
    """Everything needed to resume. Serialised by HyperCache."""

    final_url: str | None = None
    filename: str | None = None
    temp_path: str | None = None
    total_size: int | None = None
    etag: str | None = None
    last_modified: str | None = None
    content_type: str | None = None
    accept_ranges: bool = False
    mode: str | None = None  # "segmented" | "single"
    segments: list[dict] | None = None
    downloaded: int = 0
    restarts: int = 0
    response_headers: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "TransferState":
        if not data:
            return cls()
        known = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class JobOptions:
    connections: int = 8
    dynamic_segmentation: bool = True
    adaptive_connections: bool = True
    min_segment_size: int = 1024 * 1024
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    checkpoint_interval: float = 1.0
    progress_interval: float = 0.25
    compute_sha256: bool = True
    expected_sha256: str | None = None
    speed_limit: int = 0
    filename_conflict: str = "rename"


@dataclass
class Progress:
    downloaded: int
    total: int | None
    speed: float
    peak_speed: float
    eta: float | None
    active_connections: int
    connection_limit: int
    worker_speeds: dict[int, float]
    segments: list[tuple[int, int, int, str]]
    retries: int
    phase: str
    mode: str | None


@dataclass
class DownloadResult:
    path: Path
    size: int
    sha256: str | None
    final_url: str
    http_requests: int = 0


async def probe(client: HttpClient, url: str, headers: dict[str, str] | None = None) -> ProbeResult:
    """Learn size, range support and validators with a 1-byte range GET.

    A ranged GET is used instead of HEAD because many servers answer HEAD
    differently from GET, and the 206 response proves range support directly.
    """
    hdrs = dict(headers or {})
    hdrs["Range"] = "bytes=0-0"
    resp = await client.get(url, hdrs)
    try:
        status = resp.status
        if status >= 400 and status != 416:
            raise _status_error(resp)
        h = resp.headers
        total, accept = None, False
        if status == 206:
            cr = parse_content_range(h.get("content-range"))
            if cr is not None and cr.start == 0:
                total, accept = cr.total, cr.total is not None
        elif status == 416:
            cr = parse_content_range(h.get("content-range"))
            total = cr.total if cr else None
        else:
            total = resp.content_length
        name = parse_content_disposition(h.get("content-disposition")) or filename_from_url(resp.url)
        details = {k: v for k in _RESPONSE_DETAIL_HEADERS if (v := h.get(k)) is not None}
        details["status"] = f"{status} {resp.reason}"
        ctype = (h.get("content-type") or "").split(";")[0].strip() or None
        return ProbeResult(url, resp.url, status, total, accept and bool(total), h.get("etag"),
                           h.get("last-modified"), ctype, name, details)
    finally:
        await resp.aclose()


def _status_error(resp: Response) -> HTTPStatusError:
    return HTTPStatusError(resp.status, f"Server responded with HTTP {resp.status} {resp.reason}.",
                           retry_after=parse_retry_after(resp.headers.get("retry-after")),
                           hint=_HTTP_HINTS.get(resp.status))


def choose_filename(user_name: str | None, probed: str | None, content_type: str | None) -> str:
    name = sanitize_filename(user_name or probed or "download")
    if "." not in name.strip(".") and content_type and content_type != "application/octet-stream":
        ext = mimetypes.guess_extension(content_type)
        if ext:
            name += ext
    return name


class FastCoreJob:
    def __init__(self, client: HttpClient, url: str, dest_dir: Path, *, job_key: str,
                 headers: dict[str, str] | None = None, filename: str | None = None,
                 state: TransferState | None = None, options: JobOptions | None = None,
                 bandwidth: BandwidthManager | None = None, host_limiter: HostConnectionLimiter | None = None,
                 on_progress: Callable[[Progress], None] | None = None,
                 on_checkpoint: Callable[[TransferState], None] | None = None,
                 on_event: Callable[[str], None] | None = None):
        self.client = client
        self.url = url
        self.dest_dir = Path(dest_dir)
        self.job_key = job_key
        self.headers = dict(headers or {})
        self.user_filename = filename
        self.state = state or TransferState()
        self.opt = options or JobOptions()
        self.bandwidth = bandwidth
        self.host_limiter = host_limiter or HostConnectionLimiter()
        self.on_progress = on_progress
        self.on_checkpoint = on_checkpoint
        self.on_event = on_event
        self.plan: SegmentPlan | None = None
        self.phase = "starting"
        self.retries = 0
        self._fh = None
        self._bucket: TokenBucket | None = None
        self._limit = max(1, self.opt.connections)
        self._running = 0
        self._last_throttle = 0.0
        self._speed = SpeedCalculator()
        self._worker_speed: dict[int, SpeedCalculator] = {}
        self._worker_bytes: dict[int, int] = {}
        self._requests_at_start = client.request_count

    # ------------------------------------------------------------------ public

    @property
    def downloaded(self) -> int:
        return self.plan.downloaded if self.plan is not None else self.state.downloaded

    def set_speed_limit(self, rate: int) -> None:
        self.opt.speed_limit = rate
        if self._bucket is not None:
            self._bucket.set_rate(rate)

    async def run(self) -> DownloadResult:
        self._bucket = TokenBucket(self.opt.speed_limit)
        monitor = asyncio.create_task(self._monitor())
        try:
            while True:
                try:
                    return await self._attempt()
                except RemoteChangedError as exc:
                    self.state.restarts += 1
                    if self.state.restarts > 2:
                        raise
                    self._event(f"Remote file changed ({exc.message}); restarting from the beginning.")
                    self._reset_transfer()
        finally:
            monitor.cancel()
            try:
                await monitor
            except (asyncio.CancelledError, Exception):
                pass
            self._checkpoint()
            self._close_file()

    # ------------------------------------------------------------------ flow

    async def _attempt(self) -> DownloadResult:
        self.phase = "connecting"
        pr = await self._with_retry(lambda: probe(self.client, self.url, self.headers), "probe")
        st = self.state
        if st.mode is not None:
            temp_ok = st.temp_path and Path(st.temp_path).exists()
            ident = check_identity(st.total_size, st.etag, st.last_modified,
                                   pr.total_size, pr.etag, pr.last_modified)
            if not temp_ok:
                self._event("Partial data is missing; starting over.")
                self._reset_transfer()
            elif not ident.same:
                self._event(f"Cannot resume: {ident.reason}. Starting over.")
                self._reset_transfer()
            else:
                self._event(f"Resuming from {self.downloaded} bytes (remote file unchanged).")
        if st.mode is None:
            st.filename = st.filename or choose_filename(self.user_filename, pr.filename, pr.content_type)
            st.total_size, st.etag, st.last_modified = pr.total_size, pr.etag, pr.last_modified
            st.content_type, st.accept_ranges = pr.content_type, pr.accept_ranges
        st.final_url = pr.final_url
        st.response_headers = pr.response_headers
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        if not st.temp_path:
            st.temp_path = str(ensure_within(self.dest_dir, self.dest_dir / f"{st.filename}.{self.job_key}{TEMP_SUFFIX}"))
        if st.total_size:
            check_disk_space(self.dest_dir, max(0, st.total_size - self.downloaded))

        if st.accept_ranges and st.total_size and st.mode != "single":
            try:
                await self._run_segmented()
            except RangeNotSupportedError as exc:
                self._event(f"Range requests unreliable ({exc.message}); falling back to a single connection.")
                self._reset_transfer(keep_identity=True)
                await self._run_single(range_ok=False)
        else:
            if not st.accept_ranges:
                self._event("Server does not support byte ranges; using a single connection.")
            await self._run_single(range_ok=st.accept_ranges)
        return await self._finalize()

    def _reset_transfer(self, keep_identity: bool = False) -> None:
        self._close_file()
        safe_unlink(Path(self.state.temp_path) if self.state.temp_path else None)
        st = self.state
        st.mode, st.segments, st.downloaded = None, None, 0
        if not keep_identity:
            st.total_size = st.etag = st.last_modified = None
            st.filename = None
            st.temp_path = None
        self.plan = None

    # ------------------------------------------------------------------ segmented

    async def _run_segmented(self) -> None:
        st = self.state
        plan = None
        if st.segments:
            try:
                plan = SegmentPlan.from_list(st.total_size, st.segments)
            except (ValueError, TypeError, KeyError):
                self._event("Saved segment map was invalid; starting over.")
                self._reset_transfer(keep_identity=True)
        if plan is None:
            plan = SegmentPlan.create(st.total_size, self.opt.connections, self.opt.min_segment_size)
        st.mode = "segmented"
        self.plan = plan
        self._open_temp(preallocate=st.total_size)
        remaining = st.total_size - plan.downloaded
        workers = max(1, min(self.opt.connections, -(-remaining // self.opt.min_segment_size)))
        self._limit = workers
        self.phase = "downloading"
        self._event(f"Segmented download with {workers} connection(s), {len(plan.segments)} segment(s).")
        tasks = [asyncio.create_task(self._worker(i)) for i in range(workers)]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for t in done:
                if t.exception() is not None:
                    raise t.exception()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if not plan.complete:
            # Every worker can exit after adaptive reduction while work remains.
            await self._drain_remaining()
        plan.validate()
        if plan.downloaded != st.total_size:
            raise IntegrityError(f"Downloaded {plan.downloaded} of {st.total_size} bytes.")

    async def _drain_remaining(self) -> None:
        self._limit = max(1, self._limit)
        await self._worker(0)
        if not self.plan.complete:
            missing = [s.index for s in self.plan.segments if not s.complete or s.state == ACTIVE]
            raise FastFetchError(f"Download stopped with segments {missing} still missing.")

    async def _worker(self, wid: int) -> None:
        self._running += 1
        self._worker_speed.setdefault(wid, SpeedCalculator())
        self._worker_bytes.setdefault(wid, 0)
        try:
            while True:
                if self._running > self._limit:
                    return
                seg = self.plan.claim_next()
                if seg is None and self.opt.dynamic_segmentation:
                    seg = self.plan.split_largest(self.opt.min_segment_size)
                    if seg is not None:
                        self._event(f"SmartSplit: worker {wid} took bytes {seg.start}-{seg.end} from a slower segment.")
                if seg is None:
                    return
                try:
                    finished = await self._fetch_segment(seg, wid)
                finally:
                    self.plan.release(seg)
                if not finished:
                    return
        finally:
            self._running -= 1
            self._worker_speed.pop(wid, None)

    async def _fetch_segment(self, seg, wid: int) -> bool:
        """Download a segment; returns False if the worker should stand down."""
        st = self.state
        attempt = 0
        host = host_of(st.final_url)
        while not seg.complete:
            start, end = seg.position, seg.end
            hdrs = dict(self.headers)
            hdrs["Range"] = range_header(start, end)
            validator = if_range_value(st.etag, st.last_modified)
            if validator:
                hdrs["If-Range"] = validator
            try:
                async with self.host_limiter.slot(host):
                    resp = await self.client.get(st.final_url, hdrs)
                    try:
                        if resp.status == 416:
                            raise RemoteChangedError("the server reports the requested range no longer exists")
                        if resp.status >= 400:
                            raise _status_error(resp)
                        cr = validate_partial_response(resp.status, resp.headers.get("content-range"),
                                                       resp.headers.get("content-length"), start, end, st.total_size)
                        async for chunk in resp.aiter_bytes():
                            await self._throttle(len(chunk))
                            # Clamp after every await: SmartSplit may have
                            # shrunk seg.end while this worker was suspended.
                            allowed = seg.end - seg.position + 1
                            if allowed <= 0:
                                break
                            if len(chunk) > allowed:
                                chunk = chunk[:allowed]
                            self._write_at(seg.position, chunk)
                            seg.downloaded += len(chunk)
                            self._worker_bytes[wid] += len(chunk)
                            attempt = 0
                            if seg.complete:
                                break
                    finally:
                        await resp.aclose()
                served_end = cr.end if cr.end is not None else end
                if not seg.complete and seg.position <= min(served_end, seg.end):
                    raise ShortReadError("The connection closed before the segment finished.")
            except (RangeNotSupportedError, RemoteChangedError, DiskFullError, FileSystemError):
                raise
            except (FastFetchError, OSError, TimeoutError) as exc:
                attempt += 1
                seg.retries += 1
                self.retries += 1
                if not is_retryable(exc) or attempt > self.opt.retry.max_attempts:
                    raise
                if is_throttling(exc) and self.opt.adaptive_connections:
                    self._adapt_down()
                    if self._running > self._limit:
                        self._event(f"Worker {wid} stood down after HTTP {exc.status}.")
                        return False
                delay = self.opt.retry.delay(attempt, exc)
                self._event(f"Segment {seg.index}: {exc} - retry {attempt}/{self.opt.retry.max_attempts} in {delay:.1f}s.")
                await asyncio.sleep(delay)
        return True

    def _adapt_down(self) -> None:
        now = time.monotonic()
        if now - self._last_throttle < 0.5 or self._limit <= 1:
            return
        self._last_throttle = now
        self._limit = max(1, min(self._limit, self._running) // 2)
        self._event(f"Server is throttling; reducing to {self._limit} connection(s).")

    # ------------------------------------------------------------------ single stream

    async def _run_single(self, range_ok: bool) -> None:
        st = self.state
        st.mode, st.segments = "single", None
        self.plan = None
        self._limit = 1
        self.phase = "downloading"
        self._worker_speed.setdefault(0, SpeedCalculator())
        self._worker_bytes[0] = st.downloaded
        attempt = 0
        while True:
            resume_from = st.downloaded if (range_ok and st.downloaded > 0 and st.temp_path
                                            and Path(st.temp_path).exists()) else 0
            self._open_temp(truncate_to=resume_from)
            st.downloaded = resume_from
            hdrs = dict(self.headers)
            if resume_from:
                hdrs["Range"] = range_header(resume_from)
                validator = if_range_value(st.etag, st.last_modified)
                if validator:
                    hdrs["If-Range"] = validator
            self._running = 1
            try:
                resp = await self.client.get(st.final_url or self.url, hdrs)
                try:
                    if resp.status >= 400:
                        raise _status_error(resp)
                    expected = resp.content_length
                    if resume_from and resp.status == 206:
                        cr = validate_partial_response(206, resp.headers.get("content-range"),
                                                       resp.headers.get("content-length"), resume_from, None,
                                                       st.total_size)
                        expected = cr.total
                    else:
                        if resume_from:
                            self._event("Server sent the whole file; restarting from byte 0.")
                            self._open_temp(truncate_to=0)
                            st.downloaded = 0
                        if st.total_size and expected is not None and expected != st.total_size:
                            self._event(f"Server now reports {expected} bytes (was {st.total_size}).")
                    async for chunk in resp.aiter_bytes():
                        await self._throttle(len(chunk))
                        self._write_at(st.downloaded, chunk)
                        st.downloaded += len(chunk)
                        self._worker_bytes[0] = st.downloaded
                        attempt = 0
                finally:
                    await resp.aclose()
                if expected is not None and st.downloaded < expected:
                    raise ShortReadError(f"Received {st.downloaded} of {expected} bytes.")
                if expected is not None and st.downloaded > expected:
                    raise IntegrityError(f"Server sent more data than announced ({st.downloaded} > {expected}).")
                st.total_size = expected if expected is not None else st.downloaded
                return
            except (DiskFullError, FileSystemError, IntegrityError, RemoteChangedError):
                raise
            except RangeNotSupportedError:
                range_ok = False
                attempt += 1
                if attempt > self.opt.retry.max_attempts:
                    raise
            except (FastFetchError, OSError, TimeoutError) as exc:
                attempt += 1
                self.retries += 1
                if not is_retryable(exc) or attempt > self.opt.retry.max_attempts:
                    raise
                delay = self.opt.retry.delay(attempt, exc)
                where = f"resuming at byte {st.downloaded}" if range_ok else "restarting from byte 0"
                self._event(f"{exc} - retry {attempt}/{self.opt.retry.max_attempts} in {delay:.1f}s ({where}).")
                await asyncio.sleep(delay)
            finally:
                self._running = 0

    # ------------------------------------------------------------------ finish

    async def _finalize(self) -> DownloadResult:
        st = self.state
        self._close_file()
        temp = Path(st.temp_path)
        self.phase = "verifying"
        size = verify_size(temp, st.total_size)
        digest = None
        if self.opt.compute_sha256 or self.opt.expected_sha256:
            digest = await sha256_file_async(temp)
            verify_sha256(digest, self.opt.expected_sha256)
        final = ensure_within(self.dest_dir, self.dest_dir / st.filename)
        if self.opt.filename_conflict != "overwrite":
            final = unique_path(final)
        atomic_finalize(temp, final)
        self.phase = "completed"
        self._event(f"Saved {size} bytes to {final}.")
        return DownloadResult(final, size, digest, st.final_url,
                              self.client.request_count - self._requests_at_start)

    # ------------------------------------------------------------------ io

    def _open_temp(self, preallocate: int | None = None, truncate_to: int | None = None) -> None:
        path = Path(self.state.temp_path)
        try:
            if self._fh is None:
                mode = "r+b" if path.exists() else "w+b"
                self._fh = open(path, mode)
                if mode == "w+b":
                    set_sparse(self._fh)
            if preallocate is not None:
                self._fh.seek(0, os.SEEK_END)
                if self._fh.tell() != preallocate:
                    self._fh.truncate(preallocate)
            if truncate_to is not None:
                self._fh.truncate(truncate_to)
        except OSError as exc:
            raise self._fs_error(exc) from exc

    def _write_at(self, offset: int, data: bytes) -> None:
        try:
            self._fh.seek(offset)
            self._fh.write(data)
        except OSError as exc:
            raise self._fs_error(exc) from exc

    @staticmethod
    def _fs_error(exc: OSError) -> FastFetchError:
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)) or getattr(exc, "winerror", None) in (39, 112):
            return DiskFullError("The disk is full.", hint="Free some space, then resume the download.")
        return FileSystemError(f"Could not write the file: {exc}")

    def _close_file(self) -> None:
        if self._fh is None:
            return
        try:
            self._fh.flush()
            os.fsync(self._fh.fileno())
        except OSError:
            pass
        finally:
            self._fh.close()
            self._fh = None

    async def _throttle(self, n: int) -> None:
        if self.bandwidth is not None:
            await self.bandwidth.consume(n, self._bucket)
        elif self._bucket is not None:
            await self._bucket.consume(n)

    # ------------------------------------------------------------------ monitoring

    async def _with_retry(self, fn, what: str):
        attempt = 0
        while True:
            try:
                return await fn()
            except (FastFetchError, OSError, TimeoutError) as exc:
                attempt += 1
                if not is_retryable(exc) or attempt > self.opt.retry.max_attempts:
                    raise
                self.retries += 1
                delay = self.opt.retry.delay(attempt, exc)
                self._event(f"{what}: {exc} - retry {attempt}/{self.opt.retry.max_attempts} in {delay:.1f}s.")
                await asyncio.sleep(delay)

    def _checkpoint(self) -> None:
        if self._fh is not None:
            try:
                self._fh.flush()
                os.fsync(self._fh.fileno())
            except OSError:
                pass
        if self.plan is not None:
            self.state.segments = self.plan.to_list()
            self.state.downloaded = self.plan.downloaded
        if self.on_checkpoint:
            try:
                self.on_checkpoint(self.state)
            except Exception:
                log.exception("checkpoint callback failed")

    def snapshot(self) -> Progress:
        now = time.monotonic()
        done = self.downloaded
        speed = self._speed.update(done, now)
        workers = {}
        for wid, calc in list(self._worker_speed.items()):
            workers[wid] = calc.update(self._worker_bytes.get(wid, 0), now)
        total = self.state.total_size
        segs = [(s.start, s.end, s.downloaded, s.state) for s in self.plan.segments] if self.plan else []
        return Progress(done, total, speed, self._speed.peak, eta_seconds(total - done if total else None, speed),
                        self._running, self._limit, workers, segs, self.retries, self.phase, self.state.mode)

    async def _monitor(self) -> None:
        last_cp = time.monotonic()
        while True:
            await asyncio.sleep(self.opt.progress_interval)
            snap = self.snapshot()
            if self.on_progress:
                try:
                    self.on_progress(snap)
                except Exception:
                    log.exception("progress callback failed")
            if time.monotonic() - last_cp >= self.opt.checkpoint_interval:
                last_cp = time.monotonic()
                self._checkpoint()

    def _event(self, msg: str) -> None:
        log.info("[%s] %s", self.job_key, msg)
        if self.on_event:
            try:
                self.on_event(msg)
            except Exception:
                pass
