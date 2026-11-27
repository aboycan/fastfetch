"""Build FastFetch.app for macOS with PyInstaller.

    python scripts/build_macos.py [--skip-tests] [--ffmpeg-dir /opt/homebrew/bin] [--dmg]
                                  [--sign "Developer ID Application: Name (TEAMID)"]

The app is built for the CPU architecture of the Python that runs this script
(Apple Silicon or Intel). Without --sign it is ad-hoc signed, which runs on
your own Mac; distribute to other Macs only with a Developer ID signature
and notarization (see docs/BUILD_MACOS.md).
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
APP = DIST / "FastFetch.app"


def run(cmd: list[str], **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--ffmpeg-dir", help="folder containing ffmpeg and ffprobe to bundle")
    ap.add_argument("--sign", help="Developer ID Application identity (default: ad-hoc)")
    ap.add_argument("--dmg", action="store_true", help="also create dist/FastFetch-<version>-macos-<arch>.dmg")
    args = ap.parse_args()

    if sys.platform != "darwin":
        print("FastFetch.app must be built on macOS.", file=sys.stderr)
        return 1
    if sys.version_info < (3, 12):
        print("FastFetch requires Python 3.12 or later.", file=sys.stderr)
        return 1
    for mod, pkg in (("PyInstaller", "-r requirements-dev.txt"), ("PySide6", "-r requirements.txt"),
                     ("httpx", "-r requirements.txt"), ("yt_dlp", "-r requirements.txt")):
        try:
            __import__(mod)
        except ImportError:
            print(f"{mod} is missing: pip install {pkg}", file=sys.stderr)
            return 1

    if not args.skip_tests:
        run([sys.executable, "-m", "pytest", "-q"])

    env = dict(os.environ)
    if args.ffmpeg_dir:
        d = Path(args.ffmpeg_dir).resolve()
        if not (d / "ffmpeg").exists() or not (d / "ffprobe").exists():
            print(f"ffmpeg/ffprobe not found in {d}", file=sys.stderr)
            return 1
        print("Note: Homebrew's ffmpeg links to Homebrew libraries and is not self-contained; for a portable app "
              "bundle a static build (e.g. from evermeet.cx or osxexperts.net).")
        env["FASTFETCH_FFMPEG_DIR"] = str(d)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "FastFetch.spec"], env=env)

    if not APP.exists():
        print("Build output is missing: dist/FastFetch.app", file=sys.stderr)
        return 1
    shutil.rmtree(DIST / "FastFetch", ignore_errors=True)  # the unbundled copy; the .app is the product
    shutil.copytree(ROOT / "fastfetch" / "browser" / "extension", DIST / "FastFetch Browser Extension",
                    dirs_exist_ok=True)

    identity = args.sign or "-"
    if identity == "-":
        sign = ["codesign", "--force", "--deep", "--sign", "-", str(APP)]
    else:
        # Hardened runtime is required for notarization; the entitlements let
        # the embedded Python load its own unsigned extension modules.
        sign = ["codesign", "--force", "--deep", "--timestamp", "--options", "runtime", "--entitlements",
                str(ROOT / "scripts" / "entitlements.plist"), "--sign", identity, str(APP)]
    run(sign)
    run(["codesign", "--verify", "--deep", "--strict", str(APP)])
    host = APP / "Contents" / "MacOS" / "FastFetchHost"
    run([str(host), "--help"], stdout=subprocess.DEVNULL)

    if args.dmg:
        from fastfetch import __version__
        dmg = DIST / f"FastFetch-{__version__}-macos-{platform.machine()}.dmg"
        dmg.unlink(missing_ok=True)
        staging = DIST / "dmg"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        shutil.copytree(APP, staging / "FastFetch.app", symlinks=True)
        shutil.copytree(DIST / "FastFetch Browser Extension", staging / "FastFetch Browser Extension")
        for doc in ("LICENSE", "RESPONSIBLE_USE.md", "THIRD_PARTY_NOTICES.md", "README.md"):
            shutil.copy2(ROOT / doc, staging / doc)
        (staging / "Applications").symlink_to("/Applications")
        run(["hdiutil", "create", "-volname", "FastFetch", "-srcfolder", str(staging), "-ov", "-format", "UDZO",
             str(dmg)])
        shutil.rmtree(staging)
        print(f"Created {dmg}")
    print(f"\nBuild complete: {APP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
