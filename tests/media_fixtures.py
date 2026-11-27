"""Controlled test media (generated locally with FFmpeg) and a fake yt-dlp module.

The fake implements only the yt-dlp surface FastFetch uses, so MediaCore can
be tested without network access, private content or third-party sites.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import types
from pathlib import Path

FFMPEG = shutil.which("ffmpeg")


def make_media(path: Path, *, video: bool = True, audio: bool = True, seconds: float = 1.0,
               vcodec: str = "libx264", acodec: str = "aac", size: str = "320x240") -> Path:
    args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y"]
    if video:
        args += ["-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if video:
        args += ["-c:v", vcodec, "-pix_fmt", "yuv420p"] if vcodec == "libx264" else ["-c:v", vcodec]
    if audio:
        args += ["-c:a", acodec]
    args.append(str(path))
    subprocess.run(args, check=True)
    return path


def youtube_like_info(url: str) -> dict:
    fmts = [
        {"format_id": "sb0", "ext": "mhtml", "format_note": "storyboard", "vcodec": "none", "acodec": "none"},
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129, "filesize": 1_000_000},
        {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 140, "filesize_approx": 1_100_000},
        {"format_id": "134", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 640, "height": 360,
         "tbr": 300, "filesize": 3_000_000},
        {"format_id": "136", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 1280, "height": 720,
         "tbr": 1200, "filesize": 9_000_000},
        {"format_id": "137", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 1920, "height": 1080,
         "tbr": 2500, "filesize_approx": 20_000_000},
        {"format_id": "drm1", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 3840, "height": 2160,
         "has_drm": True},
    ]
    return {"id": "abc123", "title": "Test Clip", "uploader": "FastFetch QA", "duration": 1.0,
            "thumbnail": "https://example.invalid/t.jpg", "extractor_key": "Youtube", "webpage_url": url,
            "formats": fmts, "subtitles": {"en": [{"ext": "vtt"}]}, "automatic_captions": {"fr": [{"ext": "vtt"}]}}


def short_info(url: str) -> dict:
    return {"id": "s1", "title": "Vertical Short", "extractor_key": "Youtube", "duration": 1,
            "formats": [{"format_id": "v", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 1080,
                         "height": 1920, "filesize": 5_000}]}


class _IE:
    key = "x"
    pattern = ""

    @classmethod
    def ie_key(cls):
        return cls.key

    @classmethod
    def suitable(cls, url):
        return re.match(cls.pattern, url) is not None


def build_fake_ytdlp(sample_video: Path, sample_audio: Path):
    class YoutubeIE(_IE):
        key, pattern = "Youtube", r"https?://(www\.)?(youtube\.com/(watch|shorts)|youtu\.be/)"

    class InstagramIE(_IE):
        key, pattern = "Instagram", r"https?://(www\.)?instagram\.com/(reel|p)/"

    class GenericIE(_IE):
        key, pattern = "Generic", r".*"

    class FakeYDL:
        last_opts: dict = {}
        calls: list = []

        def __init__(self, opts):
            self.opts = opts
            FakeYDL.last_opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def sanitize_info(self, info):
            return info

        def extract_info(self, url, download=False):
            FakeYDL.calls.append((url, download))
            if "unsupported" in url:
                raise Exception(f"ERROR: Unsupported URL: {url}")
            if "login" in url:
                raise Exception("ERROR: [youtube] abc: Sign in to confirm your age. Use --cookies-from-browser")
            if "drm" in url:
                raise Exception("ERROR: [youtube] abc: This video is DRM protected")
            if "private" in url:
                raise Exception("ERROR: [instagram] p: This account is private")
            if "playlist" in url:
                return {"_type": "playlist", "entries": [youtube_like_info(url), youtube_like_info(url)]}
            info = short_info(url) if "shorts" in url else youtube_like_info(url)
            if not download:
                return info
            audio_only = self.opts.get("format", "").startswith("bestaudio")
            src = sample_audio if audio_only else sample_video
            tmpl = self.opts["outtmpl"]["default"]
            ext = src.suffix.lstrip(".")
            out = Path(tmpl.replace("%(title).150B", info["title"]).replace("%(id)s", info["id"])
                       .replace("%(ext)s", ext))
            data = src.read_bytes()
            steps = 10
            for i in range(1, steps + 1):
                for h in self.opts.get("progress_hooks", []):
                    h({"status": "downloading", "downloaded_bytes": len(data) * i // steps,
                       "total_bytes": len(data), "speed": 1e6, "eta": steps - i})
                if "slow" in url:
                    time.sleep(0.1)
            out.write_bytes(data)
            for h in self.opts.get("progress_hooks", []):
                h({"status": "finished", "total_bytes": len(data), "filename": str(out)})
            info["requested_downloads"] = [{"filepath": str(out)}]
            return info

    mod = types.SimpleNamespace(
        YoutubeDL=FakeYDL,
        extractor=types.SimpleNamespace(gen_extractor_classes=lambda: [YoutubeIE, InstagramIE, GenericIE]),
        version=types.SimpleNamespace(__version__="2099.01.01"))
    return mod
