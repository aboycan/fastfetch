"""Compatibility registry: which platforms are candidates and which were tested.

Built-in entries are *candidates*: FastFetch ships no claim that they work.
A platform becomes "tested" only when a test run against an authorized URL is
recorded with `record_result`, together with the extractor version used, and
it reverts to "untested" as soon as a different extractor version is
installed - site support changes with every extractor release.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from fastfetch.config.settings import app_data_dir


@dataclass
class Platform:
    key: str
    name: str
    domains: tuple[str, ...]
    content: str
    notes: str = ""


CANDIDATES: tuple[Platform, ...] = (
    Platform("youtube", "YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com"), "Videos and Shorts"),
    Platform("facebook", "Facebook", ("facebook.com", "fb.watch"), "Videos and Reels",
             "Many videos require signing in."),
    Platform("instagram", "Instagram", ("instagram.com",), "Videos, Reels and video posts",
             "Most content requires signing in; private accounts are not accessible."),
    Platform("whatnot", "Whatnot", ("whatnot.com",), "Content where supported"),
    Platform("vimeo", "Vimeo", ("vimeo.com",), "Videos"),
    Platform("dailymotion", "Dailymotion", ("dailymotion.com", "dai.ly"), "Videos"),
    Platform("reddit", "Reddit", ("reddit.com", "redd.it", "v.redd.it"), "Reddit-hosted media"),
    Platform("x", "X (Twitter)", ("x.com", "twitter.com"), "Media where supported"),
    Platform("tiktok", "TikTok", ("tiktok.com",), "Videos where supported"),
    Platform("pinterest", "Pinterest", ("pinterest.com", "pin.it"), "Video pins where supported"),
    Platform("twitch", "Twitch", ("twitch.tv",), "VODs and clips where supported"),
)


@dataclass
class TestResult:
    extractor_version: str
    ok: bool
    note: str = ""
    when: float = field(default_factory=time.time)


class CompatibilityRegistry:
    def __init__(self, path: Path | None = None):
        self.path = path or app_data_dir() / "compatibility.json"
        self.results: dict[str, TestResult] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.results = {k: TestResult(**v) for k, v in data.items()}
        except (OSError, ValueError, TypeError):
            self.results = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({k: asdict(v) for k, v in self.results.items()}, indent=2), encoding="utf-8")

    @staticmethod
    def platform_for(url: str) -> Platform | None:
        host = (urlsplit(url).hostname or "").lower()
        for p in CANDIDATES:
            if any(host == d or host.endswith("." + d) for d in p.domains):
                return p
        return None

    def record_result(self, key: str, extractor_version: str, ok: bool, note: str = "") -> None:
        self.results[key] = TestResult(extractor_version, ok, note)
        self._save()

    def status(self, key: str, extractor_version: str | None) -> str:
        r = self.results.get(key)
        if r is None or r.extractor_version != extractor_version:
            return "untested"
        return "tested" if r.ok else "failing"

    def describe(self, url: str, extractor_version: str | None) -> str | None:
        p = self.platform_for(url)
        if p is None:
            return None
        st = self.status(p.key, extractor_version)
        if st == "tested":
            return None
        base = f"{p.name} support has not been verified with extractor version {extractor_version or 'unknown'}."
        if st == "failing":
            base = f"{p.name} failed the last compatibility test with this extractor version."
        return f"{base} {p.notes}".strip()

    def table(self, extractor_version: str | None) -> list[dict]:
        return [{"platform": p.name, "content": p.content, "status": self.status(p.key, extractor_version),
                 "notes": p.notes} for p in CANDIDATES]
