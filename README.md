# FastFetch

**Download Faster. Download Smarter.**

FastFetch is a download manager written in Python, for Windows and macOS. Paste a URL and it works out what the link is, shows the download options, and saves the file to the folder you choose:

- **Ordinary files** (ZIP, ISO, EXE, PDF, MP4, and so on) are downloaded over HTTP/HTTPS by **FastCore**. When the server supports byte ranges, FastCore uses several connections at once, and the downloaded bytes are identical to the original.
- **Media pages** (YouTube, Vimeo, Instagram Reels and other sites that the installed yt-dlp extractor supports) are handled by **MediaCore**. You can choose the quality, download audio only, and optionally convert the result with **FormatForge**.

| Component | Role |
|---|---|
| FastCore | HTTP/HTTPS engine: redirects, range probing, validated `206` responses, single-stream fallback, retries |
| SmartSplit | Splits a file into non-overlapping byte ranges, schedules workers, and re-splits the remaining work when a connection goes idle |
| HyperCache | SQLite-backed state: pause and resume, crash recovery, remote-file identity checks (ETag / Last-Modified / size) |
| MediaCore | yt-dlp integration: format discovery, quality selection, subtitles, error mapping, compatibility registry |
| FormatForge | FFmpeg/FFprobe: inspection, stream merging, and optional conversion that always keeps the original file |

> **Free and open source (MIT License).** Anyone may use, modify and share FastFetch, including end users and redistributors. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
>
> **Authorized use only.** FastFetch downloads only content you are allowed to access. It never bypasses DRM, paywalls, private-account restrictions, CAPTCHAs or other access controls. Support for a website is never assumed: it depends on the installed extractor and is reported as *tested* only after a recorded test (see `scripts/compat_check.py`).

## Requirements

- Windows 10 or 11 (64-bit), or macOS 11 or later (Apple Silicon or Intel). Linux works for development.
- **An internet connection during installation.** The installer downloads about 500 MB of Python packages (mostly the Qt interface library), plus Python and FFmpeg if they're missing. Behind a proxy, set `HTTPS_PROXY` first.
- Python **3.12 or later** (the installer can install it for you)
- FFmpeg (optional; needed to merge high-quality media streams and for conversion): `winget install Gyan.FFmpeg` on Windows, `brew install ffmpeg` on macOS

macOS specifics (data folders, Keychain, Finder, Gatekeeper, building `FastFetch.app`) are covered in [docs/BUILD_MACOS.md](docs/BUILD_MACOS.md).

## Install, run and uninstall

The installer checks for and installs everything FastFetch needs: Python 3.12+, the Python packages in a private `.venv` folder, and FFmpeg. It also adds a launcher. It asks before installing anything system-wide and is safe to run again.

| | macOS / Linux | Windows |
|---|---|---|
| Install | `./install.sh` | `install.cmd` |
| Start | `./fastfetch.sh` (or **FastFetch** in Launchpad/Spotlight, or `fastfetch` in Terminal) | `fastfetch.cmd` (or the **FastFetch** Start menu/desktop shortcut) |
| Uninstall | `./uninstall.sh` | `uninstall.cmd` |

The app runs in the background: the terminal prompt comes back straight away, and closing the terminal doesn't stop downloads. Use the **Exit** button to close the app and end its process. On macOS and Linux, `./fastfetch.sh --foreground` keeps it attached to the terminal for debugging; otherwise its terminal output goes to `logs/launcher.log` in the FastFetch data folder. `cli` commands always run in the foreground.

Installer options:
- `--dev` / `-Dev`: also install test and build tools, and run the tests.
- `--no-ffmpeg` / `-NoFFmpeg`: skip FFmpeg.
- `--extension-id ID` / `-ExtensionId ID`: register the browser extension.
- `-y` / `-Yes`: don't ask before installing.
- `--dry-run`: show what would happen (macOS/Linux only).

Uninstall options:
- `--purge` / `-Purge`: also delete your settings, history, logs and saved sign-ins.

Uninstalling never deletes downloaded files, and leaves Python and FFmpeg installed.

On macOS, Homebrew is used to install Python and FFmpeg. If Homebrew is missing, the installer explains how to get it. On Windows, winget is used.

Run `./fastfetch.sh cli diagnostics` (or `fastfetch.cmd cli diagnostics`) to check that every component is present.

## Using the app

The window has three rows (the **Exit** button at the top right closes FastFetch and ends its process):

1. **Link bar:** paste a link and press **Enter** or **Download**. **Options…** lets you choose the file name, folder, connections, checksum or schedule first. For video sites it lets you pick the quality, audio only, subtitles, or a conversion. **⚙** opens Settings. **⋯** holds *Add multiple links*, *Pause all / Resume all*, Diagnostics, Export logs, the theme switch, and About.
2. **Filter:** show All, Active, Completed, Paused, Failed or a category, and search.
3. **Download list:** name, size, progress, speed, time left and status. Right-click the column headers to show *Downloaded*, *Category* or *Date added*.

Everything for one download is on its **right-click menu**:
- Open, Start/Resume, Pause, Retry, Show in folder.
- **Make a copy for WhatsApp, Telegram and Signal** (finished videos): an MP4 of at most 720p and about 60 MB that these apps play directly. A WhatsApp Status can be up to 90 seconds long.
- **Details** → General / Connections (live segment map) / Log.
- **More** → Rename, Priority, Move up/down, Speed limit, Schedule, Copy link, Convert a copy.
- Cancel, Delete.

Double-clicking a row opens a finished file, or shows the details of an unfinished one. Shortcuts:
- **Ctrl/⌘+I**: details.
- **Ctrl/⌘+↑/↓**: move in the queue.
- **Ctrl/⌘+P** / **Ctrl/⌘+R**: pause / resume.
- **Del**: delete.
- **Ctrl/⌘+N**: add multiple links.
- **Ctrl/⌘+Q**: exit.

Downloads that are still running when you quit resume the next time the app starts. A summary of active and queued downloads, overall speed and free disk space is shown at the bottom right.

## Command line

```text
# Windows: use fastfetch.cmd instead of ./fastfetch.sh
./fastfetch.sh cli download URL [URL ...] [-o DIR] [-c 8] [--sha256 HEX] [--limit KBPS]
                                     [--quality 720|audio] [--audio-only] [--convert mp3]
./fastfetch.sh cli analyze URL
./fastfetch.sh cli list [--status completed] [--search text]
./fastfetch.sh cli run                 # process the saved queue
./fastfetch.sh cli convert FILE mp3
./fastfetch.sh cli diagnostics [--json]
./fastfetch.sh --add URL                    # hand a link to the running app
```

## Browser integration (Chrome and Edge)

1. Open `chrome://extensions` (or `edge://extensions`), turn on **Developer mode**, click **Load unpacked**, and select the `extension` folder (`fastfetch/browser/extension` in a source checkout). Copy the extension ID that appears.
2. Register the native host:
   - With the Windows app: `FastFetchHost.exe --install --extension-id <ID>`
   - With the macOS app: `/Applications/FastFetch.app/Contents/MacOS/FastFetchHost --install --extension-id <ID>`
   - From source: `python -m fastfetch.browser.install_native_host --install --extension-id <ID>`
3. To use it, right-click a link or video and choose **Download with FastFetch**. You can also capture browser downloads of chosen file types from the extension popup. Every hand-off shows a notification, and if FastFetch isn't available the browser downloads the file itself.

The extension sends only the URL and the referring page. It does not send cookies or passwords.

## Tests

```powershell
python -m pytest -q
```

The suite has 189 tests. They run against a local test server (`testserver/`) that supports byte ranges and can inject faults: wrong `Content-Range`, ignored ranges, dropped connections, 429/503 responses with `Retry-After`, throttling, chunked bodies and redirects. The media tests use FFmpeg-generated clips and a fake extractor, so they never touch real websites or private content. The GUI test runs offscreen and is skipped when PySide6 isn't installed.

## Benchmarks

```powershell
python -m benchmarks.run_benchmark --size-mb 64 --per-conn-rate 4 --repeat 3
```

This compares 1, 4, 8 and 16 connections, plus SmartSplit, using the same file, server and procedure each time. For each run it records time, average and peak speed, CPU, memory, number of HTTP requests, recovery time after a pause at 50%, and an integrity check. FastFetch doesn't claim a fixed speed-up: results depend on the server, the network, connection limits, the disk and the file size. More connections are not always faster.

## Build the app

- Windows, `FastFetch.exe` (see [docs/BUILD_WINDOWS.md](docs/BUILD_WINDOWS.md)): `python scripts\build_windows.py --ffmpeg-dir C:\ffmpeg\bin --zip`
- macOS, `FastFetch.app` and a `.dmg` (see [docs/BUILD_MACOS.md](docs/BUILD_MACOS.md)): `python scripts/build_macos.py --dmg`

## Responsible use

FastFetch is meant for content you own or are allowed to download. The first time you start it, it shows a short notice that you need to accept. The full terms are in [RESPONSIBLE_USE.md](RESPONSIBLE_USE.md). In short:
- respect copyright and each site's terms;
- never try to bypass DRM, paywalls, private accounts or other protections (FastFetch won't);
- keep connections reasonable;
- use sign-in cookies only for your own authorized accounts.

## License

FastFetch is released under the [MIT License](LICENSE): free to use, copy, modify, merge, publish, distribute, sublicense and sell, with no warranty. It relies on other open-source projects with their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). If you redistribute a packaged build that **bundles** FFmpeg, read the FFmpeg note in that file first.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): design, data flow, invariants, extractor updates
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md): common errors and what to do
- [docs/BUILD_WINDOWS.md](docs/BUILD_WINDOWS.md): Windows packaging and installation
- [docs/BUILD_MACOS.md](docs/BUILD_MACOS.md): running and packaging on macOS
- [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md): acceptance checks before a release
- [docs/PHASE_REPORT.md](docs/PHASE_REPORT.md): what was built in each phase, how it was validated, and known limitations

## Project layout

```text
fastfetch/
  main.py  cli.py
  config/settings.py
  core/        fastcore.py smartsplit.py hypercache.py download_manager.py scheduler.py
               bandwidth_manager.py retry_manager.py resume_manager.py integrity_manager.py
               connection_pool.py categories.py errors.py runtime.py
  network/     http_client.py range_requests.py headers.py proxy.py
  database/    database.py models.py migrations/001_initial.sql
  media/       mediacore.py extractor_manager.py compatibility_registry.py formatforge.py
               ffmpeg_manager.py metadata.py
  gui/         app.py main_window.py bridge.py download_table.py download_details.py
               download_dialog.py media_options_dialog.py settings_dialog.py theme.py widgets/
  browser/     ipc.py native_messaging.py install_native_host.py host_entry.py extension/
  utils/       logger.py file_utils.py speed_calculator.py validators.py credentials.py diagnostics.py
testserver/    local HTTP test server
tests/         pytest suite
benchmarks/    run_benchmark.py
scripts/       install.ps1 uninstall.ps1 build_windows.py build_macos.py compat_check.py entitlements.plist
install.sh / install.cmd      installer (prerequisites, environment, launchers)
uninstall.sh / uninstall.cmd  uninstaller
fastfetch.sh / fastfetch.cmd  launchers
FastFetch.spec PyInstaller configuration
```
