"""Chrome/Edge Native Messaging host for the FastFetch extension.

The browser starts this process and speaks length-prefixed JSON over stdio:
a 4-byte little-endian length, then UTF-8 JSON. The host validates the URL,
hands it to the running FastFetch over local IPC, or starts FastFetch with
the URL if it is not running, and replies with the outcome so the extension
can tell the user what happened.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import BinaryIO

from fastfetch.browser.ipc import send_to_running_instance, validate_add_message

HOST_NAME = "com.fastfetch.native"
MAX_INCOMING = 1024 * 1024  # Chrome caps host-bound messages; anything bigger is hostile


def read_message(stream: BinaryIO) -> dict | None:
    raw_len = stream.read(4)
    if not raw_len:
        return None
    if len(raw_len) < 4:
        raise ValueError("truncated length prefix")
    (length,) = struct.unpack("<I", raw_len)
    if length > MAX_INCOMING:
        raise ValueError(f"message too large ({length} bytes)")
    data = stream.read(length)
    if len(data) < length:
        raise ValueError("truncated message")
    msg = json.loads(data.decode("utf-8"))
    if not isinstance(msg, dict):
        raise ValueError("message must be a JSON object")
    return msg


def write_message(stream: BinaryIO, msg: dict) -> None:
    data = json.dumps(msg).encode("utf-8")
    stream.write(struct.pack("<I", len(data)) + data)
    stream.flush()


def _app_command(url: str) -> list[str]:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name("FastFetch.exe" if sys.platform == "win32" else "FastFetch")
        return [str(exe), "--add", url]
    return [sys.executable, "-m", "fastfetch.main", "--add", url]


def launch_app(url: str) -> bool:
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(_app_command(url), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True,
                         cwd=os.path.expanduser("~"))
        return True
    except OSError:
        return False


def handle(msg: dict, ipc_path: Path | None = None, launcher=launch_app) -> dict:
    kind = msg.get("type")
    if kind == "ping":
        alive = send_to_running_instance({"action": "ping"}, ipc_path) is not None
        return {"ok": True, "type": "pong", "app_running": alive}
    if kind != "download":
        return {"ok": False, "error": f"unknown message type {kind!r}"}
    try:
        clean = validate_add_message(msg)
    except Exception as exc:
        return {"ok": False, "error": getattr(exc, "message", str(exc))}
    reply = send_to_running_instance({"action": "add", **clean, "source": "browser"}, ipc_path)
    if reply is not None:
        return {"ok": bool(reply.get("ok")), "delivered": "running-app", **{k: v for k, v in reply.items() if k != "ok"}}
    if not launcher(clean["url"]):
        return {"ok": False, "error": "FastFetch is not running and could not be started."}
    for _ in range(20):  # give a freshly started app a moment to come up
        time.sleep(0.25)
        if send_to_running_instance({"action": "ping"}, ipc_path) is not None:
            break
    return {"ok": True, "delivered": "launched-app"}


def main() -> int:
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    while True:
        try:
            msg = read_message(stdin)
        except (ValueError, json.JSONDecodeError) as exc:
            write_message(stdout, {"ok": False, "error": f"bad message: {exc}"})
            return 1
        if msg is None:
            return 0
        write_message(stdout, handle(msg))


if __name__ == "__main__":
    sys.exit(main())
