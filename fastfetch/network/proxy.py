"""Proxy selection: explicit setting first, then the system (Windows registry / env) proxy."""

from __future__ import annotations

import urllib.request
from urllib.parse import urlsplit


def resolve_proxy(url: str, explicit: str = "", use_system: bool = True) -> str | None:
    if explicit:
        return explicit
    if not use_system:
        return None
    host = urlsplit(url).hostname or ""
    try:
        if urllib.request.proxy_bypass(host):
            return None
    except Exception:
        pass
    proxies = urllib.request.getproxies()
    scheme = urlsplit(url).scheme
    return proxies.get(scheme) or proxies.get("all") or None
