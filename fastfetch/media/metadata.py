"""Media metadata model built from extractor (yt-dlp) info dictionaries."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

STANDARD_QUALITIES = (2160, 1440, 1080, 720, 480, 360)
QUALITY_LABELS = {2160: "2160p (4K)", 1440: "1440p", 1080: "1080p", 720: "720p", 480: "480p", 360: "360p"}


@dataclass
class MediaFormat:
    format_id: str
    ext: str
    has_video: bool
    has_audio: bool
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    tbr: float | None = None
    abr: float | None = None
    filesize: int | None = None
    size_is_estimate: bool = False
    note: str = ""
    language: str | None = None

    @property
    def resolution(self) -> int | None:
        """Short side in pixels, so vertical 1080x1920 Shorts count as 1080p."""
        if self.width and self.height:
            return min(self.width, self.height)
        return self.height

    @property
    def is_h264(self) -> bool:
        return (self.vcodec or "").lower().startswith(("avc1", "avc3", "h264"))

    def label(self) -> str:
        bits = [self.ext.upper()]
        if self.has_video:
            bits.append(f"{self.resolution}p" if self.resolution else "video")
            if self.fps and self.fps > 30:
                bits.append(f"{int(self.fps)}fps")
            bits.append(self.vcodec or "")
        if self.has_audio:
            bits.append(("audio " if not self.has_video else "") + (self.acodec or ""))
        if self.note:
            bits.append(f"({self.note})")
        return " ".join(b for b in bits if b)


@dataclass
class QualityOption:
    key: str  # "best", "max", "1080", "audio", "format:<id>"
    label: str
    est_size: int | None
    size_is_estimate: bool


@dataclass
class MediaInfo:
    url: str
    extractor: str
    title: str
    media_id: str | None = None
    uploader: str | None = None
    thumbnail: str | None = None
    duration: float | None = None
    webpage_url: str | None = None
    formats: list[MediaFormat] = field(default_factory=list)
    subtitles: dict[str, list[str]] = field(default_factory=dict)
    auto_captions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    extractor_version: str | None = None
    is_live: bool = False

    @property
    def video_formats(self) -> list[MediaFormat]:
        return [f for f in self.formats if f.has_video]

    @property
    def audio_formats(self) -> list[MediaFormat]:
        return [f for f in self.formats if f.has_audio and not f.has_video]

    @property
    def suggested_filename(self) -> str:
        return self.title

    def _best_audio(self) -> MediaFormat | None:
        auds = self.audio_formats
        return max(auds, key=lambda f: (f.abr or f.tbr or 0)) if auds else None

    def _estimate(self, video: MediaFormat | None) -> tuple[int | None, bool]:
        parts = [video] if video else []
        if video is None or not video.has_audio:
            a = self._best_audio()
            if a:
                parts.append(a)
        if not parts or any(p.filesize is None for p in parts):
            return None, True
        return sum(p.filesize for p in parts), any(p.size_is_estimate for p in parts)

    def _best_video_at_most(self, height: int | None) -> MediaFormat | None:
        vids = [f for f in self.video_formats if f.resolution and (height is None or f.resolution <= height)]
        if not vids:
            return None
        return max(vids, key=lambda f: (f.resolution or 0, f.is_h264, f.has_audio is False, f.tbr or 0))

    def _best_compatible_video(self) -> MediaFormat | None:
        """Highest H.264 resolution, or the highest of any kind when there is no H.264."""
        h264 = [f for f in self.video_formats if f.resolution and f.is_h264]
        return max(h264, key=lambda f: (f.resolution, f.tbr or 0)) if h264 else self._best_video_at_most(None)

    def quality_options(self) -> list[QualityOption]:
        """Only qualities that exist in this media are offered."""
        opts: list[QualityOption] = []
        if self.video_formats:
            best, highest = self._best_compatible_video(), self._best_video_at_most(None)
            size, est = self._estimate(best)
            name = "Best quality that plays on any device"
            opts.append(QualityOption("best", f"{name} ({best.resolution}p)" if best else name, size, est))
            if best and highest and highest.resolution > best.resolution:
                size, est = self._estimate(highest)
                opts.append(QualityOption("max", f"Highest resolution ({highest.resolution}p, may need VLC)", size, est))
            present = {f.resolution for f in self.video_formats if f.resolution}
            for q in STANDARD_QUALITIES:
                if q in present:
                    size, est = self._estimate(self._best_video_at_most(q))
                    opts.append(QualityOption(str(q), QUALITY_LABELS[q], size, est))
        if self.audio_formats or any(f.has_audio for f in self.formats):
            a = self._best_audio()
            opts.append(QualityOption("audio", "Audio only", a.filesize if a else None,
                                      True if a is None else a.size_is_estimate or a.filesize is None))
        if not opts and self.formats:
            opts.append(QualityOption("best", "Best available quality", None, True))
        return opts

    @property
    def best_size(self) -> int | None:
        opts = self.quality_options()
        return opts[0].est_size if opts else None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["formats"] = d["formats"][:200]
        return d


def format_selector(quality: str = "best", format_id: str | None = None,
                    audio_only: bool = False, container: str | None = None) -> tuple[str, list[str]]:
    """yt-dlp (format, format_sort) for a user choice.

    A height cap is expressed as the sort key "res:<h>" - yt-dlp's documented
    way to prefer the largest resolution not above h, where "res" is the
    short side, matching how options are offered.

    MP4 files are expected to play everywhere, but sites offer their highest
    resolutions only as VP9 or AV1, which QuickTime and many devices cannot
    play. So for MP4, "best" means the best H.264/AAC version, and a chosen
    resolution prefers H.264 where it exists. "max" ignores compatibility.
    """
    compatible = ["vcodec:h264", "acodec:aac"] if container == "mp4" else []
    if format_id:
        return f"{format_id}+bestaudio/{format_id}", []
    if audio_only or quality == "audio":
        return "bestaudio/best", []
    if quality and quality.isdigit():
        return "bv*+ba/b", [f"res:{int(quality)}", *compatible]
    return "bv*+ba/b", [] if quality == "max" else compatible


def _int(v) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def media_info_from_extractor(url: str, info: dict, extractor_version: str | None = None) -> MediaInfo:
    formats: list[MediaFormat] = []
    for f in info.get("formats") or []:
        if f.get("has_drm"):
            continue  # never offer DRM-protected streams
        vcodec, acodec = f.get("vcodec"), f.get("acodec")
        note = f.get("format_note") or ""
        if f.get("ext") == "mhtml" or "storyboard" in note.lower():
            continue
        has_video = vcodec not in (None, "none") or (vcodec is None and bool(f.get("height")))
        has_audio = acodec not in (None, "none") or (acodec is None and vcodec is None and not f.get("height"))
        exact, approx = _int(f.get("filesize")), _int(f.get("filesize_approx"))
        formats.append(MediaFormat(
            format_id=str(f.get("format_id")), ext=f.get("ext") or "", has_video=has_video, has_audio=has_audio,
            width=_int(f.get("width")), height=_int(f.get("height")), fps=f.get("fps"),
            vcodec=None if vcodec == "none" else vcodec, acodec=None if acodec == "none" else acodec,
            tbr=f.get("tbr"), abr=f.get("abr"), filesize=exact if exact is not None else approx,
            size_is_estimate=exact is None, note=note, language=f.get("language")))
    if not formats and info.get("url"):
        formats.append(MediaFormat(str(info.get("format_id") or "0"), info.get("ext") or "", True, True,
                                   width=_int(info.get("width")), height=_int(info.get("height")),
                                   filesize=_int(info.get("filesize")), size_is_estimate=info.get("filesize") is None))
    warnings = []
    if info.get("is_live"):
        warnings.append("This is a live stream; it will be recorded until it ends or you stop it.")
    return MediaInfo(
        url=url, extractor=info.get("extractor_key") or info.get("extractor") or "unknown",
        title=info.get("title") or info.get("id") or "media", media_id=info.get("id"),
        uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
        thumbnail=info.get("thumbnail"), duration=info.get("duration"),
        webpage_url=info.get("webpage_url") or url, formats=formats,
        subtitles={k: [s.get("ext", "") for s in v] for k, v in (info.get("subtitles") or {}).items()},
        auto_captions=sorted((info.get("automatic_captions") or {}).keys())[:50], warnings=warnings,
        extractor_version=extractor_version, is_live=bool(info.get("is_live")))
