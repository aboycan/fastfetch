"""Header helpers: defaults, Content-Disposition parsing and redaction."""

from __future__ import annotations

import re
from email.message import Message
from urllib.parse import unquote, urlsplit

SENSITIVE_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "set-cookie",
                               "x-api-key", "x-auth-token"})
# Dropped when a redirect leaves the original origin, so a hostile redirect
# target never receives the user's credentials.
CROSS_ORIGIN_STRIP = frozenset({"authorization", "cookie", "proxy-authorization", "x-api-key",
                                "x-auth-token"})


class Headers:
    """Case-insensitive, order-preserving header map (last value wins on get)."""

    def __init__(self, items=None):
        self._items: list[tuple[str, str]] = []
        if items:
            iterable = items.items() if hasattr(items, "items") else items
            for k, v in iterable:
                self._items.append((str(k), str(v)))

    def get(self, name: str, default: str | None = None) -> str | None:
        name = name.lower()
        for k, v in reversed(self._items):
            if k.lower() == name:
                return v
        return default

    def get_all(self, name: str) -> list[str]:
        name = name.lower()
        return [v for k, v in self._items if k.lower() == name]

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None

    def __getitem__(self, name: str) -> str:
        v = self.get(name)
        if v is None:
            raise KeyError(name)
        return v

    def items(self):
        return list(self._items)

    def to_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in self._items:
            out[k] = v
        return out

    def __repr__(self) -> str:
        return f"Headers({redact_headers(self.to_dict())!r})"


def default_headers(user_agent: str) -> dict[str, str]:
    # identity: compressed transfer would make byte offsets refer to the
    # encoded stream and change the bytes written to disk.
    return {"User-Agent": user_agent, "Accept": "*/*", "Accept-Encoding": "identity",
            "Connection": "keep-alive"}


def redact_headers(headers: dict[str, str] | None) -> dict[str, str]:
    if not headers:
        return {}
    return {k: ("[REDACTED]" if k.lower() in SENSITIVE_HEADERS else v) for k, v in headers.items()}


def split_sensitive(headers: dict[str, str] | None) -> tuple[dict[str, str], dict[str, str]]:
    plain, secret = {}, {}
    for k, v in (headers or {}).items():
        (secret if k.lower() in SENSITIVE_HEADERS else plain)[k] = v
    return plain, secret


_RFC5987 = re.compile(r"^(?P<charset>[\w!#$%&+^`{}~-]*)'(?P<lang>[\w-]*)'(?P<value>.*)$")


def parse_content_disposition(value: str | None) -> str | None:
    """Filename from Content-Disposition, preferring RFC 6266 filename*."""
    if not value:
        return None
    msg = Message()
    msg["content-disposition"] = value
    params = dict((k.lower(), v) for k, v in msg.get_params(header="content-disposition", unquote=True) or [])
    star = params.get("filename*")
    if star:
        if isinstance(star, tuple):
            charset, _lang, raw = star
            try:
                return unquote(raw, encoding=charset or "utf-8", errors="strict")
            except (LookupError, UnicodeDecodeError):
                return unquote(raw, encoding="latin-1")
        m = _RFC5987.match(star)
        if m:
            try:
                return unquote(m.group("value"), encoding=m.group("charset") or "utf-8")
            except LookupError:
                return unquote(m.group("value"))
    name = params.get("filename")
    if name:
        if isinstance(name, tuple):
            name = name[2]
        # Some servers send raw UTF-8 that the email parser decoded as latin-1.
        try:
            name = name.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        return name
    return None


def filename_from_url(url: str) -> str | None:
    path = urlsplit(url).path
    if not path or path.endswith("/"):
        return None
    name = unquote(path.rsplit("/", 1)[-1])
    return name or None


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        from email.utils import parsedate_to_datetime
        from datetime import datetime, timezone
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, IndexError):
        return None
