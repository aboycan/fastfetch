"""Remote identity checks that decide whether partial data may be resumed."""

from __future__ import annotations

from dataclasses import dataclass


def strong_etag(etag: str | None) -> str | None:
    if not etag or etag.startswith("W/"):
        return None
    return etag


def if_range_value(etag: str | None, last_modified: str | None) -> str | None:
    # If-Range accepts only a strong validator; a weak ETag would make the
    # server always send the whole file.
    return strong_etag(etag) or last_modified or None


def _norm_etag(etag: str | None) -> str | None:
    if not etag:
        return None
    return etag[2:] if etag.startswith("W/") else etag


@dataclass
class IdentityCheck:
    same: bool
    reason: str = ""


def check_identity(stored_size: int | None, stored_etag: str | None, stored_lm: str | None,
                   remote_size: int | None, remote_etag: str | None, remote_lm: str | None) -> IdentityCheck:
    if stored_size is not None and remote_size is not None and stored_size != remote_size:
        return IdentityCheck(False, f"size changed from {stored_size} to {remote_size} bytes")
    if stored_etag:
        if not remote_etag:
            return IdentityCheck(False, "the server no longer reports an ETag, so the file cannot be verified")
        if _norm_etag(stored_etag) != _norm_etag(remote_etag):
            return IdentityCheck(False, "ETag changed")
    if stored_lm:
        if remote_lm and remote_lm != stored_lm:
            return IdentityCheck(False, "Last-Modified changed")
        if not remote_lm and not stored_etag:
            return IdentityCheck(False, "the server no longer reports Last-Modified")
    if stored_size is not None and remote_size is None:
        return IdentityCheck(False, "the server no longer reports the file size")
    return IdentityCheck(True)
