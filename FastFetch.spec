# PyInstaller spec for FastFetch (one-folder build).
#
# Windows (python scripts/build_windows.py) produces dist/FastFetch/ with:
#   FastFetch.exe      - the desktop app (windowed)
#   FastFetchHost.exe  - browser Native Messaging host (console; Chrome needs stdio)
# macOS (python scripts/build_macos.py) produces dist/FastFetch.app with both
#   programs in Contents/MacOS/ (FastFetch, FastFetchHost).
#
# Optional: FASTFETCH_FFMPEG_DIR=<folder with ffmpeg + ffprobe> bundles FFmpeg.

import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(SPECPATH)
sys.path.insert(0, ROOT)
MACOS = sys.platform == "darwin"
ICON = os.path.join(ROOT, "fastfetch", "gui", "resources", "fastfetch.icns" if MACOS else "fastfetch.ico")
EXE_SUFFIX = ".exe" if sys.platform == "win32" else ""

datas = [
    (os.path.join(ROOT, "fastfetch", "database", "migrations"), "fastfetch/database/migrations"),
    (os.path.join(ROOT, "fastfetch", "gui", "resources"), "fastfetch/gui/resources"),
]
binaries = []
ffmpeg_dir = os.environ.get("FASTFETCH_FFMPEG_DIR")
if ffmpeg_dir:
    for exe in ("ffmpeg" + EXE_SUFFIX, "ffprobe" + EXE_SUFFIX):
        binaries.append((os.path.join(ffmpeg_dir, exe), "ffmpeg"))

hidden = collect_submodules("yt_dlp") + collect_submodules("keyring.backends") + ["httpx", "certifi"]

app = Analysis(
    [os.path.join(ROOT, "fastfetch", "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtQuick"],
    noarchive=False,
)
host = Analysis(
    [os.path.join(ROOT, "fastfetch", "browser", "host_entry.py")],
    pathex=[ROOT],
    excludes=["tkinter", "pytest", "PySide6", "yt_dlp", "httpx"],
)

app_pyz = PYZ(app.pure)
app_exe = EXE(app_pyz, app.scripts, [], exclude_binaries=True, name="FastFetch", console=False, icon=ICON,
              upx=False)
host_pyz = PYZ(host.pure)
host_exe = EXE(host_pyz, host.scripts, [], exclude_binaries=True, name="FastFetchHost", console=True, icon=ICON,
               upx=False)

coll = COLLECT(app_exe, app.binaries, app.datas, host_exe, host.binaries, host.datas, name="FastFetch", upx=False)

if MACOS:
    from fastfetch import __version__

    app_bundle = BUNDLE(
        coll,
        name="FastFetch.app",
        icon=ICON,
        bundle_identifier="com.fastfetch.app",
        info_plist={
            "CFBundleName": "FastFetch",
            "CFBundleDisplayName": "FastFetch",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.utilities",
        },
    )
