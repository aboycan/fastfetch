# Troubleshooting

Start with **More → Diagnostics** in the app, or `python -m fastfetch.cli diagnostics` on the command line. Both list missing components and how to install them. **More → Export logs** creates a zip of the logs and the diagnostics report. Credentials are redacted from that zip, so it is safe to share.

Logs are stored in `%APPDATA%\FastFetch\logs\fastfetch.log` on Windows and `~/Library/Application Support/FastFetch/logs/fastfetch.log` on macOS. They rotate at 5 MB × 5 files.

| Symptom | Cause and fix |
|---|---|
| "Server does not support resuming or multiple connections" | The server ignores byte ranges, so FastFetch uses a single connection. If the connection drops, the download restarts from the beginning. This is expected for some servers. |
| "Range requests unreliable … falling back" | The server returned the wrong bytes for a range request. FastFetch switched to one connection so the file isn't corrupted. Nothing to fix. |
| "Cannot resume: size/ETag/Last-Modified changed" | The file on the server changed while the download was paused. FastFetch restarted it so parts of different versions are never mixed. |
| "Server is throttling; reducing to N connection(s)" | The server answered 429 or 503. FastFetch backed off and lowered the connection count. If it happens often, lower **Settings → Connections → Maximum connections per server**. |
| HTTP 401 / 403 | The link needs a sign-in, or has expired (signed links often expire). Get a fresh link from the website. |
| HTTP 404 / 410 | The file isn't on the server any more. Check the link. |
| "Not enough disk space" / "The disk is full" | Free some space or choose another folder, then **Resume**. Partial data is kept. |
| "SHA-256 checksum does not match" | The file is different from what the publisher listed. It was not marked complete. Check that the checksum is for this exact file, then **Retry**. |
| "Blocked a redirect from a public site into your local network" | A safety check. Turn off **Settings → Network → Block redirects…** only if you trust the site. |
| "This website or link is not supported" | No dedicated extractor matched the link. If it's a direct file link, choose **Download as a normal file**. |
| "This content requires you to sign in" / "Session expired" | If you're allowed to access it, turn on **Settings → Media → Allow browser cookies**, pick your browser, sign in to the site in that browser, and retry. FastFetch never bypasses sign-in. |
| "DRM-protected" / "private" / "members-only" / "region" | FastFetch can't download this content and won't try to work around the restriction. |
| A media site that used to work now fails | Websites change often. Update the extractor (see ARCHITECTURE.md, "Extractor updates"). |
| "FFmpeg was not found" | Install it (`winget install Gyan.FFmpeg`) or set the path under **Settings → Media**. Without FFmpeg, high qualities that need separate audio and video streams merged can't be downloaded, and conversion is unavailable. |
| "This FFmpeg build does not include the … encoder" | Install a full FFmpeg build (for example the gyan.dev "full" build). |
| Conversion failed | The original download is always kept. The error dialog shows FFmpeg's last output lines. |
| Browser: "FastFetch is not reachable" | Run `FastFetchHost.exe --install --extension-id <ID>`, using the ID shown on `chrome://extensions`. Run it again whenever the extension ID changes (for example after reloading from a different folder). |
| Browser links open the window but don't start | This is intentional. Links from the browser always show the options dialog, so nothing downloads without your confirmation. |
| Downloads start again after a restart | That's resume-on-startup. Turn it off in **Settings → General**. |
| macOS: "FastFetch can't be opened because Apple cannot check it" | The app isn't notarized. Right-click it, choose **Open**, then confirm, or run `xattr -dr com.apple.quarantine /Applications/FastFetch.app`. |
| macOS: "FFmpeg was not found" even though it's installed | Apps opened from Finder don't see your shell `PATH`. FastFetch checks `/opt/homebrew/bin` and `/usr/local/bin`; for other locations, set the path under **Settings → Media**. |
| The app won't start | Run `FastFetch.exe cli diagnostics` from a terminal, or `python main.py` from source, to see the error. The database is `%APPDATA%\FastFetch\fastfetch.db`. If it's corrupted, rename it and restart (your download history will be lost). |
