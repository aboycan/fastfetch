"""Register the Native Messaging host with Chrome, Edge and Chromium for the current user.

    Windows:  FastFetchHost.exe --install --extension-id <id> [--extension-id <id2>]
    macOS:    /Applications/FastFetch.app/Contents/MacOS/FastFetchHost --install --extension-id <id>
    Source:   python -m fastfetch.browser.install_native_host --install --extension-id <id>
    Remove:   ... --uninstall

The extension ID is shown on chrome://extensions (or edge://extensions) after
loading the unpacked extension from the `extension` folder.

Windows finds the manifest through a registry key; macOS and Linux find it
by file name in each browser's NativeMessagingHosts folder.
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import sys
from pathlib import Path

from fastfetch.browser.native_messaging import HOST_NAME
from fastfetch.config.settings import app_data_dir

REG_PATHS = (rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}",
             rf"Software\Microsoft\Edge\NativeMessagingHosts\{HOST_NAME}",
             rf"Software\Chromium\NativeMessagingHosts\{HOST_NAME}")
_EXT_ID = re.compile(r"^[a-p]{32}$")


def manifest_dirs(platform: str | None = None, home: Path | None = None) -> list[Path]:
    """Per-user NativeMessagingHosts folders (empty on Windows: it uses the registry)."""
    platform = platform or sys.platform
    home = home or Path.home()
    if platform == "darwin":
        base = home / "Library" / "Application Support"
        return [base / "Google" / "Chrome" / "NativeMessagingHosts",
                base / "Microsoft Edge" / "NativeMessagingHosts",
                base / "Chromium" / "NativeMessagingHosts",
                base / "BraveSoftware" / "Brave-Browser" / "NativeMessagingHosts"]
    if platform.startswith("linux"):
        base = home / ".config"
        return [base / "google-chrome" / "NativeMessagingHosts", base / "microsoft-edge" / "NativeMessagingHosts",
                base / "chromium" / "NativeMessagingHosts",
                base / "BraveSoftware" / "Brave-Browser" / "NativeMessagingHosts"]
    return []


def host_executable() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).with_name("FastFetchHost.exe" if sys.platform == "win32" else "FastFetchHost")
    root = Path(__file__).resolve().parents[2]
    folder = app_data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        launcher = folder / "fastfetch_host.bat"
        launcher.write_text(f'@echo off\r\ncd /d "{root}"\r\n"{sys.executable}" -m fastfetch.browser.native_messaging %*\r\n',
                            encoding="utf-8")
    else:
        launcher = folder / "fastfetch_host.sh"
        launcher.write_text(f'#!/bin/sh\ncd "{root}"\nexec "{sys.executable}" -m fastfetch.browser.native_messaging "$@"\n',
                            encoding="utf-8")
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return launcher


def build_manifest(extension_ids: list[str], exe: Path) -> dict:
    for eid in extension_ids:
        if not _EXT_ID.match(eid):
            raise ValueError(f"'{eid}' is not a valid extension ID (32 letters a-p).")
    return {"name": HOST_NAME, "description": "FastFetch download manager bridge", "path": str(exe),
            "type": "stdio", "allowed_origins": [f"chrome-extension://{e}/" for e in extension_ids]}


def install(extension_ids: list[str]) -> list[Path]:
    manifest = json.dumps(build_manifest(extension_ids, host_executable()), indent=2)
    written: list[Path] = []
    if sys.platform == "win32":
        path = app_data_dir() / f"{HOST_NAME}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(manifest, encoding="utf-8")
        import winreg
        for key in REG_PATHS:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(path))
        return [path]
    for d in manifest_dirs():
        browser_root = d.parent
        if not browser_root.exists():
            continue  # browser not installed for this user
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{HOST_NAME}.json"
        path.write_text(manifest, encoding="utf-8")
        written.append(path)
    return written


def uninstall() -> None:
    if sys.platform == "win32":
        import winreg
        for key in REG_PATHS:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except OSError:
                pass
        (app_data_dir() / f"{HOST_NAME}.json").unlink(missing_ok=True)
        return
    for d in manifest_dirs():
        (d / f"{HOST_NAME}.json").unlink(missing_ok=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--extension-id", action="append", default=[])
    args = ap.parse_args(argv)
    if args.uninstall:
        uninstall()
        print("Native messaging host removed.")
        return 0
    if args.install:
        if not args.extension_id:
            ap.error("--extension-id is required")
        paths = install(args.extension_id)
        if not paths:
            print("No supported browser (Chrome, Edge, Chromium, Brave) was found for this user.")
            return 1
        for p in paths:
            print(f"Installed native messaging host manifest: {p}")
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
