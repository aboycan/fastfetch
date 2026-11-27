"""URL validation, normalisation and local-network classification."""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import quote, urlsplit, urlunsplit

from fastfetch.core.errors import URLValidationError

ALLOWED_SCHEMES = ("http", "https")
_BARE_HOST = re.compile(r"^[\w.-]+\.[a-z]{2,}(?::\d+)?(?:[/?#].*)?$", re.IGNORECASE)
_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def normalize_url(raw: str) -> str:
    """Return a canonical http(s) URL or raise URLValidationError.

    A bare "example.com/file.zip" is accepted and promoted to https because
    that is what users paste from address bars.
    """
    if raw is None:
        raise URLValidationError("No URL was provided.")
    text = raw.strip().strip('"').strip("'")
    if not text:
        raise URLValidationError("The URL is empty.", hint="Paste a full link such as https://example.com/file.zip.")
    if any(c in text for c in "\r\n\t"):
        raise URLValidationError("The URL contains control characters.")
    if "://" not in text:
        if _BARE_HOST.match(text):
            text = "https://" + text
        else:
            raise URLValidationError("This does not look like a web address.",
                                     hint="Include the scheme, e.g. https://.")
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise URLValidationError(f"Unsupported URL scheme '{parts.scheme}'.",
                                 hint="Only http:// and https:// links can be downloaded.")
    host = parts.hostname
    if not host:
        raise URLValidationError("The URL has no host name.")
    try:
        port = parts.port
    except ValueError as exc:
        raise URLValidationError("The URL has an invalid port number.") from exc
    try:
        ascii_host = host.encode("idna").decode("ascii") if not _is_ip(host) else host
    except UnicodeError as exc:
        raise URLValidationError("The host name is not valid.") from exc
    if ":" in ascii_host:
        ascii_host = f"[{ascii_host}]"
    netloc = ascii_host.lower()
    if parts.username:
        userinfo = quote(parts.username, safe="")
        if parts.password is not None:
            userinfo += ":" + quote(parts.password, safe="")
        netloc = f"{userinfo}@{netloc}"
    default_port = 443 if scheme == "https" else 80
    if port and port != default_port:
        netloc += f":{port}"
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="=&%:@!$'()*+,;/?-._~")
    return urlunsplit((scheme, netloc, path, query, ""))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def origin_of(url: str) -> tuple[str, str, int]:
    p = urlsplit(url)
    return p.scheme, (p.hostname or "").lower(), p.port or (443 if p.scheme == "https" else 80)


def is_private_address(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved
            or addr.is_multicast or addr.is_unspecified)


def is_local_host(host: str, resolve: bool = True) -> bool:
    """True when host is loopback, private or link-local.

    Resolution is blocking; call through a thread from async code.
    """
    host = host.strip("[]").lower()
    if host in _LOCAL_NAMES or host.endswith(".localhost"):
        return True
    if _is_ip(host):
        return is_private_address(host)
    if not resolve:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return any(is_private_address(info[4][0]) for info in infos)
