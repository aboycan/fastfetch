# Phase report

Validation environment for this build: Linux, Python 3.13, FFmpeg 6.1.1, pytest 9.1, without network access. PySide6, httpx, yt-dlp and keyring could **not** be installed there, so:

- The engine was tested on the built-in standard-library HTTP transport. The httpx transport is selected automatically when httpx is installed, and the transport tests are parametrized so they also run against httpx on such a machine.
- The GUI was compile-checked and exercised against stand-in Qt classes, which catches errors in FastFetch's own logic but not Qt API misuse. The real offscreen test (`tests/test_gui.py`) runs as soon as PySide6 is installed.
- MediaCore was tested with an in-repo fake of the yt-dlp API surface, plus real FFmpeg.
- Nothing was run on Windows. The release checklist covers that.

Result: **186 passed, 1 skipped (GUI: PySide6 not installed)** — `python -m pytest -q`.

## Phase 1 — Foundation
**Files:** `fastfetch/config/settings.py`, `utils/{logger,validators,file_utils,speed_calculator}.py`, `network/{http_client,headers,proxy}.py`, `core/errors.py`, `requirements*.txt`, `pyproject.toml`.
**Built:**
- Settings with validation, stored in `%APPDATA%`.
- Rotating logs with credential redaction and log export.
- URL normalization, and detection of local/private hosts.
- Windows-safe filename sanitization, path confinement, disk-space checks, atomic finalization, NTFS sparse files.
- An async HTTP client with httpx and stdlib transports. Redirect handling strips credentials across origins and blocks public-to-private redirects.

**Tests:** `test_utils.py` (35).

## Phase 2 — FastCore
**Files:** `core/fastcore.py`, `network/range_requests.py`, `testserver/server.py`.
**Built:**
- Range probe, strict `206`/`Content-Range`/`Content-Length` validation, `If-Range`.
- Concurrent segment workers, single-stream fallback, chunked/unknown-size downloads.
- Filename detection from `Content-Disposition` (RFC 6266/5987) and from the URL.
- Conflict renaming, SHA-256 and size verification.

**Tests:** `test_fastcore.py` (30). These cover 1/2/4/8/16 connections producing byte-identical output, a 128 MB file, ignored or wrong ranges, inconsistent totals, interruptions, Unicode names, path traversal, redirects, 404, checksum mismatch, disk full, and the bandwidth cap.

## Phase 3 — SmartSplit
**Files:** `core/smartsplit.py`.
**Built:**
- An exact-partition planner with a minimum segment size.
- Claim and release of segments, and "halve the largest remaining segment" splitting.
- Validation on every restore and before completion.

**Tests:** `test_smartsplit.py` (10), including a 500-step random split storm, plus the engine test showing idle workers split a large segment. **Bug found and fixed:** a worker could write past a segment's new end if the segment was split while that worker was waiting on the speed limiter.

**Benchmark** (`python -m benchmarks.run_benchmark --size-mb 64 --per-conn-rate 4 --repeat 3`, medians, test server in a separate process, each connection capped at 4 MB/s):

| Scenario | Time s | Avg MB/s | Requests | Integrity |
|---|---|---|---|---|
| 1 connection | 16.25 | 3.94 | 2 | ok |
| 4 connections | 4.51 | 14.19 | 5 | ok |
| 8 connections | 3.28 | 19.51 | 9 | ok |
| 16 connections | 3.00 | 21.35 | 17 | ok |
| 8 + SmartSplit | 2.91 | 22.00 | 9 | ok |
| 16 + SmartSplit | 3.13 | 20.47 | 27 | ok |
| Pause at 50% + resume (8 + SmartSplit) | 3.45 | 18.53 | 19 | ok (recovery 0.5 s) |

Above 8 connections the single-process Python test server becomes the bottleneck, so 16 connections add little. This is the "more connections is not always faster" effect, and it will look different against real servers.

## Phase 4 — HyperCache
**Files:** `core/hypercache.py`, `core/resume_manager.py`, `database/{database,models}.py`, `database/migrations/001_initial.sql`.
**Built:**
- SQLite (WAL) with ordered migrations, and checkpoints of segment maps and validators.
- Recovery after a crash.
- Identity checks using ETag, Last-Modified and size.
- Cleanup of old and orphaned temp files.

**Tests:**
- `test_resume.py` (15): pause and resume with and without range support, size and ETag change detection, a missing temp file, and **recovery after SIGKILL of a real process**.
- `test_database.py` (5).

## Phase 5 — Download management
**Files:** `core/{download_manager,scheduler,categories,bandwidth_manager,connection_pool,retry_manager,runtime}.py`, `utils/credentials.py`.
**Built:**
- Queue with priorities, ordering and a maximum number of simultaneous downloads.
- Start, pause, resume, cancel, retry, delete (optionally with the file), rename before or after completion.
- Duplicate detection; 9 auto-categories with a folder per category.
- Scheduled start and pause, plus automatic re-queue with backoff.
- Global and per-download token buckets, and a per-host connection cap.
- Sensitive headers kept in the OS keyring, never in the database.
- An engine thread runtime for the GUI.

**Tests:** `test_download_manager.py` (20). `test_retry.py` (9) covers backoff, `Retry-After`, 429/503/500 handling, and adaptive connection reduction. **Bug found and fixed:** on shutdown, the queue pump restarted downloads that were being stopped.

## Phase 6 — Desktop GUI
**Files:** `gui/{app,main_window,bridge,download_table,download_details,download_dialog,media_options_dialog,settings_dialog,theme}.py`, `gui/widgets/visuals.py`, `gui/resources/`.
**Built:**
- A Windows 11-style dark/light UI: URL bar (Paste, Analyze, Download, Options, destination), dashboard cards, a live speed graph, and a sidebar with views and categories.
- A sortable, filterable table with progress bars.
- A details panel: general information, server response, a live segment map with per-connection speeds, and the event log.
- Context menus, settings tabs, a media options dialog, and a batch-add dialog.
- Tray notifications, a diagnostics dialog, and log export.

**Validation:**
- Compile-checked, and driven through its main paths against stand-in Qt classes.
- `tests/test_gui.py` runs a real offscreen download test when PySide6 is present.
- The dashboard cards live in `main_window.py` and `widgets/visuals.py` rather than in a separate `dashboard.py`.

## Phase 7 — MediaCore
**Files:** `media/{mediacore,extractor_manager,metadata,compatibility_registry}.py`.
**Built:**
- Extractor routing, analysis that offers only qualities that exist (and drops DRM formats), estimates labeled as estimates, subtitles, and a playlist warning.
- Downloads through yt-dlp's own mechanism.
- Error mapping (unsupported, sign-in, private, DRM, region, members-only, rate-limited).
- Version reporting, and a compatibility registry tied to the extractor version, plus `scripts/compat_check.py`.

**Tests:** `test_mediacore.py` (17). These run against a fake yt-dlp and real FFmpeg-generated media.

## Phase 8 — FormatForge
**Files:** `media/{formatforge,ffmpeg_manager}.py`.
**Built:**
- FFmpeg/FFprobe discovery (bundled, configured path, or `PATH`) with version reporting.
- Conversion to all 9 video containers and 8 audio formats. Streams are copied when the target can hold them; the needed encoder is checked first; output is written to a temp file, verified with ffprobe, then renamed; the original is never modified.
- Merging of separate video and audio streams, re-encoding the audio when the target container doesn't support it.

**Tests:** `test_formatforge.py` (24), with real FFmpeg.

## Phase 9 — Browser integration
**Files:** `browser/{ipc,native_messaging,install_native_host,host_entry}.py`, `browser/extension/` (Manifest V3).
**Built:**
- Context-menu actions for links, media and pages.
- Opt-in capture of browser downloads by file extension, falling back to the browser if FastFetch is unavailable.
- A notification on every hand-off.
- A native host that validates input, then forwards over token-authenticated loopback IPC or launches the app.
- Per-user registration for Chrome, Edge and Chromium.

**Tests:** `test_browser_integration.py` (18), including Node syntax checks of the extension scripts.

## Phase 10 — Security and quality
Covered across the phases above:
- Credential redaction, checked by tests on the log file and the exported zip.
- No secrets in the database, checked by a test on the raw file bytes.
- SSRF redirect blocking, path confinement, filename sanitization, TLS verification, and IPC token checks.
- SHA-256 and size verification, atomic finalization, disk-space and disk-full handling.

## Phase 11 — Packaging
**Files:** `FastFetch.spec` (two executables: windowed `FastFetch.exe` and console `FastFetchHost.exe`), `scripts/build_windows.py`, `docs/BUILD_WINDOWS.md`, `docs/RELEASE_CHECKLIST.md`.
**Not done here:** the executable was not built, because PyInstaller and Windows weren't available. Build it on Windows with `python scripts\build_windows.py --zip`, then work through the release checklist.

## macOS support (added after the initial phases)
**Files:** `scripts/build_macos.py`, `scripts/entitlements.plist`, `docs/BUILD_MACOS.md`, `gui/resources/fastfetch.icns`, plus platform branches in `browser/install_native_host.py`, `browser/native_messaging.py`, `media/ffmpeg_manager.py`, `gui/main_window.py`, `gui/theme.py`, `config/settings.py` and `FastFetch.spec` (a `BUNDLE` step that produces `FastFetch.app`).
**Built:**
- Native-host manifests in each browser's `~/Library/Application Support/.../NativeMessagingHosts` folder, with a shell launcher when running from source.
- "Reveal in Finder".
- FFmpeg lookup in the Homebrew and MacPorts folders.
- A platform font and size, and a platform User-Agent.
- An `.app` bundle with ad-hoc or Developer ID signing, notarization entitlements, and a `.dmg`.

**Tests:** 2 more in `test_browser_integration.py` (189 in total). They cover manifest locations, writing manifests only for installed browsers, the executable launcher, and uninstall.
**Not done here:** nothing was run on a Mac, and the `.app` was not built.

## Known limitations

- **Not yet verified:** Windows-specific behavior (NTFS sparse preallocation, `os.startfile` and `explorer /select`, registry registration) and the real PySide6, httpx and keyring integrations. Run the checklist before release.
- **Website support:** no website is marked "tested". Record that with `scripts/compat_check.py` against URLs you're authorized to use.
- **Media pause/resume** relies on yt-dlp's own `.part` resume. Changing the speed limit of a media download takes effect only on its next start.
- **Proxies:** a SOCKS proxy needs the httpx transport (`pip install httpx[socks]`). The stdlib transport supports HTTP proxies only.
- **Benchmarks** use a local Python server. Measure against your real servers before quoting numbers.
