"""fastfetch.cmd: the app starts without holding the console; "cli" stays in the foreground."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

if sys.platform != "win32":
    pytest.skip("fastfetch.cmd is for Windows", allow_module_level=True)

ROOT = Path(__file__).resolve().parent.parent

FAKE_MAIN = """
import os, sys, time
from pathlib import Path
home = Path(os.environ["FASTFETCH_HOME"])
home.mkdir(parents=True, exist_ok=True)
tmp = home / "started.tmp"
tmp.write_text("\\n".join([str(os.getpid()), Path(sys.executable).name.lower(), *sys.argv[1:]]))
tmp.rename(home / "started.txt")
if sys.argv[1:2] == ["cli"]:
    print("output of the app")
    sys.exit(3)
time.sleep(30)
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project with space"
    (root / "fastfetch").mkdir(parents=True)
    shutil.copy(ROOT / "fastfetch.cmd", root)
    (root / "fastfetch/__init__.py").write_text("")
    (root / "fastfetch/main.py").write_text(FAKE_MAIN)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(root / ".venv")], check=True)
    return root


def launch(root, home, *args):
    return subprocess.run(["cmd", "/c", str(root / "fastfetch.cmd"), *args], timeout=20, text=True,
                          env=dict(os.environ, FASTFETCH_HOME=str(home)), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def test_app_runs_in_background(project, tmp_path):
    # stdout is not captured here: the app would inherit the pipe and keep it open
    home = tmp_path / "home"
    env = dict(os.environ, FASTFETCH_HOME=str(home))
    res = subprocess.run(["cmd", "/c", str(project / "fastfetch.cmd"), "--add", "https://example.com/a.zip"],
                         env=env, timeout=20)
    assert res.returncode == 0
    deadline = time.monotonic() + 20
    while not (home / "started.txt").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    pid, exe, *seen = (home / "started.txt").read_text().split("\n")
    app = psutil.Process(int(pid))  # still running after the launcher returned
    try:
        assert exe == "pythonw.exe" and seen == ["--add", "https://example.com/a.zip"]
    finally:
        app.kill()


def test_cli_stays_in_foreground(project, tmp_path):
    home = tmp_path / "home"
    res = launch(project, home, "cli", "list")
    assert res.returncode == 3 and res.stdout.strip() == "output of the app"
    assert (home / "started.txt").read_text().split("\n")[1:] == ["python.exe", "cli", "list"]
