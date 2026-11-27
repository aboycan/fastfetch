from __future__ import annotations

import asyncio
import io
import json
import shutil
import struct
import subprocess
import threading
from pathlib import Path

import pytest

from fastfetch.browser import native_messaging as nm
from fastfetch.browser.install_native_host import build_manifest
from fastfetch.browser.ipc import IPCServer, send_to_running_instance, validate_add_message

EXT = Path(__file__).resolve().parents[1] / "fastfetch" / "browser" / "extension"


def frame(obj) -> bytes:
    data = json.dumps(obj).encode()
    return struct.pack("<I", len(data)) + data


def test_message_framing_roundtrip():
    out = io.BytesIO()
    nm.write_message(out, {"ok": True, "x": "ü"})
    assert nm.read_message(io.BytesIO(out.getvalue())) == {"ok": True, "x": "ü"}
    assert nm.read_message(io.BytesIO(b"")) is None


@pytest.mark.parametrize("raw", [b"\x01\x00", struct.pack("<I", 10) + b"{}", struct.pack("<I", 50_000_000),
                                 frame([1, 2])])
def test_malformed_messages_rejected(raw):
    with pytest.raises(ValueError):
        nm.read_message(io.BytesIO(raw))


class RunningApp:
    """An IPC server on its own loop thread, standing in for the GUI app."""

    def __init__(self, path):
        self.received = []
        self.loop = asyncio.new_event_loop()

        async def handler(msg):
            if msg.get("action") == "ping":
                return {"ok": True}
            clean = validate_add_message(msg)
            self.received.append(clean)
            return {"ok": True, "id": len(self.received)}
        self.server = IPCServer(handler, path)
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        asyncio.run_coroutine_threadsafe(self.server.start(), self.loop).result(5)

    def stop(self):
        asyncio.run_coroutine_threadsafe(self.server.stop(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)


def test_ipc_requires_token(tmp_path):
    app = RunningApp(tmp_path / "ipc.json")
    try:
        assert send_to_running_instance({"action": "ping"}, tmp_path / "ipc.json") == {"ok": True}
        info = json.loads((tmp_path / "ipc.json").read_text())
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"port": info["port"], "token": "wrong"}))
        assert send_to_running_instance({"action": "ping"}, bad) == {"ok": False, "error": "unauthorized"}
    finally:
        app.stop()
    assert not (tmp_path / "ipc.json").exists()
    assert send_to_running_instance({"action": "ping"}, tmp_path / "ipc.json") is None


def test_host_forwards_to_running_app(tmp_path):
    app = RunningApp(tmp_path / "ipc.json")
    try:
        reply = nm.handle({"type": "download", "url": "https://example.com/f.zip", "referrer": "https://example.com/",
                           "cookies": "should-be-dropped"}, tmp_path / "ipc.json")
        assert reply["ok"] and reply["delivered"] == "running-app"
        assert app.received == [{"url": "https://example.com/f.zip", "referrer": "https://example.com/",
                                 "source": "browser"}]
        assert nm.handle({"type": "ping"}, tmp_path / "ipc.json")["app_running"] is True
    finally:
        app.stop()


def test_host_launches_app_when_not_running(tmp_path, monkeypatch):
    monkeypatch.setattr(nm.time, "sleep", lambda s: None)
    launched = []
    reply = nm.handle({"type": "download", "url": "https://example.com/a.iso"}, tmp_path / "none.json",
                      launcher=lambda u: launched.append(u) or True)
    assert reply == {"ok": True, "delivered": "launched-app"} and launched == ["https://example.com/a.iso"]


@pytest.mark.parametrize("msg", [{"type": "download", "url": "javascript:alert(1)"},
                                 {"type": "download", "url": "file:///C:/Windows/win.ini"},
                                 {"type": "download"}, {"type": "exec", "cmd": "calc"}])
def test_host_rejects_bad_requests(tmp_path, msg):
    reply = nm.handle(msg, tmp_path / "none.json", launcher=lambda u: pytest.fail("must not launch"))
    assert reply["ok"] is False


def test_host_main_loop_over_stdio(tmp_path, monkeypatch):
    stdin = io.BytesIO(frame({"type": "exec"}) + frame({"type": "bogus"}))
    stdout = io.BytesIO()
    monkeypatch.setattr(nm.sys, "stdin", type("S", (), {"buffer": stdin})())
    monkeypatch.setattr(nm.sys, "stdout", type("S", (), {"buffer": stdout})())
    assert nm.main() == 0
    out = io.BytesIO(stdout.getvalue())
    assert nm.read_message(out)["ok"] is False and nm.read_message(out)["ok"] is False


def test_native_host_manifest():
    m = build_manifest(["abcdefghijklmnopabcdefghijklmnop"], Path("C:/FastFetch/FastFetchHost.exe"))
    assert m["name"] == "com.fastfetch.native" and m["type"] == "stdio"
    assert m["allowed_origins"] == ["chrome-extension://abcdefghijklmnopabcdefghijklmnop/"]
    with pytest.raises(ValueError):
        build_manifest(["not-an-id"], Path("x"))


def test_extension_manifest_is_valid_mv3():
    m = json.loads((EXT / "manifest.json").read_text())
    assert m["manifest_version"] == 3 and "nativeMessaging" in m["permissions"]
    for rel in [m["background"]["service_worker"], m["action"]["default_popup"], m["options_page"],
                *m["icons"].values()]:
        assert (EXT / rel).exists(), rel
    assert "com.fastfetch.native" in (EXT / "background.js").read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("script", ["background.js", "popup.js", "options.js"])
def test_extension_scripts_parse(script):
    subprocess.run(["node", "--check", str(EXT / script)], check=True)


def test_macos_manifest_locations(tmp_path):
    from fastfetch.browser.install_native_host import manifest_dirs
    dirs = manifest_dirs("darwin", tmp_path)
    assert tmp_path / "Library/Application Support/Google/Chrome/NativeMessagingHosts" in dirs
    assert tmp_path / "Library/Application Support/Microsoft Edge/NativeMessagingHosts" in dirs
    assert manifest_dirs("win32", tmp_path) == []


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="POSIX manifest files")
def test_install_writes_manifest_only_for_installed_browsers(tmp_path, monkeypatch):
    from fastfetch.browser import install_native_host as inst
    monkeypatch.setattr(inst.Path, "home", classmethod(lambda cls: tmp_path))
    plat = "darwin" if __import__("sys").platform == "darwin" else "linux"
    chrome_root = inst.manifest_dirs(plat, tmp_path)[0].parent
    chrome_root.mkdir(parents=True)
    paths = inst.install(["abcdefghijklmnopabcdefghijklmnop"])
    assert paths == [chrome_root / "NativeMessagingHosts" / "com.fastfetch.native.json"]
    manifest = json.loads(paths[0].read_text())
    launcher = Path(manifest["path"])
    assert launcher.exists() and launcher.stat().st_mode & 0o111
    inst.uninstall()
    assert not paths[0].exists()
