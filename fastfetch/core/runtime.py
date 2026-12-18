"""Hosts the DownloadManager's asyncio loop on a background thread.

The GUI (and the browser IPC server) call into the manager through `call`,
which is safe from any thread.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from pathlib import Path

from fastfetch.config.settings import Settings, app_data_dir
from fastfetch.core.download_manager import DownloadManager
from fastfetch.database.database import Database
from fastfetch.utils.logger import get_logger

log = get_logger("runtime")


def build_manager(settings: Settings, db_path: Path | None = None) -> DownloadManager:
    db = Database(db_path or app_data_dir() / "fastfetch.db")
    media = formatforge = None
    try:
        from fastfetch.media.ffmpeg_manager import FFmpegManager
        from fastfetch.media.formatforge import FormatForge
        ffm = FFmpegManager(settings.ffmpeg_path, settings.ffprobe_path)
        formatforge = FormatForge(ffm)
        from fastfetch.media.mediacore import MediaCore
        media = MediaCore(settings, ffm)
    except Exception:
        log.exception("media subsystem failed to initialise; media features disabled")
    return DownloadManager(settings, db, media=media, formatforge=formatforge)


class ManagerRuntime:
    def __init__(self, manager: DownloadManager):
        self.manager = manager
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="ff-engine", daemon=True)
        self._ready = threading.Event()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.manager.start())
        self._ready.set()
        self.loop.run_forever()

    def start(self, timeout: float = 30.0) -> "ManagerRuntime":
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("download engine did not start")
        return self

    def call(self, fn, *args, **kwargs) -> concurrent.futures.Future:
        """Run fn(*args) on the engine loop; coroutines are awaited there."""
        async def runner():
            result = fn(*args, **kwargs)
            if asyncio.iscoroutine(result):
                result = await result
            return result
        return asyncio.run_coroutine_threadsafe(runner(), self.loop)

    def call_sync(self, fn, *args, timeout: float = 30.0, **kwargs):
        return self.call(fn, *args, **kwargs).result(timeout)

    @staticmethod
    async def _cancel_remaining() -> None:
        """Cancel work the manager does not track, e.g. a conversion (this ends its FFmpeg process)."""
        tasks = asyncio.all_tasks() - {asyncio.current_task()}
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def stop(self, timeout: float = 15.0) -> None:
        if not self._thread.is_alive():
            return
        try:
            self.call(self.manager.shutdown).result(timeout)
        except Exception:
            log.exception("engine shutdown did not complete cleanly")
        try:
            self.call(self._cancel_remaining).result(timeout)
        except Exception:
            log.exception("some background work did not stop")
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout)
