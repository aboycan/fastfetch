from __future__ import annotations

import asyncio
import sys
import time

import pytest

from media_fixtures import FFMPEG, build_fake_ytdlp, make_media
from fastfetch.config.settings import Settings
from fastfetch.core.download_manager import DownloadManager
from fastfetch.core.errors import (
    AuthenticationError, DependencyMissingError, RestrictedContentError, UnsupportedURLError)
from fastfetch.database.database import Database
from fastfetch.database.models import DownloadStatus
from fastfetch.media.compatibility_registry import CompatibilityRegistry
from fastfetch.media.extractor_manager import ExtractorManager, map_error
from fastfetch.media.ffmpeg_manager import FFmpegManager
from fastfetch.media.formatforge import FormatForge
from fastfetch.media.mediacore import MediaCore
from fastfetch.media.metadata import format_selector, media_info_from_extractor
from fastfetch.utils.credentials import CredentialStore

pytestmark = pytest.mark.skipif(FFMPEG is None, reason="FFmpeg is required to generate test media")
YT = "https://www.youtube.com/watch?v=abc123"


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    return make_media(d / "sample.mp4"), make_media(d / "sample.m4a", video=False)


@pytest.fixture
def fake(samples):
    return build_fake_ytdlp(*samples)


@pytest.fixture
def core(fake, tmp_path):
    s = Settings(download_dir=str(tmp_path / "dl"))
    return MediaCore(s, FFmpegManager(), ExtractorManager(fake), CompatibilityRegistry(tmp_path / "c.json"))


def test_routing_between_engines(core):
    assert core.should_handle(YT)
    assert core.should_handle("https://www.instagram.com/reel/xyz/")
    assert not core.should_handle("https://www.youtube.com/files/video.mp4")  # direct file -> FastCore
    assert not core.should_handle("https://example.com/page")  # generic only -> FastCore
    assert not MediaCore(core.settings, extractor=ExtractorManager(None)).should_handle("https://example.com/a")


def test_analyze_lists_only_available_qualities(core):
    info = asyncio.run(core.analyze(YT))
    assert info.title == "Test Clip" and info.uploader == "FastFetch QA" and info.extractor == "Youtube"
    assert info.extractor_version == "2099.01.01"
    keys = [o.key for o in info.quality_options()]
    assert keys == ["best", "1080", "720", "360", "audio"]  # no 2160 (DRM-only), 1440 or 480
    assert all(f.format_id != "drm1" for f in info.formats)
    assert all(f.ext != "mhtml" for f in info.formats)
    opts = {o.key: o for o in info.quality_options()}
    assert opts["720"].est_size == 9_000_000 + 1_100_000 and opts["720"].size_is_estimate  # opus size approx
    assert opts["1080"].size_is_estimate
    assert opts["360"].est_size == 3_000_000 + 1_100_000
    assert info.subtitles == {"en": ["vtt"]} and info.auto_captions == ["fr"]
    assert any("not been verified" in w for w in info.warnings)


def test_vertical_shorts_quality_uses_short_side(core):
    info = asyncio.run(core.analyze("https://www.youtube.com/shorts/s1"))
    assert [o.key for o in info.quality_options()] == ["best", "1080", "audio"]


def test_playlist_offers_first_item_with_warning(core):
    info = asyncio.run(core.analyze("https://www.youtube.com/watch?v=x&list=playlist"))
    assert info.title == "Test Clip" and any("playlist" in w for w in info.warnings)


@pytest.mark.parametrize("url,exc", [
    ("https://www.youtube.com/watch?v=unsupported", UnsupportedURLError),
    ("https://www.youtube.com/watch?v=login", AuthenticationError),
    ("https://www.youtube.com/watch?v=drm", RestrictedContentError),
    ("https://www.instagram.com/p/private/", RestrictedContentError),
])
def test_extractor_errors_are_actionable(core, url, exc):
    with pytest.raises(exc) as ei:
        asyncio.run(core.analyze(url))
    assert ei.value.user_message()


def test_expired_session_message():
    err = map_error(Exception("ERROR: [instagram] x: login required. Session expired, use --cookies"))
    assert isinstance(err, AuthenticationError) and "sign in" in err.user_message().lower()


def test_missing_extractor_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "yt_dlp", None)  # importing it now fails, even where it is installed
    with pytest.raises(DependencyMissingError):
        ExtractorManager(None).require()


def test_format_selectors():
    assert format_selector("best") == ("bv*+ba/b", [])
    assert format_selector("720") == ("bv*+ba/b", ["res:720"])
    assert format_selector("audio")[0] == "bestaudio/best"
    assert format_selector("best", format_id="137") == ("137+bestaudio/137", [])
    h264 = ["vcodec:h264", "acodec:aac"]
    assert format_selector("best", container="mp4") == ("bv*+ba/b", h264)
    assert format_selector("2160", container="mp4") == ("bv*+ba/b", ["res:2160", *h264])  # resolution wins
    assert format_selector("max", container="mp4") == ("bv*+ba/b", [])
    assert format_selector("best", container="webm") == ("bv*+ba/b", [])  # WebM cannot hold H.264


# As YouTube offers Shorts: H.264 stops at 1080p, higher resolutions are VP9/AV1 only.
SHORT_4K = [
    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 130, "filesize": 700_000},
    {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 128, "filesize": 690_000},
    {"format_id": "299", "ext": "mp4", "vcodec": "avc1.64002A", "acodec": "none", "width": 1080, "height": 1920,
     "tbr": 5578, "filesize": 28_000_000},
    {"format_id": "399", "ext": "mp4", "vcodec": "av01.0.09M.08", "acodec": "none", "width": 1080, "height": 1920,
     "tbr": 9000, "filesize": 12_000_000},
    {"format_id": "315", "ext": "webm", "vcodec": "vp9", "acodec": "none", "width": 2160, "height": 3840,
     "tbr": 25974, "filesize": 133_000_000},
    {"format_id": "401", "ext": "mp4", "vcodec": "av01.0.13M.08", "acodec": "none", "width": 2160, "height": 3840,
     "tbr": 13384, "filesize": 68_000_000},
]


@pytest.mark.parametrize("quality, expected", [("best", "299+140"), ("1080", "299+140"), ("2160", None), ("max", None)])
def test_ytdlp_picks_a_playable_format_for_mp4(quality, expected):
    yt_dlp = pytest.importorskip("yt_dlp")
    fmt, sort = format_selector(quality, container="mp4")
    formats = [{**f, "url": f"https://example.com/{f['format_id']}", "protocol": "https"} for f in SHORT_4K]
    with yt_dlp.YoutubeDL({"format": fmt, "format_sort": sort, "quiet": True, "simulate": True}) as ydl:
        info = ydl.process_ie_result({"id": "x", "title": "t", "extractor": "t", "extractor_key": "T",
                                      "webpage_url": "https://example.com", "formats": formats}, download=False)
    if expected:
        assert info["format_id"] == expected
    else:
        assert info["width"] == 2160


def test_quality_options_separate_playable_from_highest():
    opts = media_info_from_extractor("u", {"id": "x", "title": "t", "formats": SHORT_4K}).quality_options()
    assert [o.key for o in opts] == ["best", "max", "2160", "1080", "audio"]
    assert "1080p" in opts[0].label and opts[0].est_size == 28_700_000
    assert "2160p" in opts[1].label


def test_existing_file_is_not_mistaken_for_the_new_download(tmp_path):
    from types import SimpleNamespace
    rec = SimpleNamespace(media_options={"quality": "best", "container": "mp4"}, user_filename="100% clip.mp4",
                          speed_limit=0)
    core = MediaCore(Settings(), FFmpegManager(), ExtractorManager(None))
    job = core.create_job(rec, tmp_path)
    assert job.build_options()["outtmpl"]["default"].endswith("100%% clip.%(ext)s")
    (tmp_path / "100% clip.mp4").write_bytes(b"older download")
    assert job.build_options()["outtmpl"]["default"].endswith("100%% clip (1).%(ext)s")
    core.settings.filename_conflict = "overwrite"
    opts = job.build_options()
    assert opts["overwrites"] and opts["outtmpl"]["default"].endswith("100%% clip.%(ext)s")


def test_info_without_format_list():
    info = media_info_from_extractor("u", {"id": "1", "title": "t", "url": "https://cdn/x.mp4", "ext": "mp4",
                                           "height": 720, "width": 1280})
    assert [o.key for o in info.quality_options()][:2] == ["best", "720"]


def make_manager(tmp_path, fake):
    s = Settings(download_dir=str(tmp_path / "dl"))
    ffm = FFmpegManager()
    media = MediaCore(s, ffm, ExtractorManager(fake), CompatibilityRegistry(tmp_path / "c.json"))
    return DownloadManager(s, Database(tmp_path / "ff.db"), media=media, formatforge=FormatForge(ffm),
                           credentials=CredentialStore(use_keyring=False))


async def wait_status(m, rid, wanted, timeout=20):
    t0 = time.monotonic()
    while m.record(rid).status not in wanted:
        assert time.monotonic() - t0 < timeout, m.record(rid)
        await asyncio.sleep(0.02)
    return m.record(rid)


def test_media_download_through_manager(tmp_path, fake, samples):
    async def go():
        m = make_manager(tmp_path, fake)
        await m.start()
        a = await m.analyze(YT)
        assert a.engine == "mediacore" and a.category == "Videos"
        rec = await m.add(YT, media_options={"quality": "720", "subtitles": ["en"]})
        assert rec.engine == "mediacore"
        r = await wait_status(m, rec.id, {DownloadStatus.COMPLETED, DownloadStatus.FAILED})
        assert r.status == DownloadStatus.COMPLETED, r.last_error
        assert r.final_path.endswith("Test Clip [abc123].mp4") and r.extractor == "Youtube"
        assert r.extractor_version == "2099.01.01" and r.sha256
        opts = fake.YoutubeDL.last_opts
        assert opts["format_sort"] == ["res:720", "vcodec:h264", "acodec:aac"] and opts["writesubtitles"] and opts["noplaylist"]
        assert opts["allow_unplayable_formats"] is False
        await m.shutdown()
    asyncio.run(go())


def test_audio_only_with_conversion_preserves_original(tmp_path, fake):
    async def go():
        m = make_manager(tmp_path, fake)
        await m.start()
        rec = await m.add("https://www.youtube.com/shorts/s1", media_options={"audio_only": True, "convert_to": "mp3"})
        assert rec.category == "Audio"
        r = await wait_status(m, rec.id, {DownloadStatus.COMPLETED, DownloadStatus.FAILED})
        assert r.status == DownloadStatus.COMPLETED, r.last_error
        assert r.final_path.endswith(".m4a")
        from pathlib import Path
        assert Path(r.final_path).exists() and Path(r.media_info["converted_path"]).suffix == ".mp3"
        assert fake.YoutubeDL.last_opts["format"] == "bestaudio/best"
        await m.shutdown()
    asyncio.run(go())


def test_reels_category_and_failed_extraction_is_not_success(tmp_path, fake):
    async def go():
        m = make_manager(tmp_path, fake)
        await m.start()
        ok = await m.add("https://www.instagram.com/reel/xyz/")
        assert ok.category == "Reels and Shorts"
        bad = await m.add("https://www.youtube.com/watch?v=login")
        r = await wait_status(m, bad.id, {DownloadStatus.COMPLETED, DownloadStatus.FAILED})
        assert r.status == DownloadStatus.FAILED and r.error_category == "auth" and "sign in" in r.last_error.lower()
        await m.shutdown()
    asyncio.run(go())


def test_interrupted_media_download_can_be_paused(tmp_path, fake):
    async def go():
        m = make_manager(tmp_path, fake)
        await m.start()
        rec = await m.add("https://www.youtube.com/watch?v=slow")
        await wait_status(m, rec.id, {DownloadStatus.DOWNLOADING})
        await asyncio.sleep(0.25)
        await m.pause(rec.id)
        assert m.record(rec.id).status == DownloadStatus.PAUSED
        await m.resume(rec.id)
        r = await wait_status(m, rec.id, {DownloadStatus.COMPLETED, DownloadStatus.FAILED})
        assert r.status == DownloadStatus.COMPLETED
        await m.shutdown()
    asyncio.run(go())


def test_compatibility_registry_tracks_versions(tmp_path):
    reg = CompatibilityRegistry(tmp_path / "c.json")
    assert reg.status("youtube", "1") == "untested"
    reg.record_result("youtube", "1", True, "authorized test video")
    assert CompatibilityRegistry(tmp_path / "c.json").status("youtube", "1") == "tested"
    assert reg.status("youtube", "2") == "untested"
    assert reg.describe("https://youtu.be/x", "1") is None
    assert reg.platform_for("https://m.facebook.com/watch").key == "facebook"
    assert reg.platform_for("https://example.com") is None
