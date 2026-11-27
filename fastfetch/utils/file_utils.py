"""Filename sanitisation, safe paths, disk-space checks and atomic finalisation."""

from __future__ import annotations

import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path

from fastfetch.core.errors import DiskFullError, FileSystemError

_RESERVED_WINDOWS = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                     *(f"LPT{i}" for i in range(1, 10))}
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
MAX_FILENAME_LENGTH = 200
TEMP_SUFFIX = ".ffpart"


def sanitize_filename(name: str | None, default: str = "download") -> str:
    """Make an untrusted (server- or user-supplied) name safe on Windows.

    Directory components are discarded entirely so "../../evil.exe" becomes
    "evil.exe", never a path outside the destination.
    """
    if not name:
        return default
    name = unicodedata.normalize("NFC", str(name))
    name = name.replace("\\", "/").split("/")[-1]
    name = _INVALID_CHARS.sub("_", name)
    name = name.strip().rstrip(". ")
    name = re.sub(r"\s+", " ", name)
    if not name or set(name) <= {".", "_", " "}:
        return default
    base = name.split(".")[0].upper()
    if base in _RESERVED_WINDOWS:
        name = "_" + name
    if len(name) > MAX_FILENAME_LENGTH:
        root, ext = os.path.splitext(name)
        ext = ext[:20]
        name = root[: MAX_FILENAME_LENGTH - len(ext)] + ext
    return name


def ensure_within(base: Path, candidate: Path) -> Path:
    base_r = Path(base).resolve()
    cand_r = Path(candidate).resolve()
    if cand_r != base_r and base_r not in cand_r.parents:
        raise FileSystemError(f"Refusing to write outside the destination folder: {candidate}")
    return cand_r


def unique_path(path: Path, reserved: set[Path] | None = None) -> Path:
    """Return path, or "name (n).ext" if it already exists or is reserved."""
    reserved = reserved or set()
    if not path.exists() and path not in reserved:
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(1, 10_000):
        cand = path.with_name(f"{stem} ({i}){suffix}")
        if not cand.exists() and cand not in reserved:
            return cand
    raise FileSystemError(f"Could not find a free file name for {path.name}.")


def disk_free(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


def check_disk_space(path: Path, needed: int, margin: int = 16 * 1024 * 1024) -> None:
    free = disk_free(path)
    if needed + margin > free:
        raise DiskFullError(
            f"Not enough disk space: {needed} bytes needed, {free} bytes free.",
            hint="Free some space or choose another destination folder.")


def set_sparse(fileobj) -> bool:
    """Mark a file sparse on NTFS so preallocating a large file is instant.

    Without this, writing a segment near the end of a preallocated file makes
    NTFS zero-fill everything before it first. Best-effort; returns success.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        FSCTL_SET_SPARSE = 0x000900C4
        handle = msvcrt.get_osfhandle(fileobj.fileno())
        returned = wintypes.DWORD()
        ok = ctypes.windll.kernel32.DeviceIoControl(
            wintypes.HANDLE(handle), FSCTL_SET_SPARSE, None, 0, None, 0, ctypes.byref(returned), None)
        return bool(ok)
    except Exception:
        return False


def atomic_finalize(temp: Path, final: Path) -> Path:
    try:
        os.replace(temp, final)
    except OSError as exc:
        raise FileSystemError(f"Could not move the finished file into place: {exc}") from exc
    return final


def safe_unlink(path: Path | None) -> None:
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
