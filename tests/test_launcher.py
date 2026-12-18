"""fastfetch.sh: the app detaches from a terminal, everything else stays in the foreground."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

if sys.platform == "win32":
    pytest.skip("fastfetch.sh is for macOS and Linux", allow_module_level=True)

import pty

ROOT = Path(__file__).resolve().parent.parent

# Stands in for the real app: records how it was started, then behaves as told.
FAKE_MAIN = """
import os, sys, time
from pathlib import Path
tmp = Path(os.environ["FASTFETCH_HOME"]) / "started.tmp"
tmp.parent.mkdir(parents=True, exist_ok=True)
tmp.write_text("\\n".join([str(os.getpid()), str(os.getsid(0)), *sys.argv[1:]]))
tmp.rename(tmp.with_suffix(".txt"))
print("output of the app", flush=True)
mode = os.environ.get("FAKE_MODE")
if mode == "fail":
    sys.exit(3)
if mode == "run":
    time.sleep(30)
"""


@pytest.fixture
def launch(tmp_path):
    root = tmp_path / "project with space"
    (root / ".venv/bin").mkdir(parents=True)
    (root / "fastfetch/config").mkdir(parents=True)
    shutil.copy(ROOT / "fastfetch.sh", root)
    py = root / ".venv/bin/python"
    py.write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    py.chmod(0o755)
    for name in ("fastfetch/__init__.py", "fastfetch/config/__init__.py"):
        (root / name).write_text("")
    shutil.copy(ROOT / "fastfetch/config/settings.py", root / "fastfetch/config")
    (root / "fastfetch/main.py").write_text(FAKE_MAIN)
    home = tmp_path / "home"
    pids = []

    def run(*args, mode="", terminal=True):
        env = dict(os.environ, FASTFETCH_HOME=str(home), FAKE_MODE=mode)
        master, slave = pty.openpty()
        try:
            res = subprocess.run([str(root / "fastfetch.sh"), *args], env=env, timeout=20, text=True,
                                 stdin=slave if terminal else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        finally:
            os.close(master)
            os.close(slave)
        marker = home / "started.txt"
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        pid, sid, *seen = marker.read_text().split("\n")
        if mode == "run":
            pids.append(int(pid))
        return res, int(pid), int(sid), seen

    yield run
    for pid in pids:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


def test_app_detaches_from_terminal(launch):
    res, pid, sid, seen = launch("--add", "https://example.com/a b?x=1&y=2", mode="run")
    assert res.returncode == 0
    assert f"running in the background (PID {pid})" in res.stdout
    assert sid == pid  # own session: closing the terminal cannot stop it
    os.kill(pid, 0)  # still alive after the launcher returned
    assert seen == ["--add", "https://example.com/a b?x=1&y=2"]


def test_failed_start_is_reported(launch):
    res, *_ = launch(mode="fail")
    assert res.returncode == 3
    assert "output of the app" in res.stderr and "could not start" in res.stderr


def test_hand_off_to_running_app(launch):
    res, *_ = launch()
    assert res.returncode == 0 and "already running" in res.stdout


@pytest.mark.parametrize("args, seen", [(("cli", "list"), ["cli", "list"]), (("--version",), ["--version"]),
                                        (("--foreground",), [])])
def test_stays_in_foreground(launch, args, seen):
    res, pid, sid, got = launch(*args)
    assert res.stdout == "output of the app\n"
    assert got == seen and sid != pid


def test_attached_without_terminal(launch):
    res, pid, sid, _ = launch(terminal=False)
    assert res.stdout == "output of the app\n" and sid != pid
