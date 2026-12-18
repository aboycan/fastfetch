"""Locate FFmpeg/FFprobe, report versions and run them safely."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from fastfetch.core.errors import DependencyMissingError
from fastfetch.utils.logger import get_logger

log = get_logger("ffmpeg")
_INSTALL_CMD = {"win32": "winget install Gyan.FFmpeg", "darwin": "brew install ffmpeg"}.get(
    sys.platform, "sudo apt install ffmpeg")
INSTALL_HINT = (f"Install FFmpeg (for example: {_INSTALL_CMD}), restart FastFetch, or set the "
                "FFmpeg path in Settings > Media.")
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def kill_tree(pid: int) -> None:
    """Kill a process and its children. FFmpeg from Chocolatey or Scoop is a small "shim" that starts the real one."""
    try:
        import psutil
        proc = psutil.Process(pid)
        for p in (*proc.children(recursive=True), proc):
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
    except Exception as exc:  # already gone, or psutil is missing
        log.debug("could not stop process tree %s: %s", pid, exc)


def _bundled_dirs() -> list[Path]:
    dirs = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).parent
        dirs += [exe_dir, exe_dir / "ffmpeg", exe_dir / "bin", Path(getattr(sys, "_MEIPASS", exe_dir)) / "ffmpeg"]
    dirs.append(Path(__file__).resolve().parents[2] / "bin")
    if sys.platform == "darwin":
        # GUI apps started from Finder don't inherit the shell PATH, so look
        # where Homebrew and MacPorts install explicitly.
        dirs += [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/opt/local/bin")]
    return dirs


class FFmpegManager:
    def __init__(self, ffmpeg_path: str = "", ffprobe_path: str = ""):
        self._explicit = {"ffmpeg": ffmpeg_path, "ffprobe": ffprobe_path}
        self._cache: dict[str, Path | None] = {}
        self._encoders: set[str] | None = None

    def locate(self, name: str) -> Path | None:
        if name in self._cache:
            return self._cache[name]
        found: Path | None = None
        explicit = self._explicit.get(name)
        exe = name + (".exe" if sys.platform == "win32" else "")
        if explicit:
            p = Path(explicit)
            if p.is_dir():
                p = p / exe
            found = p if p.is_file() else None
            if found is None:
                log.warning("configured %s path does not exist: %s", name, explicit)
        if found is None:
            for d in _bundled_dirs():
                if (d / exe).is_file():
                    found = d / exe
                    break
        if found is None:
            w = shutil.which(name)
            found = Path(w) if w else None
        self._cache[name] = found
        return found

    @property
    def ffmpeg(self) -> Path | None:
        return self.locate("ffmpeg")

    @property
    def ffprobe(self) -> Path | None:
        return self.locate("ffprobe")

    def require(self, name: str) -> Path:
        p = self.locate(name)
        if p is None:
            raise DependencyMissingError(f"{name} was not found.", hint=INSTALL_HINT)
        return p

    def version(self, name: str) -> str | None:
        p = self.locate(name)
        if p is None:
            return None
        try:
            out = subprocess.run([str(p), "-version"], capture_output=True, text=True, timeout=10,
                                 creationflags=_CREATE_NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(rf"{name} version (\S+)", out)
        return m.group(1) if m else (out.splitlines()[0] if out else None)

    def encoders(self) -> set[str]:
        if self._encoders is None:
            p = self.require("ffmpeg")
            out = subprocess.run([str(p), "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15,
                                 creationflags=_CREATE_NO_WINDOW).stdout
            self._encoders = {m.group(1) for m in re.finditer(r"^\s[VAS][\w.]{5}\s+(\S+)", out, re.MULTILINE)}
        return self._encoders

    def has_encoder(self, name: str) -> bool:
        try:
            return name in self.encoders()
        except (DependencyMissingError, OSError, subprocess.SubprocessError):
            return False

    async def run(self, args: list[str], timeout: float | None = None) -> tuple[int, str]:
        """Run ffmpeg; returns (returncode, stderr tail). Killed on cancellation."""
        exe = self.require("ffmpeg")
        proc = await asyncio.create_subprocess_exec(
            str(exe), "-hide_banner", "-nostdin", "-y", *args, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE, creationflags=_CREATE_NO_WINDOW)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            kill_tree(proc.pid)
            try:
                proc.kill()  # in case the tree could not be read
            except ProcessLookupError:
                pass
            await proc.wait()
            raise
        text = err.decode("utf-8", "replace")
        return proc.returncode, "\n".join(text.strip().splitlines()[-15:])

    async def probe(self, path: Path) -> dict:
        exe = self.require("ffprobe")
        proc = await asyncio.create_subprocess_exec(
            str(exe), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=_CREATE_NO_WINDOW)
        out, err = await proc.communicate()
        if proc.returncode != 0:
            return {"error": err.decode("utf-8", "replace").strip()}
        try:
            return json.loads(out or b"{}")
        except ValueError:
            return {"error": "ffprobe returned invalid JSON"}

    def diagnostics(self) -> dict:
        return {"ffmpeg_path": str(self.ffmpeg) if self.ffmpeg else None, "ffmpeg_version": self.version("ffmpeg"),
                "ffprobe_path": str(self.ffprobe) if self.ffprobe else None,
                "ffprobe_version": self.version("ffprobe")}
