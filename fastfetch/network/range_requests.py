"""Content-Range parsing and HTTP 206 validation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from fastfetch.core.errors import RangeNotSupportedError, RemoteChangedError

_CONTENT_RANGE = re.compile(r"^\s*bytes\s+(?:(\d+)-(\d+)|\*)/(\d+|\*)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class ContentRange:
    start: int | None
    end: int | None
    total: int | None


def parse_content_range(value: str | None) -> ContentRange | None:
    if not value:
        return None
    m = _CONTENT_RANGE.match(value)
    if not m:
        return None
    start = int(m.group(1)) if m.group(1) is not None else None
    end = int(m.group(2)) if m.group(2) is not None else None
    total = None if m.group(3) == "*" else int(m.group(3))
    if start is not None and end is not None and end < start:
        return None
    if total is not None and end is not None and end >= total:
        return None
    return ContentRange(start, end, total)


def range_header(start: int, end: int | None = None) -> str:
    return f"bytes={start}-{'' if end is None else end}"


def validate_partial_response(status: int, content_range: str | None, content_length: str | None,
                              start: int, end: int | None, expected_total: int | None) -> ContentRange:
    """Check that a response really is the byte range that was asked for.

    Returns the parsed range; the server may legally send fewer bytes than
    requested (cr.end < end) and the caller must fetch the rest.
    """
    if status == 200:
        raise RangeNotSupportedError("The server ignored the byte-range request (HTTP 200).")
    if status != 206:
        raise RangeNotSupportedError(f"Unexpected HTTP {status} for a byte-range request.")
    cr = parse_content_range(content_range)
    if cr is None or cr.start is None:
        raise RangeNotSupportedError(f"Missing or malformed Content-Range header: {content_range!r}.")
    if cr.start != start:
        raise RangeNotSupportedError(f"Server returned bytes from {cr.start}, expected {start}.")
    if end is not None and cr.end is not None and cr.end > end:
        raise RangeNotSupportedError(f"Server returned bytes up to {cr.end}, past the requested {end}.")
    if expected_total is not None and cr.total is not None and cr.total != expected_total:
        raise RemoteChangedError(
            f"The remote file size changed from {expected_total} to {cr.total} bytes.")
    if content_length is not None:
        try:
            length = int(content_length)
        except ValueError:
            raise RangeNotSupportedError("Invalid Content-Length on a partial response.") from None
        if cr.end is not None and length != cr.end - cr.start + 1:
            raise RangeNotSupportedError("Content-Length does not match Content-Range.")
    return cr
