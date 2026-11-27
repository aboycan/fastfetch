# Third-party software

FastFetch's own code is MIT-licensed. It uses the following independent projects, each under its own license. They are installed separately by the installer (`pip`, Homebrew or winget) unless you build the stand-alone app, which bundles them.

| Component | Used for | License |
|---|---|---|
| PySide6 / Qt 6 | Desktop interface | LGPL-3.0 (or commercial) |
| httpx, httpcore, h11, anyio, idna | HTTP networking | BSD-3-Clause / MIT |
| certifi | TLS root certificates | MPL-2.0 |
| yt-dlp | Media extraction from supported sites | Unlicense (public domain) |
| psutil | System monitoring, benchmarks | BSD-3-Clause |
| keyring (+ jaraco.*) | OS credential storage | MIT |
| FFmpeg / FFprobe | Media merging and conversion (external program) | LGPL-2.1+ or GPL-2.0+, depending on the build |
| pytest, PyInstaller (development only) | Tests, packaging | MIT; GPL-2.0 with a bootloader exception |

## Notes for people who redistribute a packaged build

- **Qt/PySide6 (LGPL):** the PyInstaller one-folder build keeps the Qt libraries as separate, replaceable files, which satisfies the LGPL's relinking requirement. Ship this notice and the LGPL text alongside the build.
- **FFmpeg:** "full" builds (for example gyan.dev full, or Homebrew's) include GPL components. If you **bundle** such an FFmpeg inside a distributed FastFetch package, you must meet the GPL for FFmpeg, which includes offering its source code. To avoid that, either don't bundle FFmpeg (let users install it, which is FastFetch's default), or bundle an LGPL-only build.
- FastFetch calls FFmpeg as a separate program and never links to it.
