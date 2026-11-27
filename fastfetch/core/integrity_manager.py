"""SHA-256 and size verification of finished files."""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Callable

from fastfetch.core.errors import IntegrityError

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def sha256_file(path: Path, progress: Callable[[int], None] | None = None, chunk: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    done = 0
    with open(path, "rb") as f:
        while True:
            data = f.read(chunk)
            if not data:
                break
            h.update(data)
            done += len(data)
            if progress:
                progress(done)
    return h.hexdigest()


async def sha256_file_async(path: Path, progress=None) -> str:
    return await asyncio.to_thread(sha256_file, path, progress)


def normalize_checksum(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if value.lower().startswith("sha256:"):
        value = value[7:]
    value = value.strip()
    if not _HEX64.match(value):
        raise IntegrityError("The expected SHA-256 checksum must be 64 hexadecimal characters.")
    return value.lower()


def verify_size(path: Path, expected: int | None) -> int:
    actual = Path(path).stat().st_size
    if expected is not None and actual != expected:
        raise IntegrityError(f"File size mismatch: expected {expected} bytes, got {actual}.")
    return actual


def verify_sha256(actual: str, expected: str | None) -> None:
    expected = normalize_checksum(expected)
    if expected and actual.lower() != expected:
        raise IntegrityError("SHA-256 checksum does not match the expected value.",
                             hint="The file may be corrupted or tampered with; it was not marked complete.")
