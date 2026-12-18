"""The Exit button ends the real FastFetch process, on every platform."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

pytest.importorskip("PySide6")

ROOT = Path(__file__).resolve().parent.parent

# Runs the real app and presses Exit (or closes the window) once `ready()` is true.
DRIVER = """
import sys, time
from pathlib import Path
from PySide6.QtCore import QTimer
from fastfetch.config.settings import Settings, app_data_dir
from fastfetch.gui.main_window import MainWindow
mode, tmp = sys.argv[1], Path(sys.argv[2])
Settings(responsible_use_accepted=True, download_dir=str(tmp / "dl")).save()
MainWindow._save_layout = lambda self: None  # leave the user's own window layout alone
MainWindow._tray = lambda self: setattr(self, "tray", None)
original = MainWindow.__init__

def init(self, *args):
    original(self, *args)
    if mode == "stuck":
        import asyncio
        self.bridge.call(asyncio.to_thread, time.sleep, 120)
    if mode == "ffmpeg":
        self.bridge.call(self.m.formatforge.ffm.run, ["-re", "-f", "lavfi", "-i", "anullsrc", "-t", "120",
                                                       "-f", "null", "-"])
    def press():
        if mode == "ffmpeg":
            import psutil
            pids = [c.pid for c in psutil.Process().children(recursive=True) if c.name().lower().startswith("ffmpeg")]
            if not pids:
                return
            (tmp / "ffmpeg.pid").write_text(" ".join(map(str, pids)))
        timer.stop()
        (tmp / "pressed").write_text(str(time.time()))
        self.close() if mode == "close" else self.exit_btn.click()
    self._press = timer = QTimer(self)
    timer.timeout.connect(press)
    timer.start(500)

MainWindow.__init__ = init
from fastfetch.main import main
sys.exit(main([]))
"""


@pytest.mark.parametrize("mode", ["exit", "close", "stuck", "ffmpeg"])
def test_process_ends(tmp_path, mode):
    if mode == "ffmpeg" and shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg is required")
    env = dict(os.environ, FASTFETCH_HOME=str(tmp_path / "home"), QT_QPA_PLATFORM="offscreen")
    app = subprocess.Popen([sys.executable, "-c", DRIVER, mode, str(tmp_path)], cwd=ROOT, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out, _ = app.communicate(timeout=60)
    finally:
        app.kill()
    assert app.returncode == 0, out
    assert time.time() - float((tmp_path / "pressed").read_text()) < 15
    assert not (tmp_path / "home" / "ipc.json").exists()  # the next start is not mistaken for a hand-off
    if mode == "ffmpeg":
        pids = [int(p) for p in (tmp_path / "ffmpeg.pid").read_text().split()]  # two with a Chocolatey shim
        assert pids and not any(psutil.pid_exists(p) for p in pids)
