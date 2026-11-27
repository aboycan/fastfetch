# Release checklist

Run these on a **clean Windows 10 and Windows 11 x64 machine or VM**: no Python installed, no previous FastFetch data. Tick each item only after doing it.

## Build

- [ ] `python -m pytest -q` passes on the build machine, with PySide6, httpx and yt-dlp installed. The GUI test runs instead of being skipped.
- [ ] `requirements.lock` is committed for this build.
- [ ] `python scripts\build_windows.py --ffmpeg-dir … --zip` succeeds.
- [ ] Both executables are code-signed (for a public release).

## Clean-machine acceptance

- [ ] `FastFetch.exe` launches. **More → Diagnostics** shows PySide6, httpx, yt-dlp and ffmpeg/ffprobe versions with nothing missing.
- [ ] Add a normal HTTPS file (for example a Linux ISO with a published SHA-256), entering the checksum. It completes, and the SHA-256 shown matches.
- [ ] The details panel shows range support, 8 connections, and a live segment map during the download.
- [ ] Pause at about 30% and resume: only the missing part is fetched (watch Downloaded), and the final hash matches.
- [ ] Start a large download, then end the process in Task Manager. Restart: the download recovers and completes with the correct hash.
- [ ] Pause, replace the file on a test server you control, then resume: the log shows "Cannot resume … changed" and the new file downloads correctly.
- [ ] A server without range support (for example `python -m testserver` with `?norange=1`) uses a single connection and completes.
- [ ] Queue 5 downloads with simultaneous downloads set to 3: three run, two wait. Changing priority reorders them. History survives a restart.
- [ ] Speed limit: a global 1 MB/s cap holds over 30 s, as shown on the dashboard graph.
- [ ] Media: analyze an **authorized** test video. Only the qualities that exist are listed, and estimates are labeled. Downloading at 720p produces a playable file with audio and video merged.
- [ ] Audio only with **Convert to MP3**: the MP3 plays and the original audio file is still present.
- [ ] Analyzing an unsupported site URL gives a clear error and offers a normal file download.
- [ ] A sign-in-required link gives "requires you to sign in" and is not marked completed.
- [ ] `scripts\compat_check.py` has been run for every platform you advertise, with the shipped yt-dlp version. Advertise nothing else.
- [ ] Browser: load the extension, run `FastFetchHost.exe --install --extension-id …`. Right-click a link, choose **Download with FastFetch**, and confirm the notification and the dialog in the app.
- [ ] Export logs, then search the zip for any test password, cookie or token you used: none are present.
- [ ] Switch between the light and dark themes. Check the empty, loading, error and completed states visually.
- [ ] macOS (if shipping): `python scripts/build_macos.py --dmg --sign …`, notarize and staple, then on a second Mac open the `.dmg`, drag to Applications, launch without Gatekeeper errors, repeat the download, pause and resume, and media checks above, and register the host with `Contents/MacOS/FastFetchHost --install`.
- [ ] Uninstall per BUILD_WINDOWS.md leaves no registry keys under `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.fastfetch.native`.
