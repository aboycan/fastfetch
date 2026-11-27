# Building FastFetch.exe on Windows

## Prerequisites

- Windows 10 or 11, 64-bit
- Python 3.12 or later, 64-bit, from python.org. Check **Add python.exe to PATH** during setup.
- Optional: FFmpeg binaries to bundle. Use a "full" build so all conversion encoders are included, for example `ffmpeg-release-full.7z` from gyan.dev, extracted to `C:\ffmpeg`.

An internet connection is needed while installing and building (packages are downloaded from PyPI).

## Steps

```powershell
cd C:\path\to\idm
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pip freeze > requirements.lock          # record exactly what you built with
python -m pytest -q                     # every test must pass
python scripts\build_windows.py --ffmpeg-dir C:\ffmpeg\bin --zip
```

The build creates:

```text
dist\FastFetch\FastFetch.exe        desktop app
dist\FastFetch\FastFetchHost.exe    browser native-messaging host
dist\FastFetch\extension\           Chrome/Edge extension (Load unpacked)
dist\FastFetch\_internal\           Python runtime, Qt, yt-dlp, bundled ffmpeg\
dist\FastFetch-1.0.0-win64.zip      (with --zip)
```

Without `--ffmpeg-dir`, FastFetch looks for FFmpeg on `PATH`, or uses the path set in Settings.

## Installing on another PC

1. Unzip `FastFetch-1.0.0-win64.zip` to a folder such as `%LOCALAPPDATA%\Programs\FastFetch`.
2. Run `FastFetch.exe`. Its settings, database and logs live in `%APPDATA%\FastFetch`.
3. Optional browser integration: load `extension\` unpacked in Chrome or Edge, then run `FastFetchHost.exe --install --extension-id <ID>`.

To uninstall, run `FastFetchHost.exe --uninstall`, delete the folder, and optionally delete `%APPDATA%\FastFetch`.

## Notes

- Windows SmartScreen may warn about an unsigned executable. To distribute publicly, sign both `.exe` files with a code-signing certificate (`signtool sign /fd SHA256 /a /tr http://timestamp.digicert.com /td SHA256 dist\FastFetch\*.exe`).
- The build is one-folder rather than one-file. It starts faster and makes it easy to update the bundled ffmpeg or yt-dlp.
- To update yt-dlp in a release, follow "Extractor updates" in ARCHITECTURE.md, then rebuild.
