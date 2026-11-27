# Running and building FastFetch on macOS

FastFetch's primary target is Windows, but it also runs on **macOS 11 (Big Sur) or later**, on both Apple Silicon and Intel Macs.

## Install and run

An internet connection is needed during installation: about 500 MB of packages are downloaded, plus Python and FFmpeg from Homebrew if they're missing.

```bash
cd ~/idm
./install.sh          # Python 3.12+, packages, FFmpeg (via Homebrew), FastFetch.app in ~/Applications
./fastfetch.sh        # or open FastFetch from Launchpad / Spotlight
./uninstall.sh        # --purge also deletes settings and history
```

`./install.sh --dev` also installs pytest and PyInstaller and runs the test suite.

## Where FastFetch keeps its data

| | Windows | macOS |
|---|---|---|
| Settings, database, logs | `%APPDATA%\FastFetch` | `~/Library/Application Support/FastFetch` |
| Default downloads | `%USERPROFILE%\Downloads\FastFetch` | `~/Downloads/FastFetch` |
| Credentials (keyring) | Windows Credential Manager | macOS Keychain |
| FFmpeg lookup | bundled, setting, `PATH` | bundled, setting, `/opt/homebrew/bin`, `/usr/local/bin`, `PATH` |

FastFetch looks in the Homebrew folders explicitly because apps launched from Finder don't inherit your shell's `PATH`.

## Browser integration (Chrome, Edge, Brave, Chromium)

1. Load `fastfetch/browser/extension` as an unpacked extension and copy its ID.
2. Register the host:
   - From source: `python -m fastfetch.browser.install_native_host --install --extension-id <ID>`
   - With the app: `/Applications/FastFetch.app/Contents/MacOS/FastFetchHost --install --extension-id <ID>`
3. The manifest is written to each installed browser's `~/Library/Application Support/<browser>/NativeMessagingHosts/com.fastfetch.native.json`.

## Build FastFetch.app

```bash
python scripts/build_macos.py --dmg
```

This produces:
- `dist/FastFetch.app`, ad-hoc signed and built for your Mac's CPU (arm64 or x86_64);
- `dist/FastFetch Browser Extension/`;
- `dist/FastFetch-1.0.0-macos-<arch>.dmg` (with `--dmg`).

To bundle FFmpeg, pass `--ffmpeg-dir` pointing at a folder with **static** `ffmpeg` and `ffprobe` binaries, for example from evermeet.cx or osxexperts.net. Homebrew's ffmpeg depends on other Homebrew libraries, so it only works on Macs that also have Homebrew's ffmpeg installed.

**Distributing to other Macs** needs an Apple Developer ID:

```bash
python scripts/build_macos.py --dmg --sign "Developer ID Application: Your Name (TEAMID)"
xcrun notarytool submit dist/FastFetch-1.0.0-macos-arm64.dmg --keychain-profile <profile> --wait
xcrun stapler staple dist/FastFetch-1.0.0-macos-arm64.dmg
```

Build once on Apple Silicon and once on Intel if you need both, or use a universal2 Python with `target_arch='universal2'`, which needs every dependency to ship universal wheels.

## Differences from Windows

- "Show in folder" uses Finder (`open -R`).
- The tray icon appears in the menu bar.
- Closing the window quits the app. Running downloads resume on the next start, as on Windows.
- NTFS sparse preallocation doesn't apply. APFS creates sparse files on its own, so large preallocations are instant there too.
- An unsigned or ad-hoc-signed app copied to another Mac is blocked by Gatekeeper. Right-click the app, choose **Open**, then confirm, or run `xattr -dr com.apple.quarantine /Applications/FastFetch.app`.
