from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys

import pytest

from media_fixtures import FFMPEG, make_media
from fastfetch.core.errors import ConversionError, DependencyMissingError
from fastfetch.media.ffmpeg_manager import FFmpegManager
from fastfetch.media.formatforge import AUDIO_FORMATS, VIDEO_CONTAINERS, FormatForge

pytestmark = pytest.mark.skipif(FFMPEG is None, reason="FFmpeg is required for FormatForge tests")


@pytest.fixture(scope="module")
def forge():
    return FormatForge(FFmpegManager())


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    return make_media(tmp_path_factory.mktemp("media") / "clip.mp4")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_ffmpeg_detection_and_versions():
    ffm = FFmpegManager()
    d = ffm.diagnostics()
    assert d["ffmpeg_path"] and d["ffmpeg_version"] and d["ffprobe_version"]
    assert ffm.has_encoder("aac")


def test_missing_ffmpeg_is_explained(tmp_path):
    ffm = FFmpegManager(ffmpeg_path=str(tmp_path / "nope.exe"))
    ffm._cache["ffmpeg"] = None
    with pytest.raises(DependencyMissingError) as ei:
        ffm.require("ffmpeg")
    assert "Install FFmpeg" in ei.value.user_message()


@pytest.mark.parametrize("target", VIDEO_CONTAINERS)
def test_convert_video_containers(forge, clip, tmp_path, target):
    original = digest(clip)
    out = asyncio.run(forge.convert(clip, target, out_dir=tmp_path))
    info = asyncio.run(forge.inspect(out))
    kinds = {s["codec_type"] for s in info["streams"]}
    assert "video" in kinds and "audio" in kinds
    assert out.suffix == f".{target}"
    assert digest(clip) == original  # original preserved


@pytest.mark.parametrize("target", AUDIO_FORMATS)
def test_convert_audio_formats(forge, clip, tmp_path, target):
    out = asyncio.run(forge.convert(clip, target, out_dir=tmp_path))
    info = asyncio.run(forge.inspect(out))
    assert [s["codec_type"] for s in info["streams"]] == ["audio"]
    assert float(info["format"]["duration"]) > 0.5


def test_same_format_conversion_gets_distinct_name(forge, clip, tmp_path):
    src = tmp_path / "x.mp4"
    src.write_bytes(clip.read_bytes())
    out = asyncio.run(forge.convert(src, "mp4"))
    assert out.name == "x (converted).mp4" and src.exists()


def test_stream_copy_used_when_compatible(forge, clip):
    info = asyncio.run(forge.inspect(clip))
    assert "copy" in forge.build_args(info, "mkv")
    assert forge.build_args(info, "mp4").count("copy") == 2
    assert "libmp3lame" in forge.build_args(info, "mp3")


def test_unsupported_and_impossible_conversions(forge, tmp_path):
    audio = make_media(tmp_path / "a.m4a", video=False)
    with pytest.raises(ConversionError, match="no video track"):
        asyncio.run(forge.convert(audio, "mp4"))
    with pytest.raises(ConversionError, match="not supported"):
        asyncio.run(forge.convert(audio, "exe"))
    not_media = tmp_path / "doc.pdf"
    not_media.write_bytes(b"%PDF-1.4 not really")
    with pytest.raises(ConversionError):
        asyncio.run(forge.convert(not_media, "mp3"))
    assert not_media.read_bytes() == b"%PDF-1.4 not really"
    assert not list(tmp_path.glob(".*ffconv*"))


def test_merge_separate_audio_and_video(forge, tmp_path):
    v = make_media(tmp_path / "v.mp4", audio=False)
    a = make_media(tmp_path / "a.m4a", video=False)
    out = asyncio.run(forge.merge(v, a, tmp_path / "merged.mp4"))
    kinds = sorted(s["codec_type"] for s in asyncio.run(forge.inspect(out))["streams"])
    assert kinds == ["audio", "video"]


def test_merge_with_incompatible_audio_reencodes(forge, tmp_path):
    v = make_media(tmp_path / "v.mp4", audio=False)
    a = make_media(tmp_path / "a.wav", video=False, acodec="pcm_s16le")
    out = asyncio.run(forge.merge(v, a, tmp_path / "merged.mp4"))
    codecs = {s["codec_type"]: s["codec_name"] for s in asyncio.run(forge.inspect(out))["streams"]}
    assert codecs == {"video": "h264", "audio": "aac"}


@pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the shim")
def test_cancel_stops_ffmpeg_started_through_a_shim(tmp_path):
    import psutil
    shim = tmp_path / "ffmpeg"
    shim.write_text(f'#!/bin/sh\n"{FFMPEG}" "$@"\nexit $?\n')
    shim.chmod(0o755)
    forge_ffm = FFmpegManager(str(shim))

    async def scenario():
        task = asyncio.create_task(forge_ffm.run(["-re", "-f", "lavfi", "-i", "anullsrc", "-t", "60", "-f", "null", "-"]))
        started = []
        while not started:
            await asyncio.sleep(0.05)
            started = [c for c in psutil.Process().children(recursive=True) if c.name() == "ffmpeg"
                       and "anullsrc" in c.cmdline() and c.exe() != "/bin/sh"]
        task.cancel()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
        return started
    started = asyncio.run(scenario())
    psutil.wait_procs(started, timeout=5)
    assert not any(p.is_running() for p in started)


@pytest.mark.parametrize("available, expected", [({"libvorbis", "libopus"}, "libvorbis"), ({"libopus"}, "libopus")])
def test_ogg_uses_opus_only_when_vorbis_is_missing(monkeypatch, available, expected):
    ffm = FFmpegManager()
    monkeypatch.setattr(ffm, "has_encoder", available.__contains__)
    args = FormatForge(ffm).build_args({"streams": [{"codec_type": "audio", "codec_name": "aac"}]}, "ogg")
    assert args[args.index("-c:a") + 1] == expected


def test_ogg_without_any_encoder_is_explained(monkeypatch):
    ffm = FFmpegManager()
    monkeypatch.setattr(ffm, "has_encoder", lambda name: False)
    with pytest.raises(ConversionError, match="libvorbis"):
        FormatForge(ffm).build_args({"streams": [{"codec_type": "audio", "codec_name": "aac"}]}, "ogg")


def test_av1_is_reencoded_for_mp4(forge):
    info = {"streams": [{"codec_type": "video", "codec_name": "av1"}, {"codec_type": "audio", "codec_name": "opus"}]}
    args = forge.build_args(info, "mp4")
    assert "libx264" in args and "copy" not in args


def test_share_copy_plays_in_messaging_apps(forge, tmp_path):
    src = tmp_path / "phone clip.mkv"  # tall, 60 fps, 10-bit colour, 6-channel sound: all unsuitable
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1082x1922:rate=60:duration=1",
                    "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p10le", "-c:a", "flac", "-ac", "6", str(src)], check=True)
    out = asyncio.run(forge.convert(src, "share"))
    assert out.name == "phone clip (share).mp4" and src.exists()
    v, a = asyncio.run(forge.inspect(out))["streams"]
    assert (v["codec_name"], v["pix_fmt"], v["r_frame_rate"]) == ("h264", "yuv420p", "30/1")
    assert v["width"] == 720 and v["height"] % 2 == 0 and v["level"] <= 40
    assert (a["codec_name"], a["channels"]) == ("aac", 2)
    data = out.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")  # starts playing before it is fully loaded


def test_share_copy_never_enlarges(forge, clip, tmp_path):
    before = asyncio.run(forge.inspect(clip))["streams"]
    after = asyncio.run(forge.inspect(asyncio.run(forge.convert(clip, "share", out_dir=tmp_path))))["streams"]
    size = [(s["width"], s["height"]) for s in (*before, *after) if s["codec_type"] == "video"]
    assert size[0] == size[1]


def test_share_copy_fits_the_size_limit(forge):
    def info(seconds):
        return {"streams": [{"codec_type": "video", "codec_name": "h264"}, {"codec_type": "audio", "codec_name": "aac"}],
                "format": {"duration": str(seconds)}}
    for seconds in (30, 300, 1100):
        args = forge.build_share_args(info(seconds))
        rate = int(args[args.index("-maxrate") + 1])
        assert (rate + 128_000) * seconds / 8 <= 60_000_000
    with pytest.raises(ConversionError, match="too long"):
        forge.build_share_args(info(7200))
