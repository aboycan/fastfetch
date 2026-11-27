"""Async HTTP client with pluggable transports.

The engine only sees `HttpClient`/`Response`. Two transports implement it:

* httpx (preferred, used when installed), native asyncio.
* the standard library's http.client, run on a dedicated thread pool. It has
  no third-party dependencies, which keeps FastFetch working - and testable -
  when httpx is unavailable.

Redirects are followed here rather than by the transport so both behave
identically: credentials are stripped on cross-origin hops and a redirect
from a public host into the local network is refused.
"""

from __future__ import annotations

import asyncio
import http.client
import socket
import ssl
import threading
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from typing import AsyncIterator
from urllib.parse import unquote, urljoin, urlsplit

from fastfetch.core.errors import NetworkError, URLValidationError
from fastfetch.network.headers import CROSS_ORIGIN_STRIP, Headers, default_headers
from fastfetch.network.proxy import resolve_proxy
from fastfetch.utils.validators import host_of, is_local_host, normalize_url, origin_of

REDIRECT_STATUSES = (301, 302, 303, 307, 308)
DEFAULT_CHUNK = 256 * 1024


class Response(ABC):
    status: int
    reason: str
    headers: Headers
    url: str

    @property
    def content_length(self) -> int | None:
        value = self.headers.get("content-length")
        try:
            return int(value) if value is not None else None
        except ValueError:
            return None

    @abstractmethod
    def aiter_bytes(self, chunk_size: int = DEFAULT_CHUNK) -> AsyncIterator[bytes]: ...

    @abstractmethod
    async def aclose(self) -> None: ...

    async def read_all(self, limit: int = 16 * 1024 * 1024) -> bytes:
        buf = bytearray()
        async for chunk in self.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > limit:
                break
        return bytes(buf)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()


class Transport(ABC):
    name = "abstract"

    @abstractmethod
    async def send(self, method: str, url: str, headers: dict[str, str], proxy: str | None) -> Response: ...

    @abstractmethod
    async def aclose(self) -> None: ...


# --------------------------------------------------------------------------- stdlib


class _StdlibResponse(Response):
    def __init__(self, transport: "StdlibTransport", key, conn, resp: http.client.HTTPResponse, url: str,
                 method: str):
        self._t = transport
        self._key = key
        self._conn = conn
        self._resp = resp
        self.status = resp.status
        self.reason = resp.reason
        self.headers = Headers(resp.getheaders())
        self.url = url
        self._finished = method == "HEAD" or resp.status in (204, 304)
        self._closed = False

    async def aiter_bytes(self, chunk_size: int = DEFAULT_CHUNK) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        while not self._finished:
            try:
                data = await loop.run_in_executor(self._t.executor, self._resp.read1, chunk_size)
            except (socket.timeout, TimeoutError) as exc:
                raise NetworkError("The server stopped sending data (read timed out).") from exc
            except (OSError, http.client.HTTPException, ValueError) as exc:
                if self._closed:
                    return
                raise NetworkError(f"Connection error while receiving data: {exc}") from exc
            if not data:
                self._finished = True
                break
            yield data

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._finished and not self._resp.will_close:
            self._resp.close()
            self._t.release(self._key, self._conn)
        else:
            self._t.discard(self._conn)


class StdlibTransport(Transport):
    name = "stdlib"

    def __init__(self, connect_timeout: float = 15.0, read_timeout: float = 30.0, verify_tls: bool = True,
                 max_workers: int = 128, max_idle_per_host: int = 16):
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_idle_per_host = max_idle_per_host
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ff-http")
        self._idle: dict[tuple, list[http.client.HTTPConnection]] = {}
        self._lock = threading.Lock()
        self._ssl = ssl.create_default_context()
        if not verify_tls:
            self._ssl.check_hostname = False
            self._ssl.verify_mode = ssl.CERT_NONE

    def _new_conn(self, scheme: str, host: str, port: int, proxy: str | None):
        if proxy:
            p = urlsplit(proxy)
            phost, pport = p.hostname, p.port or (443 if p.scheme == "https" else 8080)
            if scheme == "https":
                conn = http.client.HTTPSConnection(phost, pport, timeout=self.connect_timeout, context=self._ssl)
                tunnel_headers = {}
                if p.username:
                    import base64
                    cred = f"{unquote(p.username)}:{unquote(p.password or '')}".encode()
                    tunnel_headers["Proxy-Authorization"] = "Basic " + base64.b64encode(cred).decode()
                conn.set_tunnel(host, port, headers=tunnel_headers)
            else:
                conn = http.client.HTTPConnection(phost, pport, timeout=self.connect_timeout)
        elif scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=self.connect_timeout, context=self._ssl)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=self.connect_timeout)
        conn.connect()
        conn.sock.settimeout(self.read_timeout)
        return conn

    def _acquire(self, key):
        with self._lock:
            idle = self._idle.get(key)
            return idle.pop() if idle else None

    def release(self, key, conn) -> None:
        with self._lock:
            idle = self._idle.setdefault(key, [])
            if len(idle) < self.max_idle_per_host:
                idle.append(conn)
                return
        conn.close()

    @staticmethod
    def discard(conn) -> None:
        try:
            if conn.sock is not None:
                conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()

    def _send_sync(self, method: str, url: str, headers: dict[str, str], proxy: str | None):
        parts = urlsplit(url)
        scheme = parts.scheme
        host = parts.hostname
        port = parts.port or (443 if scheme == "https" else 80)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        if proxy and scheme == "http":
            target = url
        key = (scheme, host, port, proxy)
        hdrs = dict(headers)
        hdrs.setdefault("Host", parts.netloc.rsplit("@", 1)[-1])
        for attempt in (0, 1):
            conn = self._acquire(key) if attempt == 0 else None
            reused = conn is not None
            try:
                if conn is None:
                    conn = self._new_conn(scheme, host, port, proxy)
                conn.request(method, target, headers=hdrs)
                resp = conn.getresponse()
                return key, conn, resp
            except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError,
                    http.client.CannotSendRequest, http.client.BadStatusLine) as exc:
                if conn is not None:
                    conn.close()
                if reused:
                    continue  # stale keep-alive connection; retry once on a fresh one
                raise NetworkError(f"Connection to {host} was closed: {exc}") from exc
            except (socket.timeout, TimeoutError) as exc:
                if conn is not None:
                    conn.close()
                raise NetworkError(f"Connection to {host} timed out.") from exc
            except ssl.SSLError as exc:
                if conn is not None:
                    conn.close()
                raise NetworkError(f"TLS error talking to {host}: {exc.reason or exc}",
                                   hint="Check the system date/time and certificates.") from exc
            except socket.gaierror as exc:
                raise NetworkError(f"Could not resolve host '{host}'.",
                                   hint="Check the address and your internet connection.") from exc
            except OSError as exc:
                if conn is not None:
                    conn.close()
                raise NetworkError(f"Could not connect to {host}: {exc}") from exc
        raise NetworkError(f"Connection to {host} failed.")

    async def send(self, method, url, headers, proxy):
        loop = asyncio.get_running_loop()
        key, conn, resp = await loop.run_in_executor(self.executor, self._send_sync, method, url, headers, proxy)
        return _StdlibResponse(self, key, conn, resp, url, method)

    async def aclose(self) -> None:
        with self._lock:
            conns = [c for lst in self._idle.values() for c in lst]
            self._idle.clear()
        for c in conns:
            c.close()
        self.executor.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------------------------------------- httpx


class _HttpxResponse(Response):
    def __init__(self, resp, url: str):
        self._resp = resp
        self.status = resp.status_code
        self.reason = resp.reason_phrase
        self.headers = Headers(resp.headers.multi_items())
        self.url = url

    async def aiter_bytes(self, chunk_size: int = DEFAULT_CHUNK) -> AsyncIterator[bytes]:
        import httpx
        try:
            # aiter_raw, not aiter_bytes: no content decoding, original bytes only.
            async for chunk in self._resp.aiter_raw(chunk_size):
                yield chunk
        except httpx.TimeoutException as exc:
            raise NetworkError("The server stopped sending data (read timed out).") from exc
        except (httpx.TransportError, httpx.StreamError) as exc:
            raise NetworkError(f"Connection error while receiving data: {exc}") from exc

    async def aclose(self) -> None:
        await self._resp.aclose()


class HttpxTransport(Transport):
    name = "httpx"

    def __init__(self, connect_timeout: float = 15.0, read_timeout: float = 30.0, verify_tls: bool = True):
        import httpx
        self._httpx = httpx
        self._timeout = httpx.Timeout(read_timeout, connect=connect_timeout)
        self._verify = verify_tls
        self._clients: dict[str | None, object] = {}

    def _client(self, proxy: str | None):
        client = self._clients.get(proxy)
        if client is None:
            httpx = self._httpx
            client = httpx.AsyncClient(
                timeout=self._timeout, verify=self._verify, follow_redirects=False, trust_env=False,
                proxy=proxy, http2=False,
                limits=httpx.Limits(max_connections=None, max_keepalive_connections=64))
            self._clients[proxy] = client
        return client

    async def send(self, method, url, headers, proxy):
        httpx = self._httpx
        client = self._client(proxy)
        request = client.build_request(method, url, headers=headers)
        try:
            resp = await client.send(request, stream=True)
        except httpx.ConnectTimeout as exc:
            raise NetworkError(f"Connection to {host_of(url)} timed out.") from exc
        except httpx.TimeoutException as exc:
            raise NetworkError(f"Request to {host_of(url)} timed out.") from exc
        except httpx.ConnectError as exc:
            raise NetworkError(f"Could not connect to {host_of(url)}: {exc}",
                               hint="Check the address and your internet connection.") from exc
        except httpx.TransportError as exc:
            raise NetworkError(f"Network error talking to {host_of(url)}: {exc}") from exc
        return _HttpxResponse(resp, url)

    async def aclose(self) -> None:
        for c in self._clients.values():
            await c.aclose()
        self._clients.clear()


def httpx_available() -> bool:
    try:
        import httpx  # noqa: F401
        return True
    except ImportError:
        return False


def make_transport(backend: str = "auto", connect_timeout: float = 15.0, read_timeout: float = 30.0,
                   verify_tls: bool = True) -> Transport:
    if backend == "httpx" or (backend == "auto" and httpx_available()):
        return HttpxTransport(connect_timeout, read_timeout, verify_tls)
    return StdlibTransport(connect_timeout, read_timeout, verify_tls)


# --------------------------------------------------------------------------- client


class HttpClient:
    def __init__(self, transport: Transport | None = None, *, user_agent: str = "FastFetch/1.0",
                 proxy_url: str = "", use_system_proxy: bool = True, block_private_redirects: bool = True,
                 max_redirects: int = 10):
        self.transport = transport or make_transport()
        self.user_agent = user_agent
        self.proxy_url = proxy_url
        self.use_system_proxy = use_system_proxy
        self.block_private_redirects = block_private_redirects
        self.max_redirects = max_redirects
        self.request_count = 0

    @classmethod
    def from_settings(cls, settings) -> "HttpClient":
        transport = make_transport(settings.http_backend, settings.connect_timeout, settings.read_timeout,
                                   settings.verify_tls)
        return cls(transport, user_agent=settings.user_agent, proxy_url=settings.proxy_url,
                   use_system_proxy=settings.use_system_proxy,
                   block_private_redirects=settings.block_private_redirects)

    async def request(self, method: str, url: str, headers: dict[str, str] | None = None,
                      follow_redirects: bool = True) -> Response:
        hdrs = default_headers(self.user_agent)
        hdrs.update(headers or {})
        current = url
        start_origin = origin_of(url)
        start_is_local: bool | None = None
        for _hop in range(self.max_redirects + 1):
            proxy = resolve_proxy(current, self.proxy_url, self.use_system_proxy)
            self.request_count += 1
            resp = await self.transport.send(method, current, hdrs, proxy)
            location = resp.headers.get("location")
            if not (follow_redirects and resp.status in REDIRECT_STATUSES and location):
                resp.url = current
                return resp
            await resp.aclose()
            try:
                nxt = normalize_url(urljoin(current, location))
            except URLValidationError as exc:
                raise URLValidationError(f"The server redirected to an invalid address: {location}") from exc
            if self.block_private_redirects:
                if start_is_local is None:
                    start_is_local = await asyncio.to_thread(is_local_host, host_of(url))
                if not start_is_local and await asyncio.to_thread(is_local_host, host_of(nxt)):
                    raise URLValidationError(
                        "Blocked a redirect from a public site into your local network.",
                        hint="Disable 'block private redirects' in Settings if this is intended.")
            if origin_of(nxt) != start_origin:
                hdrs = {k: v for k, v in hdrs.items() if k.lower() not in CROSS_ORIGIN_STRIP}
            if resp.status == 303 or (resp.status in (301, 302) and method == "POST"):
                method = "GET"
            current = nxt
        raise NetworkError(f"Too many redirects (more than {self.max_redirects}).")

    async def get(self, url: str, headers: dict[str, str] | None = None) -> Response:
        return await self.request("GET", url, headers)

    async def aclose(self) -> None:
        await self.transport.aclose()
