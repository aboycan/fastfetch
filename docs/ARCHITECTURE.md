# FastFetch architecture

## Layers

```text
 GUI (PySide6, Qt thread)                 Browser extension ──► FastFetchHost.exe (native messaging)
   MainWindow, dialogs, table model                                     │ local IPC (127.0.0.1 + token)
        │  EngineBridge (Qt signals, futures)                           ▼
        ▼                                                    IPCServer (engine loop)
 ManagerRuntime ── asyncio loop on a background thread ─────────────────┘
        │
 DownloadManager ── queue, priorities, categories, duplicates, Scheduler, auto-retry
   ├─ FastCoreJob (per download) ── SmartSplit plan ── HttpClient ── Transport (httpx | stdlib)
   │      └─ BandwidthManager (global + per-download token buckets), HostConnectionLimiter
   ├─ MediaJob (per download) ── ExtractorManager (yt-dlp, worker thread)
   ├─ FormatForge ── FFmpegManager (ffmpeg / ffprobe subprocesses)
   └─ HyperCache ── Database (SQLite, WAL, migrations) + CredentialStore (OS keyring)
```

The GUI never touches the network or the disk directly; everything runs on the engine loop. Engine events reach the GUI as queued Qt signals. Progress is sampled on a 250 ms timer instead of being signalled for every chunk, so a fast download can't flood the UI.

## Download lifecycle (FastCore)

1. **Validate and normalize** the URL. Only `http`/`https` is accepted, and IDNA host names are normalized.
2. **Probe** with `GET Range: bytes=0-0` (not `HEAD`, which many servers handle differently). A `206` with a valid `Content-Range` proves range support and gives the total size. A `200` means no ranges. Redirects are followed by `HttpClient` itself:
   - `Authorization`/`Cookie` headers are dropped when a redirect leaves the original origin.
   - A redirect from a public host into a private or loopback network is blocked.
3. **Identity check before resuming.** Stored size, ETag and Last-Modified are compared with the new probe. Any mismatch, or a validator the server no longer sends, discards the partial data, so segments from two different versions of a file are never combined.
4. **Disk-space check**, then preallocate `<name>.<id>.ffpart`. On NTFS the file is marked sparse, so preallocating is instant.
5. **SmartSplit workers.** Each worker claims a segment and requests `Range: bytes=pos-end` with `If-Range`. Every response is validated: status `206`, the exact start, an end no later than requested, the same total, and a `Content-Length` that matches. Data is written in place at its offset.
   - When a worker has nothing left to claim, it **splits the active segment with the most bytes remaining** in half. The original worker sees the new end on its next chunk.
   - The end is re-checked after every `await`, so a split that happens while a worker waits on the speed limiter can never cause a write past its new end. A test pins this down.
6. **Failures.**
   - Network errors and `5xx`/`429` responses retry with exponential backoff and jitter. `Retry-After` is honored as a minimum delay.
   - `429`/`503` also halve the connection limit (adaptive connections, with a 0.5 s cooldown between reductions).
   - A `200` reply to a range request, or a malformed `Content-Range`, switches to a **single-stream fallback** that restarts from byte 0.
   - A wrong total size or a `416` is treated as a **remote change**, and the download restarts (up to two times).
7. **Checkpoint** every second: flush and `fsync` the temp file, then save the segment map to SQLite. A segment's progress is counted only after its bytes are written, so a crash can lose a little progress but never corrupt data.
8. **Finalize.** The download is marked complete only after these checks pass:
   - the segment map covers exactly `[0, total)` with no gaps or overlaps;
   - the file size equals the expected size;
   - the SHA-256 is computed and, if the user supplied a checksum, matches it.
   
   After that, the temp file is atomically renamed (`os.replace`) to its final name. A name conflict produces `name (1).ext`, unless overwriting is configured. Server-supplied file names are sanitized (reserved Windows names, illegal characters, directory components) and confined to the destination folder.

## Media lifecycle (MediaCore)

- **Routing:** a URL goes to MediaCore only if yt-dlp has a dedicated (non-generic) extractor for it and the path isn't a direct file link such as `.mp4` or `.zip`. Everything else goes to FastCore.
- **Analysis** runs `extract_info(download=False)` on a worker thread. The result is turned into `MediaInfo`:
  - DRM formats (`has_drm`) and storyboards are dropped.
  - Quality options are generated only for resolutions that exist. Resolution means the short side, so a vertical 1080×1920 Short counts as 1080p.
  - Size estimates are labeled as estimates.
- **Download** uses yt-dlp's own mechanism (fragments, signatures, merging through FFmpeg), with these settings:
  - `allow_unplayable_formats=False` is always set.
  - Quality caps use yt-dlp's documented `format_sort` key `res:<h>`.
  - Pause cancels the run through the progress hook. yt-dlp resumes its own `.part` files on the next start.
- **Errors:** yt-dlp messages are mapped to actionable categories (unsupported, sign-in required, private, DRM, region, members-only, unavailable, rate-limited). A failed extraction is never recorded as completed.
- **Compatibility registry:** every platform is a *candidate*. A platform becomes *tested* only when `scripts/compat_check.py` succeeds against an authorized URL, and the result is tied to the exact extractor version installed.

### Extractor updates (controlled)

1. Change the `yt-dlp` lower bound in `requirements.txt`, then `pip install -r requirements.txt`.
2. Run `python -m pytest tests/test_mediacore.py`.
3. Run `python scripts/compat_check.py my_authorized_urls.txt --download` to record compatibility for the new version.
4. Freeze `requirements.lock` and rebuild.

## Persistence

`downloads` stores one row per download: URLs, paths, status, priority, queue order, sizes, the JSON transfer state (segments and validators), non-sensitive headers, checksums, retry counts and errors, media options and info, extractor version, schedule, and timestamps. `download_events` keeps the last 500 diagnostic events per download.

Migrations are ordered `NNN_*.sql` files, applied in a transaction and recorded in `schema_version`.

**Secrets:** `Authorization`, `Cookie` and similar headers are split off before anything is stored. They go to the OS credential store through `keyring` (Windows Credential Manager), or are kept in memory only if no keyring is available. They are never written to the database or logs. A test checks the raw database bytes for this.

## Concurrency model

- One asyncio loop runs all downloads. The stdlib transport runs blocking socket reads on a dedicated 128-thread pool, so 3 downloads × 16 connections can't starve the loop's default executor.
- yt-dlp runs on a worker thread. Its callbacks are marshalled back to the loop with `call_soon_threadsafe`.
- While a download is running, the manager and the task share one `DownloadRecord`. That way, a rename or priority change made mid-download isn't overwritten by the next checkpoint.

## Security notes

- Only `http`/`https` URLs are accepted, from the UI, CLI, IPC and browser.
- Redirects from a public host into the local network are blocked by default (configurable).
- File names are sanitized and paths are confined to the destination folder.
- TLS is verified by default.
- Logs are redacted: `Authorization`, `Cookie`, token/signature query parameters and `user:password@` are replaced with `[REDACTED]` before reaching any log handler or exported zip.
- The IPC socket binds to loopback only, and every message must carry a random token stored in the user's profile.
- The native host accepts only a `download` message containing an http(s) URL. Any other fields are dropped.
