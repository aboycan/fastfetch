"""Thin, testable wrapper around yt-dlp.

Everything yt-dlp-specific lives here: import, extractor matching, option
building and translation of its errors into FastFetch errors. The module can
be injected (tests use a fake) so MediaCore never imports yt-dlp directly.
"""

from __future__ import annotations

import importlib
import threading
from typing import Any, Callable

from fastfetch.core.errors import (
    AuthenticationError, DependencyMissingError, ExtractorError, FastFetchError, NetworkError, RestrictedContentError,
    UnsupportedURLError)
from fastfetch.utils.logger import get_logger, redact

log = get_logger("extractor")


class DownloadCancelled(Exception):
    pass


class _YdlLogger:
    """Routes yt-dlp messages to our log, redacted, and collects warnings."""

    def __init__(self, on_event: Callable[[str], None] | None = None):
        self.on_event = on_event
        self.warnings: list[str] = []

    def debug(self, msg: str) -> None:
        if msg.startswith("[debug]"):
            return
        log.debug(redact(msg))

    def info(self, msg: str) -> None:
        log.info(redact(msg))

    def warning(self, msg: str) -> None:
        msg = redact(msg)
        self.warnings.append(msg)
        log.warning(msg)
        if self.on_event:
            self.on_event(f"Extractor warning: {msg}")

    def error(self, msg: str) -> None:
        log.error(redact(msg))


_ERROR_RULES: tuple[tuple[tuple[str, ...], type[FastFetchError], str, str | None], ...] = (
    (("unsupported url",), UnsupportedURLError, "This website or link is not supported by the installed extractor.",
     "If it is a direct file link, FastFetch can still download it as a normal file."),
    (("drm",), RestrictedContentError, "This content is DRM-protected and cannot be downloaded.", None),
    (("private video", "private account", "this account is private", "is private"), RestrictedContentError,
     "This content is private.", "Only content you are authorized to access can be downloaded."),
    (("sign in", "log in", "login required", "logged-in", "--cookies", "authentication", "confirm your age",
      "age-restricted", "inappropriate for some users"), AuthenticationError,
     "This content requires you to sign in.",
     "If you are authorized, enable browser cookie access in Settings > Media and try again."),
    (("not available in your country", "geo restrict", "geo-restrict", "region"), RestrictedContentError,
     "This content is not available in your region.", None),
    (("members-only", "join this channel", "premium", "paywall", "subscription"), RestrictedContentError,
     "This content is restricted to paying members.", None),
    (("video unavailable", "has been removed", "no longer available", "does not exist", "404"), ExtractorError,
     "The media is unavailable or has been removed.", None),
    (("http error 429", "too many requests", "rate-limit", "rate limit"), NetworkError,
     "The website is rate-limiting requests.", "Wait a while, then retry."),
    (("timed out", "connection reset", "temporary failure", "unable to download webpage"), NetworkError,
     "Network error while contacting the website.", None),
)


def map_error(exc: BaseException) -> FastFetchError:
    if isinstance(exc, FastFetchError):
        return exc
    text = redact(str(exc))
    low = text.lower()
    for needles, cls, message, hint in _ERROR_RULES:
        if any(n in low for n in needles):
            err = cls(message, hint=hint)
            err.detail = text  # type: ignore[attr-defined]
            return err
    err = ExtractorError(f"Media extraction failed: {text.replace('ERROR: ', '')[:300]}",
                         hint="Updating the extractor (yt-dlp) may help.")
    return err


class ExtractorManager:
    def __init__(self, module: Any = None):
        self._mod = module
        self._tried = module is not None
        self._ie_classes = None
        self._lock = threading.Lock()

    @property
    def module(self):
        if not self._tried:
            self._tried = True
            try:
                self._mod = importlib.import_module("yt_dlp")
            except Exception as exc:
                log.warning("yt-dlp not available: %s", exc)
                self._mod = None
        return self._mod

    @property
    def available(self) -> bool:
        return self.module is not None

    @property
    def version(self) -> str | None:
        m = self.module
        if m is None:
            return None
        ver = getattr(m, "version", None)
        return getattr(ver, "__version__", None) or getattr(m, "__version__", None)

    def require(self):
        if self.module is None:
            raise DependencyMissingError("The media extractor (yt-dlp) is not installed.",
                                         hint="Run: pip install -U yt-dlp  (bundled in FastFetch.exe).")
        return self.module

    def find_extractor(self, url: str) -> str | None:
        """Key of the dedicated extractor for url, or None (generic only)."""
        m = self.module
        if m is None:
            return None
        with self._lock:
            if self._ie_classes is None:
                self._ie_classes = [ie for ie in m.extractor.gen_extractor_classes() if ie.ie_key() != "Generic"]
        for ie in self._ie_classes:
            try:
                if ie.suitable(url) and getattr(ie, "_WORKING", True) is not False:
                    return ie.ie_key()
            except Exception:
                continue
        return None

    def base_options(self, logger: _YdlLogger, *, cookies_browser: str | None = None,
                     headers: dict[str, str] | None = None, ffmpeg_dir: str | None = None) -> dict:
        opts: dict[str, Any] = {
            "quiet": True, "no_warnings": False, "noprogress": True, "logger": logger, "noplaylist": True,
            "windowsfilenames": True, "retries": 5, "fragment_retries": 5, "socket_timeout": 30,
            "allow_unplayable_formats": False,  # never touch DRM-protected formats
            "check_formats": False,
        }
        if headers:
            opts["http_headers"] = dict(headers)
        if cookies_browser:
            opts["cookiesfrombrowser"] = (cookies_browser,)
        if ffmpeg_dir:
            opts["ffmpeg_location"] = ffmpeg_dir
        return opts

    def extract_info(self, url: str, **kw) -> tuple[dict, list[str]]:
        m = self.require()
        logger = _YdlLogger()
        opts = self.base_options(logger, **kw)
        opts["skip_download"] = True
        try:
            with m.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                info = ydl.sanitize_info(info) if hasattr(ydl, "sanitize_info") else info
        except Exception as exc:
            raise map_error(exc) from exc
        if info is None:
            raise ExtractorError("The extractor returned no information for this link.")
        if info.get("_type") == "playlist":
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                raise UnsupportedURLError("This link is a playlist with no downloadable entries.")
            logger.warnings.append(f"This link is a playlist; only the first of {len(entries)} items is offered.")
            info = entries[0]
        return info, logger.warnings

    def download(self, url: str, opts_extra: dict, cancel: threading.Event,
                 progress: Callable[[dict], None], on_event: Callable[[str], None] | None = None,
                 **kw) -> dict:
        m = self.require()
        logger = _YdlLogger(on_event)
        opts = self.base_options(logger, **kw)

        def hook(d: dict) -> None:
            if cancel.is_set():
                raise DownloadCancelled()
            progress(d)

        def pp_hook(d: dict) -> None:
            if cancel.is_set():
                raise DownloadCancelled()
            if d.get("status") == "started" and on_event:
                on_event(f"Post-processing: {d.get('postprocessor')}")

        opts.update(opts_extra)
        opts["progress_hooks"] = [hook]
        opts["postprocessor_hooks"] = [pp_hook]
        try:
            with m.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except DownloadCancelled:
            raise
        except Exception as exc:
            if cancel.is_set() or isinstance(getattr(exc, "exc_info", [None, None])[1], DownloadCancelled):
                raise DownloadCancelled() from exc
            raise map_error(exc) from exc
        if info is None:
            raise ExtractorError("The extractor did not download anything.")
        if info.get("_type") == "playlist":
            info = next((e for e in info.get("entries") or [] if e), None) or {}
        return info
