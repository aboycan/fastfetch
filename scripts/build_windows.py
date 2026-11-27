"""Build FastFetch.exe with PyInstaller.

    python scripts/build_windows.py [--skip-tests] [--ffmpeg-dir C:\\ffmpeg\\bin] [--zip]

Steps: verify environment -> run the test suite -> PyInstaller -> copy the
browser extension and docs next to the executables -> sanity-check the
output -> optional zip for distribution.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "FastFetch"


def run(cmd: list[str], **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--ffmpeg-dir", help="folder containing ffmpeg.exe and ffprobe.exe to bundle")
    ap.add_argument("--zip", action="store_true", help="also create dist/FastFetch-<version>-win64.zip")
    args = ap.parse_args()

    if sys.platform != "win32":
        print("WARNING: FastFetch.exe must be built on Windows; continuing for a dry run.", file=sys.stderr)
    if sys.version_info < (3, 12):
        print("FastFetch requires Python 3.12 or later.", file=sys.stderr)
        return 1
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is missing: pip install -r requirements-dev.txt", file=sys.stderr)
        return 1
    for mod in ("PySide6", "httpx", "yt_dlp"):
        try:
            __import__(mod)
        except ImportError:
            print(f"{mod} is missing: pip install -r requirements.txt", file=sys.stderr)
            return 1

    if not args.skip_tests:
        run([sys.executable, "-m", "pytest", "-q"])

    env = dict(os.environ)
    if args.ffmpeg_dir:
        d = Path(args.ffmpeg_dir)
        if not (d / "ffmpeg.exe").exists() or not (d / "ffprobe.exe").exists():
            print(f"ffmpeg.exe/ffprobe.exe not found in {d}", file=sys.stderr)
            return 1
        env["FASTFETCH_FFMPEG_DIR"] = str(d)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "FastFetch.spec"], env=env)

    shutil.copytree(ROOT / "fastfetch" / "browser" / "extension", DIST / "extension", dirs_exist_ok=True)
    for doc in ("README.md", "docs/TROUBLESHOOTING.md", "LICENSE", "RESPONSIBLE_USE.md", "THIRD_PARTY_NOTICES.md"):
        src = ROOT / doc
        if src.exists():
            shutil.copy2(src, DIST / src.name)

    exe, host = DIST / "FastFetch.exe", DIST / "FastFetchHost.exe"
    missing = [p.name for p in (exe, host) if not p.exists()]
    if sys.platform == "win32" and missing:
        print(f"Build output is missing: {missing}", file=sys.stderr)
        return 1
    if sys.platform == "win32":
        run([str(host), "--help"])  # console exe must start and print usage

    if args.zip:
        from fastfetch import __version__
        archive = shutil.make_archive(str(ROOT / "dist" / f"FastFetch-{__version__}-win64"), "zip", DIST.parent,
                                      DIST.name)
        print(f"Created {archive}")
    print(f"\nBuild complete: {DIST}")
    print("Next: run the release checklist in docs/RELEASE_CHECKLIST.md on a clean Windows machine.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
