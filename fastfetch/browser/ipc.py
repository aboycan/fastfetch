"""Local IPC between FastFetch, its second instances and the native-messaging host.

The running app listens on 127.0.0.1 (random port) and writes the port and a
random token to ipc.json in the per-user data folder. Only processes that can
read that file - the same Windows user - can talk to it, and every message
must carry the token.

Protocol: one JSON object per line in each direction.
  -> {"token": "...", "action": "add", "url": "...", "referrer": "...", "filename": "...", "source": "..."}
  <- {"ok": true, "id": 12} | {"ok": false, "error": "..."}
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import socket
from pathlib import Path
from typing import Awaitable, Callable

from fastfetch.config.settings import app_data_dir
from fastfetch.utils.logger import get_logger

log = get_logger("ipc")
MAX_MESSAGE = 64 * 1024
Handler = Callable[[dict], Awaitable[dict]]


def ipc_file() -> Path:
    return app_data_dir() / "ipc.json"


class IPCServer:
    def __init__(self, handler: Handler, path: Path | None = None):
        self.handler = handler
        self.path = path or ipc_file()
        self.token = secrets.token_urlsafe(32)
        self._server: asyncio.base_events.Server | None = None
        self.port: int | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0, limit=MAX_MESSAGE)
        self.port = self._server.sockets[0].getsockname()[1]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"port": self.port, "token": self.token, "pid": os.getpid()}), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)
        log.info("IPC listening on 127.0.0.1:%d", self.port)
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("token") == self.token:
                self.path.unlink()
        except (OSError, ValueError):
            pass

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), 10)
            try:
                msg = json.loads(line or b"{}")
            except ValueError:
                msg = None
            if not isinstance(msg, dict):
                reply = {"ok": False, "error": "invalid message"}
            elif not hmac.compare_digest(str(msg.get("token", "")), self.token):
                reply = {"ok": False, "error": "unauthorized"}
                log.warning("rejected IPC message with a bad token")
            else:
                msg.pop("token", None)
                try:
                    reply = await self.handler(msg)
                except Exception as exc:
                    log.exception("IPC handler failed")
                    reply = {"ok": False, "error": str(exc)}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            writer.close()


def send_to_running_instance(message: dict, path: Path | None = None, timeout: float = 5.0) -> dict | None:
    """Deliver a message to the running app; None when no instance answers."""
    path = path or ipc_file()
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        port, token = int(info["port"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    payload = dict(message, token=token)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(json.dumps(payload).encode() + b"\n")
            buf = b""
            while not buf.endswith(b"\n") and len(buf) < MAX_MESSAGE:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        return json.loads(buf or b"null")
    except (OSError, ValueError):
        return None


def validate_add_message(msg: dict) -> dict:
    """Accept only plain http(s) URLs plus a few display fields from outside."""
    from fastfetch.utils.validators import normalize_url
    url = normalize_url(str(msg.get("url", "")))
    out = {"url": url}
    for key in ("referrer", "filename", "source", "page_url"):
        v = msg.get(key)
        if isinstance(v, str) and v and len(v) < 4096:
            out[key] = v
    return out
