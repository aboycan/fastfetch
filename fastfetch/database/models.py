"""Persistent record types."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, fields
from enum import Enum


class DownloadStatus(str, Enum):
    QUEUED = "queued"
    SCHEDULED = "scheduled"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def label(self) -> str:
        return self.value.capitalize()


ACTIVE_STATUSES = {DownloadStatus.DOWNLOADING, DownloadStatus.PROCESSING}
RESUMABLE_STATUSES = {DownloadStatus.PAUSED, DownloadStatus.FAILED, DownloadStatus.CANCELLED,
                      DownloadStatus.QUEUED, DownloadStatus.SCHEDULED}

_JSON_FIELDS = ("transfer_state", "headers", "media_options", "media_info")


@dataclass
class DownloadRecord:
    url: str
    normalized_url: str
    dest_dir: str
    status: DownloadStatus = DownloadStatus.QUEUED
    id: int | None = None
    final_url: str | None = None
    engine: str = "fastcore"
    filename: str | None = None
    user_filename: str | None = None
    final_path: str | None = None
    category: str = "Other Files"
    priority: int = 0
    queue_order: int = 0
    total_size: int | None = None
    downloaded: int = 0
    connections: int = 8
    speed_limit: int = 0
    transfer_state: dict | None = None
    headers: dict | None = None
    expected_sha256: str | None = None
    sha256: str | None = None
    retry_count: int = 0
    auto_retries: int = 0
    last_error: str | None = None
    error_category: str | None = None
    media_options: dict | None = None
    media_info: dict | None = None
    extractor: str | None = None
    extractor_version: str | None = None
    scheduled_start: float | None = None
    scheduled_pause: float | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None

    @property
    def display_name(self) -> str:
        return self.user_filename or self.filename or self.url.rsplit("/", 1)[-1] or self.url

    @property
    def progress(self) -> float | None:
        if not self.total_size:
            return 100.0 if self.status == DownloadStatus.COMPLETED else None
        return min(100.0, 100.0 * self.downloaded / self.total_size)

    def to_row(self) -> dict:
        row = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name in _JSON_FIELDS:
                v = json.dumps(v) if v is not None else None
            elif isinstance(v, Enum):
                v = v.value
            row[f.name] = v
        return row

    @classmethod
    def from_row(cls, row) -> "DownloadRecord":
        data = dict(row)
        for k in _JSON_FIELDS:
            if data.get(k):
                try:
                    data[k] = json.loads(data[k])
                except ValueError:
                    data[k] = None
        data["status"] = DownloadStatus(data["status"])
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})
