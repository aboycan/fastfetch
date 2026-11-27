"""Record website compatibility for the installed extractor version.

Support for a website is only ever reported as "tested" after this script
succeeded against a URL you are authorized to download, with the exact
extractor version that is installed. Run it after every yt-dlp update.

    python scripts/compat_check.py urls.txt [--download]

urls.txt lines:   <platform-key> <url>     (keys: youtube, facebook, instagram, whatnot,
                                            vimeo, dailymotion, reddit, x, tiktok, pinterest, twitch)
Use only content you own or have permission to download.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastfetch.config.settings import Settings  # noqa: E402
from fastfetch.core.errors import FastFetchError  # noqa: E402
from fastfetch.media.compatibility_registry import CANDIDATES, CompatibilityRegistry  # noqa: E402
from fastfetch.media.mediacore import MediaCore  # noqa: E402


async def check(core: MediaCore, url: str, download: bool) -> tuple[bool, str]:
    try:
        info = await core.analyze(url)
    except FastFetchError as exc:
        return False, exc.user_message()
    if not download:
        return True, f"analyzed: {len(info.formats)} formats, qualities {[o.key for o in info.quality_options()]}"
    from types import SimpleNamespace
    with tempfile.TemporaryDirectory() as d:
        rec = SimpleNamespace(normalized_url=url, media_options={"quality": "360"}, user_filename=None,
                              speed_limit=0, extractor=None, extractor_version=None)
        try:
            res = await core.create_job(rec, Path(d)).run()
        except FastFetchError as exc:
            return False, exc.user_message()
        return True, f"downloaded {res.size} bytes ({res.path.suffix})"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls_file")
    ap.add_argument("--download", action="store_true", help="also download (360p) to verify end to end")
    args = ap.parse_args()
    core = MediaCore(Settings())
    if not core.extractor_available:
        print("yt-dlp is not installed.")
        return 1
    version = core.extractor_version
    registry = CompatibilityRegistry()
    keys = {p.key for p in CANDIDATES}
    failures = 0
    for line in Path(args.urls_file).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, url = line.partition(" ")
        if key not in keys:
            print(f"? unknown platform key {key!r}")
            continue
        ok, note = asyncio.run(check(core, url.strip(), args.download))
        registry.record_result(key, version, ok, note)
        failures += not ok
        print(f"{'✓' if ok else '✗'} {key:12s} {note}")
    print(f"\nRecorded results for yt-dlp {version} in {registry.path}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
