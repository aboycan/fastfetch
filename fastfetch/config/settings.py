"""User settings persisted as JSON in the per-user application data folder."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

CONNECTION_CHOICES = (1, 2, 4, 8, 16)
CATEGORIES = ("Videos", "Social Media", "Reels and Shorts", "Audio", "Documents",
              "Archives", "Software", "Images", "Other Files")


def app_data_dir() -> Path:
    override = os.environ.get("FASTFETCH_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "FastFetch"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FastFetch"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "fastfetch"


def _default_user_agent() -> str:
    os_name = {"win32": "Windows NT 10.0; Win64; x64", "darwin": "Macintosh"}.get(sys.platform, "X11; Linux")
    return f"FastFetch/1.0 ({os_name})"


def default_download_dir() -> Path:
    return Path.home() / "Downloads" / "FastFetch"


@dataclass
class Settings:
    download_dir: str = field(default_factory=lambda: str(default_download_dir()))
    category_folders: dict[str, str] = field(default_factory=dict)
    use_category_subfolders: bool = True

    connections_per_file: int = 8
    max_connections_per_file: int = 16
    max_connections_per_host: int = 16
    max_simultaneous_downloads: int = 3
    retry_attempts: int = 5
    auto_retry_failed_downloads: int = 2
    dynamic_segmentation: bool = True
    adaptive_connections: bool = True
    resume_support: bool = True
    min_segment_size: int = 1024 * 1024
    global_speed_limit: int = 0  # bytes/s; 0 = unlimited
    per_download_speed_limit: int = 0

    connect_timeout: float = 15.0
    read_timeout: float = 30.0
    user_agent: str = field(default_factory=_default_user_agent)
    http_backend: str = "auto"  # auto | httpx | stdlib
    proxy_url: str = ""
    use_system_proxy: bool = True
    verify_tls: bool = True
    block_private_redirects: bool = True

    compute_sha256: bool = True
    filename_conflict: str = "rename"  # rename | overwrite
    resume_on_startup: bool = True
    temp_cleanup_days: int = 7
    checkpoint_interval: float = 1.0

    ffmpeg_path: str = ""
    ffprobe_path: str = ""
    media_default_quality: str = "best"
    media_merge_format: str = "mp4"
    allow_browser_cookies: bool = False
    cookies_browser: str = ""

    theme: str = "dark"
    responsible_use_accepted: bool = False
    browser_integration: bool = True
    intercept_extensions: list[str] = field(default_factory=lambda: [
        "zip", "rar", "7z", "iso", "exe", "msi", "mp4", "mkv", "mp3", "pdf"])

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        self.max_connections_per_file = max(1, min(32, int(self.max_connections_per_file)))
        self.connections_per_file = max(1, min(self.max_connections_per_file, int(self.connections_per_file)))
        self.max_simultaneous_downloads = max(1, min(20, int(self.max_simultaneous_downloads)))
        self.retry_attempts = max(0, min(50, int(self.retry_attempts)))
        self.min_segment_size = max(64 * 1024, int(self.min_segment_size))
        self.global_speed_limit = max(0, int(self.global_speed_limit))
        self.per_download_speed_limit = max(0, int(self.per_download_speed_limit))
        if self.filename_conflict not in ("rename", "overwrite"):
            self.filename_conflict = "rename"
        if self.http_backend not in ("auto", "httpx", "stdlib"):
            self.http_backend = "auto"
        if self.theme not in ("dark", "light"):
            self.theme = "dark"

    def folder_for_category(self, category: str) -> Path:
        custom = self.category_folders.get(category)
        if custom:
            return Path(custom)
        base = Path(self.download_dir)
        return base / category if self.use_category_subfolders else base

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or settings_path()
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self, path: Path | None = None) -> Path:
        self.validate()
        path = path or settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return path

    def to_dict(self) -> dict:
        return asdict(self)


def settings_path() -> Path:
    return app_data_dir() / "settings.json"
