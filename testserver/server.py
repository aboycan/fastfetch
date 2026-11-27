"""Local HTTP test server for FastFetch tests and benchmarks.

Files are served from memory at /files/<name>. Behaviour is chosen per URL
through query parameters so each test states its scenario in the URL:

  norange=1          ignore Range, never advertise Accept-Ranges (HTTP 200)
  badrange=1         answer 206 with a Content-Range that starts elsewhere
  wrongtotal=1       answer 206 with a wrong total size
  rate=<B/s>         throttle each connection to this many bytes per second
  interrupt=<n>      drop the connection after n body bytes...
  interrupts=<k>     ...for the first k requests to this URL (default 1)
  fail=<k>           fail the first k requests to this URL with...
  status=<code>      ...this status (default 503)
  retry_after=<s>    ...and this Retry-After header
  chunked=1          send the full response with chunked encoding, no length
  noetag=1           omit ETag (Last-Modified is still sent)
  novalidators=1     omit ETag and Last-Modified
  weaketag=1         send a weak ETag
  cd=<name>          send Content-Disposition with an RFC 5987 UTF-8 filename
  redirect=<n>       redirect n times before serving
  maxconn=<n>        answer 503 when more than n requests are in flight

/echo-headers returns the request headers as JSON.
/redirect?to=<url>&code=<3xx> redirects anywhere (cross-origin tests).
Run standalone:  python -m testserver --port 8765 --size-mb 64
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import threading
import time
from dataclasses import dataclass, field
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit


@dataclass
class ServedFile:
    data: bytes
    version: int = 1
    mtime: float = field(default_factory=lambda: time.time() - 3600)

    @property
    def etag(self) -> str:
        return '"' + hashlib.sha1(self.data + str(self.version).encode()).hexdigest()[:16] + '"'

    @property
    def last_modified(self) -> str:
        return formatdate(self.mtime, usegmt=True)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests: dict[str, int] = {}
        self.range_requests = 0
        self.total_requests = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.bytes_sent = 0
        self.headers_seen: list[dict[str, str]] = []

    def reset(self):
        with self.lock:
            self.__init__()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FastFetchTestServer/1.0"

    def log_message(self, fmt, *args):  # keep test output quiet
        pass

    @property
    def app(self) -> "LocalTestServer":
        return self.server.app  # type: ignore[attr-defined]

    def do_HEAD(self):
        self._handle(head=True)

    def do_GET(self):
        self._handle(head=False)

    def _handle(self, head: bool):
        app, stats = self.app, self.app.stats
        parts = urlsplit(self.path)
        q = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        key = self.path
        with stats.lock:
            stats.total_requests += 1
            count = stats.requests.get(key, 0) + 1
            stats.requests[key] = count
            stats.in_flight += 1
            stats.max_in_flight = max(stats.max_in_flight, stats.in_flight)
            stats.headers_seen.append(dict(self.headers.items()))
            if "range" in {k.lower() for k in self.headers.keys()}:
                stats.range_requests += 1
            in_flight = stats.in_flight
        try:
            if parts.path == "/redirect" and "to" in q:
                return self._send_simple(int(q.get("code", 302)), b"", extra={"Location": q["to"]})
            if parts.path == "/echo-headers":
                return self._send_simple(200, json.dumps(dict(self.headers.items())).encode(), "application/json")
            if not parts.path.startswith("/files/"):
                return self._send_simple(404, b"not found")
            name = parts.path[len("/files/"):]
            served = app.files.get(name)
            if served is None:
                return self._send_simple(404, b"not found")
            if "maxconn" in q and in_flight > int(q["maxconn"]):
                return self._send_simple(503, b"too many connections", extra={"Retry-After": "0"})
            redirects = int(q.get("redirect", 0))
            if redirects > 0:
                q2 = dict(q)
                q2["redirect"] = str(redirects - 1)
                q2["hop"] = str(count)
                return self._send_simple(302, b"", extra={"Location": f"{parts.path}?{urlencode(q2)}"})
            fail = int(q.get("fail", 0))
            if count <= fail:
                extra = {"Retry-After": q["retry_after"]} if "retry_after" in q else {}
                return self._send_simple(int(q.get("status", 503)), b"temporary failure", extra=extra)
            self._serve_file(served, q, count, head)
        finally:
            with stats.lock:
                stats.in_flight -= 1

    def _send_simple(self, status: int, body: bytes, ctype: str = "text/plain", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve_file(self, served: ServedFile, q: dict, count: int, head: bool):
        data = served.data
        total = len(data)
        norange = q.get("norange") == "1"
        rng = self.headers.get("Range")
        if_range = self.headers.get("If-Range")
        if rng and if_range and if_range not in (served.etag, served.last_modified) \
                and if_range != "W/" + served.etag:
            rng = None
        start, end, partial = 0, total - 1, False
        if rng and not norange:
            spec = rng.strip().lower()
            if spec.startswith("bytes=") and "," not in spec:
                a, _, b = spec[6:].partition("-")
                try:
                    if a == "":
                        n = int(b)
                        start, end = max(0, total - n), total - 1
                    else:
                        start = int(a)
                        end = min(int(b), total - 1) if b else total - 1
                    if start >= total or start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    partial = True
                except ValueError:
                    pass
        body = memoryview(data)[start:end + 1]
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "application/octet-stream")
        if not norange:
            self.send_header("Accept-Ranges", "bytes")
        if q.get("novalidators") != "1":
            if q.get("noetag") != "1":
                self.send_header("ETag", ("W/" + served.etag) if q.get("weaketag") == "1" else served.etag)
            self.send_header("Last-Modified", served.last_modified)
        if "cd" in q:
            self.send_header("Content-Disposition", f"attachment; filename=\"fallback.bin\"; "
                                                    f"filename*=UTF-8''{quote(q['cd'])}")
        if partial:
            cr_start, cr_total = start, total
            if q.get("badrange") == "1" and start > 0:  # probe (0-0) passes, real segments fail
                cr_start = start + 1
            if q.get("wrongtotal") == "1":
                cr_total = total + 7
            self.send_header("Content-Range", f"bytes {cr_start}-{end}/{cr_total}")
        chunked = q.get("chunked") == "1" and not partial
        if chunked:
            self.send_header("Transfer-Encoding", "chunked")
        else:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if head:
            return
        interrupt = int(q["interrupt"]) if "interrupt" in q else None
        if interrupt is not None and count > int(q.get("interrupts", 1)):
            interrupt = None
        rate = float(q["rate"]) if "rate" in q else None
        self._stream(body, chunked, interrupt, rate)

    def _stream(self, body: bytes, chunked: bool, interrupt: int | None, rate: float | None):
        sent, block = 0, 64 * 1024
        if rate:
            block = max(1024, min(block, int(rate / 20)))
        t0 = time.monotonic()
        try:
            while sent < len(body):
                piece = body[sent:sent + block]
                if interrupt is not None and sent + len(piece) >= interrupt:
                    piece = piece[: max(0, interrupt - sent)]
                    self._write(piece, chunked)
                    self.wfile.flush()
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                self._write(piece, chunked)
                sent += len(piece)
                with self.app.stats.lock:
                    self.app.stats.bytes_sent += len(piece)
                if rate:
                    ahead = sent / rate - (time.monotonic() - t0)
                    if ahead > 0:
                        time.sleep(ahead)
            if chunked:
                self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _write(self, piece: bytes, chunked: bool):
        if not piece:
            return
        if chunked:
            self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
        else:
            self.wfile.write(piece)


class LocalTestServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.files: dict[str, ServedFile] = {}
        self.stats = Stats()
        self._httpd = ThreadingHTTPServer((host, port), _Handler)
        self._httpd.daemon_threads = True
        self._httpd.app = self  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def add_file(self, name: str, data: bytes) -> ServedFile:
        f = ServedFile(data)
        self.files[name] = f
        return f

    def add_random_file(self, name: str, size: int, seed: int = 1) -> ServedFile:
        return self.add_file(name, deterministic_bytes(size, seed))

    def change_file(self, name: str, data: bytes) -> ServedFile:
        f = self.files[name]
        f.data = data
        f.version += 1
        f.mtime = time.time()
        return f

    def url(self, name: str, **opts) -> str:
        qs = urlencode({k: (str(int(v)) if isinstance(v, bool) else str(v)) for k, v in opts.items()})
        return f"{self.base_url}/files/{quote(name)}" + (f"?{qs}" if qs else "")

    def start(self) -> "LocalTestServer":
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="ff-testserver", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def deterministic_bytes(size: int, seed: int = 1) -> bytes:
    """Fast, reproducible pseudo-random content with no repeating blocks."""
    out = bytearray()
    counter = 0
    while len(out) < size:
        out.extend(hashlib.sha256(f"{seed}:{counter}".encode()).digest() * 64)
        counter += 1
    return bytes(out[:size])


def main() -> None:
    ap = argparse.ArgumentParser(description="FastFetch local test server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--size-mb", type=int, default=64)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--json", action="store_true", help="print one JSON line with url and sha256")
    args = ap.parse_args()
    srv = LocalTestServer(args.host, args.port)
    f = srv.add_random_file("test.bin", args.size_mb * 1024 * 1024, args.seed)
    if args.json:
        print(json.dumps({"url": srv.url("test.bin"), "base_url": srv.base_url, "sha256": f.sha256}), flush=True)
    else:
        print(f"Serving {srv.url('test.bin')}  sha256={f.sha256}", flush=True)
    try:
        srv._httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
