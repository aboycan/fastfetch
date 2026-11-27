"""Environment and dependency diagnostics (shown in the app and exported with logs)."""

from __future__ import annotations

import importlib
import platform
import sys
from importlib import metadata

from fastfetch import __version__
from fastfetch.config.settings import app_data_dir

OPTIONAL = {
    "httpx": "Faster HTTP engine (falls back to the standard library)",
    "PySide6": "Desktop interface",
    "yt_dlp": "Media extraction (MediaCore)",
    "psutil": "System monitoring and benchmarks",
    "keyring": "Secure credential storage",
}
_DIST = {"yt_dlp": "yt-dlp", "PySide6": "PySide6"}


def package_version(module: str) -> str | None:
    try:
        return metadata.version(_DIST.get(module, module))
    except metadata.PackageNotFoundError:
        try:
            mod = importlib.import_module(module)
            return getattr(mod, "__version__", "installed")
        except Exception:
            return None


def collect(ffm=None) -> dict:
    deps = {name: package_version(name) for name in OPTIONAL}
    report = {
        "fastfetch": __version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "data_dir": str(app_data_dir()),
        "dependencies": deps,
        "missing": {k: v for k, v in OPTIONAL.items() if deps[k] is None},
    }
    if ffm is not None:
        report.update(ffm.diagnostics())
    return report


def format_report(report: dict) -> str:
    lines = [f"FastFetch {report['fastfetch']} — Python {report['python']} on {report['platform']}",
             f"Data folder: {report['data_dir']}", "", "Dependencies:"]
    for k, v in report["dependencies"].items():
        lines.append(f"  {k:10s} {v or 'NOT INSTALLED'}")
    for key in ("ffmpeg", "ffprobe"):
        if f"{key}_path" in report:
            lines.append(f"  {key:10s} {report.get(f'{key}_version') or 'NOT FOUND'}"
                         + (f"  ({report[f'{key}_path']})" if report.get(f"{key}_path") else ""))
    if report["missing"] or (("ffmpeg_path" in report) and not report.get("ffmpeg_path")):
        lines += ["", "How to fix missing components:"]
        for k, why in report["missing"].items():
            lines.append(f"  - {k}: {why}. Install with: pip install {_DIST.get(k, k)}")
        if "ffmpeg_path" in report and not report.get("ffmpeg_path"):
            from fastfetch.media.ffmpeg_manager import _INSTALL_CMD
            lines.append(f"  - FFmpeg: needed to merge/convert media. Install with: {_INSTALL_CMD}")
    return "\n".join(lines)
