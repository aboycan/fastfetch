"""FormatForge: media inspection, stream merging and optional conversion.

Conversion always writes a new file next to the original; the original is
never modified. Output is produced under a temporary name and only renamed
into place after ffprobe confirms it contains the expected streams.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from fastfetch.core.errors import ConversionError
from fastfetch.media.ffmpeg_manager import FFmpegManager
from fastfetch.utils.file_utils import safe_unlink, unique_path

VIDEO_CONTAINERS = ("mp4", "mkv", "webm", "mov", "avi", "mpeg", "ts", "m4v", "3gp")
AUDIO_FORMATS = ("mp3", "aac", "m4a", "wav", "flac", "opus", "ogg", "wma")


@dataclass(frozen=True)
class Target:
    video: tuple[str, ...] | None  # encoder args, or None for audio-only output
    audio: tuple[str, ...]
    copy_video: frozenset[str] = frozenset()  # source codecs that may be stream-copied
    copy_audio: frozenset[str] = frozenset()
    muxer: tuple[str, ...] = ()
    audio_fallback: tuple[str, ...] = ()  # used when this FFmpeg build lacks the preferred audio encoder


_H264 = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p")
_AAC = ("-c:a", "aac", "-b:a", "160k")
_ANY = frozenset({"*"})

TARGETS: dict[str, Target] = {
    # AV1 is re-encoded: people convert to MP4 because the original does not play.
    "mp4": Target(_H264, _AAC, frozenset({"h264", "hevc"}), frozenset({"aac", "mp3"}),
                  ("-movflags", "+faststart")),
    "m4v": Target(_H264, _AAC, frozenset({"h264"}), frozenset({"aac"}), ("-f", "mp4")),
    "mov": Target(_H264, _AAC, frozenset({"h264", "hevc", "prores"}), frozenset({"aac", "pcm_s16le"})),
    "mkv": Target(_H264, _AAC, _ANY, _ANY),
    "webm": Target(("-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "33", "-row-mt", "1", "-deadline", "realtime",
                    "-cpu-used", "8"), ("-c:a", "libopus", "-b:a", "128k"),
                   frozenset({"vp8", "vp9", "av1"}), frozenset({"opus", "vorbis"})),
    "avi": Target(("-c:v", "mpeg4", "-q:v", "4"), ("-c:a", "libmp3lame", "-q:a", "4")),
    "mpeg": Target(("-c:v", "mpeg2video", "-q:v", "4"), ("-c:a", "mp2", "-b:a", "192k"), muxer=("-f", "mpeg")),
    "ts": Target(_H264, _AAC, frozenset({"h264", "hevc"}), frozenset({"aac", "mp3", "ac3"}), ("-f", "mpegts")),
    "3gp": Target(("-c:v", "libx264", "-profile:v", "baseline", "-level", "3.0", "-pix_fmt", "yuv420p"),
                  ("-c:a", "aac", "-b:a", "96k", "-ar", "44100")),
    "mp3": Target(None, ("-c:a", "libmp3lame", "-q:a", "2")),
    "aac": Target(None, _AAC, copy_audio=frozenset({"aac"}), muxer=("-f", "adts")),
    "m4a": Target(None, ("-c:a", "aac", "-b:a", "192k"), copy_audio=frozenset({"aac", "alac"}), muxer=("-f", "ipod")),
    "wav": Target(None, ("-c:a", "pcm_s16le")),
    "flac": Target(None, ("-c:a", "flac")),
    "opus": Target(None, ("-c:a", "libopus", "-b:a", "160k"), copy_audio=frozenset({"opus"}), muxer=("-f", "ogg")),
    # Homebrew's FFmpeg has no libvorbis; Opus is equally valid in an Ogg file.
    "ogg": Target(None, ("-c:a", "libvorbis", "-q:a", "5"), copy_audio=frozenset({"vorbis", "opus"}),
                  audio_fallback=("-c:a", "libopus", "-b:a", "160k")),
    "wma": Target(None, ("-c:a", "wmav2", "-b:a", "192k"), muxer=("-f", "asf")),
}


# "share": a copy that messaging apps play directly. WhatsApp accepts 64 MB on slow connections (100 MB
# otherwise) and 90 seconds as a Status; Signal accepts about 100 MB.
SHARE = "share"
SHARE_LABEL = "a copy for WhatsApp, Telegram and Signal"
SHARE_MAX_BYTES = 60_000_000
STATUS_MAX_SECONDS = 90
_SHARE_AUDIO_RATE = 128_000
_SHARE_MAX_VIDEO_RATE = 3_000_000
_SHARE_MIN_VIDEO_RATE = 250_000
# Shorter side at most 720 pixels, never enlarged, both sides even (H.264 needs that).
_SHARE_SCALE = ("scale='if(gt(iw,ih),-2,trunc(min(720,iw)/2)*2)':'if(gt(iw,ih),trunc(min(720,ih)/2)*2,-2)',"
                "format=yuv420p")


def target_label(target: str) -> str:
    return SHARE_LABEL if target == SHARE else target.upper()


def _duration(info: dict) -> float:
    try:
        return float((info.get("format") or {}).get("duration") or 0)
    except ValueError:
        return 0.0


def _codecs(info: dict, kind: str) -> list[str]:
    return [s.get("codec_name", "") for s in info.get("streams", []) if s.get("codec_type") == kind
            and not (s.get("disposition") or {}).get("attached_pic")]


def _encoder_of(args: tuple[str, ...]) -> str | None:
    for i, a in enumerate(args):
        if a in ("-c:v", "-c:a") and i + 1 < len(args):
            return args[i + 1]
    return None


class FormatForge:
    def __init__(self, ffm: FFmpegManager):
        self.ffm = ffm

    @staticmethod
    def supported_targets() -> dict[str, list[str]]:
        return {"video": list(VIDEO_CONTAINERS), "audio": list(AUDIO_FORMATS)}

    async def inspect(self, path: Path) -> dict:
        info = await self.ffm.probe(Path(path))
        if "error" in info:
            raise ConversionError(f"Could not read media information: {info['error']}")
        return info

    def build_args(self, info: dict, target: str) -> list[str]:
        target = target.lower().lstrip(".")
        spec = TARGETS.get(target)
        if spec is None:
            raise ConversionError(f"Converting to '{target}' is not supported.",
                                  hint=f"Supported: {', '.join(TARGETS)}.")
        vcodecs, acodecs = _codecs(info, "video"), _codecs(info, "audio")
        if spec.video is None and not acodecs:
            raise ConversionError("The file has no audio track to convert.")
        if spec.video is not None and not vcodecs:
            raise ConversionError(f"The file has no video track, so it cannot become a {target.upper()} video.",
                                  hint="Choose an audio format instead.")
        args: list[str] = []
        if spec.video is None:
            args += ["-map", "0:a:0", "-vn"]
        else:
            args += ["-map", "0:v:0"]
            if acodecs:
                args += ["-map", "0:a:0"]
            if "*" in spec.copy_video or vcodecs[0] in spec.copy_video:
                args += ["-c:v", "copy"]
            else:
                self._need(spec.video)
                args += list(spec.video)
        if acodecs:
            if "*" in spec.copy_audio or acodecs[0] in spec.copy_audio:
                args += ["-c:a", "copy"]
            else:
                audio = spec.audio
                if spec.audio_fallback and not self.ffm.has_encoder(_encoder_of(audio)) \
                        and self.ffm.has_encoder(_encoder_of(spec.audio_fallback)):
                    audio = spec.audio_fallback
                self._need(audio)
                args += list(audio)
        args += ["-map_metadata", "0", *spec.muxer]
        return args

    def build_share_args(self, info: dict) -> list[str]:
        if not _codecs(info, "video"):
            raise ConversionError("The file has no video track to share.")
        rate, seconds = _SHARE_MAX_VIDEO_RATE, _duration(info)
        if seconds:
            rate = min(rate, int(SHARE_MAX_BYTES * 8 * 0.95 / seconds) - _SHARE_AUDIO_RATE)
        if rate < _SHARE_MIN_VIDEO_RATE:
            raise ConversionError("This video is too long to fit in a chat message.",
                                  hint="Send the original as a document or file instead.")
        self._need(_H264)
        args = ["-map", "0:v:0", "-vf", _SHARE_SCALE, "-fpsmax", "30", "-c:v", "libx264", "-preset", "veryfast",
                "-profile:v", "high", "-level", "4.0", "-crf", "22", "-maxrate", str(rate), "-bufsize", str(rate)]
        if _codecs(info, "audio"):
            args += ["-map", "0:a:0", "-c:a", "aac", "-b:a", str(_SHARE_AUDIO_RATE), "-ar", "48000", "-ac", "2"]
        return [*args, "-map_metadata", "0", "-movflags", "+faststart"]

    def _need(self, enc_args: tuple[str, ...]) -> None:
        enc = _encoder_of(enc_args)
        if enc and not self.ffm.has_encoder(enc):
            raise ConversionError(f"This FFmpeg build does not include the '{enc}' encoder.",
                                  hint="Install a full FFmpeg build (e.g. gyan.dev 'full').")

    def output_path(self, src: Path, target: str, out_dir: Path | None = None) -> Path:
        out_dir = Path(out_dir or src.parent)
        name = f"{src.stem}.{target}"
        if src.suffix.lower() == f".{target}":
            name = f"{src.stem} (converted).{target}"
        return unique_path(out_dir / name)

    async def convert(self, src: Path, target: str, out_dir: Path | None = None) -> Path:
        src = Path(src)
        if not src.is_file():
            raise ConversionError(f"The file to convert does not exist: {src}")
        target = target.lower().lstrip(".")
        info = await self.inspect(src)
        if target == SHARE:
            args = self.build_share_args(info)
            final = unique_path(Path(out_dir or src.parent) / f"{src.stem} (share).mp4")
            tmp = final.with_name(f".{final.stem}.ffconv.mp4")
            await self._run_to(["-i", str(src), *args], tmp, final, expect_video=True)
            return final
        args = self.build_args(info, target)
        final = self.output_path(src, target, out_dir)
        tmp = final.with_name(f".{final.stem}.ffconv.{target}")
        await self._run_to(["-i", str(src), *args], tmp, final, expect_video=TARGETS[target].video is not None)
        return final

    async def merge(self, video: Path, audio: Path, output: Path) -> Path:
        """Mux separate video and audio streams without re-encoding when possible."""
        output = Path(output)
        target = output.suffix.lower().lstrip(".") or "mkv"
        tmp = output.with_name(f".{output.stem}.ffmerge.{target}")
        base = ["-i", str(video), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
        spec = TARGETS.get(target)
        muxer = list(spec.muxer) if spec else []
        acodecs = _codecs(await self.inspect(audio), "audio")
        if not acodecs:
            raise ConversionError("The audio input has no audio stream.")
        # Copy audio only into containers known to play it everywhere (e.g. no
        # PCM-in-MP4, which FFmpeg accepts but many players reject).
        copy_ok = spec is None or "*" in spec.copy_audio or acodecs[0] in spec.copy_audio
        if copy_ok:
            try:
                await self._run_to(base + ["-c:a", "copy", *muxer], tmp, output, expect_video=True)
                return output
            except ConversionError:
                pass
        await self._run_to(base + list(_AAC) + muxer, tmp, output, expect_video=True)
        return output

    async def _run_to(self, args: list[str], tmp: Path, final: Path, expect_video: bool) -> None:
        safe_unlink(tmp)
        try:
            code, err = await self.ffm.run([*args, str(tmp)])
            if code != 0 or not tmp.exists() or tmp.stat().st_size == 0:
                raise ConversionError(f"FFmpeg failed (exit code {code}).", hint=err[-500:] if err else None)
            info = await self.ffm.probe(tmp)
            if "error" in info:
                raise ConversionError(f"The converted file is unreadable: {info['error']}")
            if expect_video and not _codecs(info, "video"):
                raise ConversionError("The output has no video stream.")
            if not expect_video and not _codecs(info, "audio"):
                raise ConversionError("The output has no audio stream.")
            os.replace(tmp, final)
        except BaseException:
            safe_unlink(tmp)
            raise
