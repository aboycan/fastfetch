"""MediaCore: supported video/audio extraction via yt-dlp.

Media downloads use the extractor's own download mechanism (it understands
DASH/HLS fragments, signatures and site quirks). FastCore's byte-range
segmentation is deliberately not forced onto them.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from urllib.parse import urlsplit

from fastfetch.core.categories import ARCHIVES, AUDIO, DOCUMENTS, IMAGES, SOFTWARE, VIDEO, extension_of
from fastfetch.core.errors import ExtractorError, FastFetchError
from fastfetch.core.fastcore import DownloadResult, Progress
from fastfetch.core.integrity_manager import sha256_file
from fastfetch.media.compatibility_registry import CompatibilityRegistry
from fastfetch.media.extractor_manager import DownloadCancelled, ExtractorManager
from fastfetch.media.ffmpeg_manager import FFmpegManager
from fastfetch.media.formatforge import AUDIO_FORMATS
from fastfetch.media.metadata import MediaInfo, format_selector, media_info_from_extractor
from fastfetch.utils.file_utils import unique_path
from fastfetch.utils.logger import get_logger
from fastfetch.utils.speed_calculator import SpeedCalculator

log = get_logger("mediacore")
_DIRECT_FILE_EXT = VIDEO | AUDIO | DOCUMENTS | ARCHIVES | SOFTWARE | IMAGES


class MediaCore:
    def __init__(self, settings, ffm: FFmpegManager | None = None, extractor: ExtractorManager | None = None,
                 registry: CompatibilityRegistry | None = None):
        self.settings = settings
        self.ffm = ffm or FFmpegManager(settings.ffmpeg_path, settings.ffprobe_path)
        self.extractor = extractor or ExtractorManager()
        self.registry = registry or CompatibilityRegistry()

    @property
    def extractor_available(self) -> bool:
        return self.extractor.available

    @property
    def extractor_version(self) -> str | None:
        return self.extractor.version

    def should_handle(self, url: str) -> bool:
        """MediaCore for pages a dedicated extractor knows; FastCore for files."""
        if not self.extractor.available:
            return False
        if extension_of(urlsplit(url).path) in _DIRECT_FILE_EXT:
            return False
        return self.extractor.find_extractor(url) is not None

    def _ffmpeg_dir(self) -> str | None:
        p = self.ffm.ffmpeg
        return str(p.parent) if p else None

    async def analyze(self, url: str, cookies_browser: str | None = None,
                      headers: dict[str, str] | None = None) -> MediaInfo:
        info, warnings = await asyncio.to_thread(self.extractor.extract_info, url, cookies_browser=cookies_browser,
                                                 headers=headers, ffmpeg_dir=self._ffmpeg_dir())
        media = media_info_from_extractor(url, info, self.extractor.version)
        media.warnings = warnings + media.warnings
        note = self.registry.describe(url, self.extractor.version)
        if note:
            media.warnings.append(note)
        if not media.formats:
            raise ExtractorError("No downloadable formats were found for this media.")
        if any(f.has_video for f in media.formats) and self.ffm.ffmpeg is None:
            media.warnings.append("FFmpeg is not installed: high qualities that need separate audio and video "
                                  "streams merged may be unavailable.")
        return media

    def create_job(self, rec, dest_dir: Path, *, on_progress=None, on_event=None, cookies_browser=None,
                   headers=None) -> "MediaJob":
        return MediaJob(self, rec, Path(dest_dir), on_progress=on_progress, on_event=on_event,
                        cookies_browser=cookies_browser, headers=headers)

    def diagnostics(self) -> dict:
        return {"extractor": "yt-dlp", "extractor_available": self.extractor.available,
                "extractor_version": self.extractor.version, **self.ffm.diagnostics()}


class MediaJob:
    def __init__(self, core: MediaCore, rec, dest_dir: Path, *, on_progress=None, on_event=None,
                 cookies_browser=None, headers=None):
        self.core = core
        self.rec = rec
        self.dest_dir = dest_dir
        self.on_progress = on_progress
        self.on_event = on_event
        self.cookies_browser = cookies_browser
        self.headers = headers or {}
        self.retries = 0
        self.state = None
        self._cancel = threading.Event()
        self._speed = SpeedCalculator()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._fragments_done = 0

    def set_speed_limit(self, rate: int) -> None:
        log.info("speed limit changes apply to media downloads on next start")

    def build_options(self) -> dict:
        opts = dict(self.rec.media_options or {})
        audio_only = bool(opts.get("audio_only")) or opts.get("quality") == "audio"
        s = self.core.settings
        container = opts.get("container") or s.media_merge_format
        fmt, sort = format_selector(opts.get("quality", "best"), opts.get("format_id"), audio_only, container)
        name_tmpl = "%(title).150B [%(id)s].%(ext)s"
        if self.rec.user_filename:
            stem = Path(self.rec.user_filename).stem
            if not audio_only and s.filename_conflict != "overwrite":
                # yt-dlp would silently keep an existing file, e.g. the same video in another format.
                stem = unique_path(self.dest_dir / f"{stem}.{container}").stem
            stem = stem.replace("%", "%%")
            name_tmpl = stem + ".%(ext)s"
        extra = {
            "format": fmt,
            "outtmpl": {"default": str(self.dest_dir / name_tmpl)},
            "continuedl": True,
            "concurrent_fragment_downloads": max(1, min(8, s.connections_per_file)),
            "merge_output_format": container,
        }
        if sort:
            extra["format_sort"] = sort
        if s.filename_conflict == "overwrite":
            extra["overwrites"] = True
        if self.rec.speed_limit:
            extra["ratelimit"] = int(self.rec.speed_limit)
        if opts.get("subtitles"):
            extra.update({"writesubtitles": True, "subtitleslangs": list(opts["subtitles"])})
        if opts.get("thumbnail"):
            extra["writethumbnail"] = True
        audio_fmt = opts.get("audio_format")
        if audio_only:
            extra.pop("merge_output_format", None)
            if audio_fmt and audio_fmt in AUDIO_FORMATS:
                extra["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": audio_fmt,
                                            "preferredquality": "0"}]
        return extra

    def _hook(self, d: dict) -> None:
        status = d.get("status")
        if status == "downloading":
            done = int(d.get("downloaded_bytes") or 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            speed = self._speed.update(done + self._fragments_done)
            p = Progress(done + self._fragments_done, int(total) + self._fragments_done if total else None,
                         float(d.get("speed") or speed), self._speed.peak, d.get("eta"),
                         1, 1, {}, [], self.retries, "downloading", "media")
            self._emit(p)
        elif status == "finished":
            self._fragments_done += int(d.get("total_bytes") or d.get("downloaded_bytes") or 0)
            self._event(f"Stream finished: {Path(d.get('filename', '')).name}")

    def _emit(self, p: Progress) -> None:
        if self.on_progress and self._loop:
            self._loop.call_soon_threadsafe(self.on_progress, p)

    def _event(self, msg: str) -> None:
        if self.on_event and self._loop:
            self._loop.call_soon_threadsafe(self.on_event, msg)

    def _run_sync(self) -> Path:
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        info = self.core.extractor.download(
            self.rec.normalized_url, self.build_options(), self._cancel, self._hook, on_event=self._event,
            cookies_browser=self.cookies_browser, headers=self.headers, ffmpeg_dir=self.core._ffmpeg_dir())
        path = None
        for rd in info.get("requested_downloads") or []:
            if rd.get("filepath"):
                path = Path(rd["filepath"])
        path = path or (Path(info["filepath"]) if info.get("filepath") else None)
        if path is None or not path.exists():
            raise ExtractorError("The extractor finished but the output file was not found.")
        if path.stat().st_size == 0:
            raise ExtractorError("The extractor produced an empty file.")
        self.rec.extractor = info.get("extractor_key") or info.get("extractor")
        self.rec.extractor_version = self.core.extractor.version
        return path

    async def run(self) -> DownloadResult:
        self._loop = asyncio.get_running_loop()
        fut = self._loop.run_in_executor(None, self._run_sync)
        try:
            path = await asyncio.shield(fut)
        except asyncio.CancelledError:
            self._cancel.set()
            try:
                await asyncio.wait_for(asyncio.shield(fut), 20)
            except (DownloadCancelled, FastFetchError, asyncio.TimeoutError, Exception):
                pass
            raise
        except DownloadCancelled:
            raise asyncio.CancelledError() from None
        if self.core.ffm.ffprobe is not None:
            info = await self.core.ffm.probe(path)
            if "error" in info:
                raise ExtractorError(f"The downloaded media is not readable: {info['error']}")
            if not info.get("streams"):
                raise ExtractorError("The downloaded media contains no streams.")
            codec = next((x.get("codec_name") for x in info["streams"] if x.get("codec_type") == "video"), None)
            if path.suffix.lower() in (".mp4", ".m4v", ".mov") and codec in ("av1", "vp9", "vp8"):
                self._event(f"This video is {codec.upper()}, which QuickTime and some devices cannot play. Use VLC, "
                            "or right-click it and choose More > Convert a copy to > MP4.")
        digest = await asyncio.to_thread(sha256_file, path) if self.core.settings.compute_sha256 else None
        size = path.stat().st_size
        self._emit(Progress(size, size, 0.0, self._speed.peak, 0, 0, 1, {}, [], self.retries, "completed", "media"))
        await asyncio.sleep(0)
        return DownloadResult(path, size, digest, self.rec.normalized_url)
