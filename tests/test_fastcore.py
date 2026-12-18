from __future__ import annotations

import errno
import hashlib

import pytest

from conftest import download, fast_options, make_client, run
from fastfetch.core.errors import (
    DiskFullError, HTTPStatusError, IntegrityError, RemoteChangedError, URLValidationError)
from fastfetch.core.fastcore import FastCoreJob, choose_filename, probe
from fastfetch.utils.file_utils import TEMP_SUFFIX

MB = 1024 * 1024


@pytest.fixture(scope="module")
def files(server):
    return {
        "small": server.add_random_file("small.bin", 300_001, seed=2),
        "medium": server.add_random_file("medium.bin", 8 * MB + 17, seed=3),
        "large": server.add_random_file("large.bin", 128 * MB + 5, seed=4),
        "tiny": server.add_file("tiny.txt", b"x"),
        "empty": server.add_file("empty.txt", b""),
    }


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_probe_detects_range_support(server, files, transport_name):
    async def go():
        c = make_client(transport_name)
        try:
            ranged = await probe(c, server.url("medium.bin"))
            plain = await probe(c, server.url("medium.bin", norange=1))
            return ranged, plain
        finally:
            await c.aclose()
    ranged, plain = run(go())
    assert ranged.status == 206 and ranged.accept_ranges and ranged.total_size == 8 * MB + 17
    assert ranged.etag and ranged.last_modified
    assert plain.status == 200 and not plain.accept_ranges and plain.total_size == 8 * MB + 17


def test_single_connection_download(server, files, tmp_path, transport_name):
    result, job = run(download(server.url("medium.bin"), tmp_path, transport_name, connections=1))
    assert result.path.name == "medium.bin"
    assert sha(result.path) == files["medium"].sha256 == result.sha256
    assert job.state.mode == "segmented" and len(job.plan.segments) >= 1


@pytest.mark.parametrize("connections", [2, 4, 8, 16])
def test_multi_connection_download_is_byte_identical(server, files, tmp_path, transport_name, connections):
    result, job = run(download(server.url("medium.bin"), tmp_path, transport_name, connections=connections))
    assert sha(result.path) == files["medium"].sha256
    assert result.size == len(files["medium"].data)
    job.plan.validate()
    assert not list(tmp_path.glob(f"*{TEMP_SUFFIX}"))


def test_large_file_download(server, files, tmp_path):
    result, _ = run(download(server.url("large.bin"), tmp_path, connections=8,
                             min_segment_size=1 * MB))
    assert result.size == 128 * MB + 5
    assert result.sha256 == files["large"].sha256


def test_fallback_when_server_ignores_ranges(server, files, tmp_path, transport_name):
    result, job = run(download(server.url("medium.bin", norange=1), tmp_path, transport_name, connections=8))
    assert job.state.mode == "single"
    assert sha(result.path) == files["medium"].sha256


def test_fallback_when_content_range_is_wrong(server, files, tmp_path):
    events = []
    result, job = run(download(server.url("medium.bin", badrange=1), tmp_path, connections=4,
                               on_event=events.append))
    assert job.state.mode == "single"
    assert any("falling back" in e for e in events)
    assert sha(result.path) == files["medium"].sha256


def test_inconsistent_total_is_treated_as_changed_file(server, files, tmp_path):
    with pytest.raises(RemoteChangedError):
        run(download(server.url("medium.bin", wrongtotal=1), tmp_path, connections=4))
    assert not (tmp_path / "medium.bin").exists()


def test_unknown_size_chunked_download(server, files, tmp_path, transport_name):
    result, job = run(download(server.url("medium.bin", norange=1, chunked=1), tmp_path, transport_name))
    assert job.state.mode == "single"
    assert result.size == len(files["medium"].data)
    assert sha(result.path) == files["medium"].sha256


def test_tiny_and_empty_files(server, files, tmp_path):
    r1, _ = run(download(server.url("tiny.txt"), tmp_path, key="a"))
    r2, _ = run(download(server.url("empty.txt"), tmp_path, key="b"))
    assert r1.path.read_bytes() == b"x"
    assert r2.path.read_bytes() == b"" and r2.size == 0


def test_interrupted_connections_are_recovered(server, files, tmp_path, transport_name):
    # The server counts interruptions per URL, so each transport needs its own.
    url = server.url("medium.bin", interrupt=200_000, interrupts=6, run=transport_name)
    result, job = run(download(url, tmp_path, transport_name, connections=4))
    assert sha(result.path) == files["medium"].sha256
    assert job.retries >= 1


def test_interrupted_single_stream_restarts_cleanly(server, files, tmp_path):
    url = server.url("small.bin", norange=1, interrupt=50_000, interrupts=3)
    result, job = run(download(url, tmp_path))
    assert sha(result.path) == files["small"].sha256
    assert job.retries >= 1


def test_unicode_filename_from_content_disposition(server, files, tmp_path):
    result, _ = run(download(server.url("small.bin", cd="Résumé 報告 📄.pdf"), tmp_path))
    assert result.path.name == "Résumé 報告 📄.pdf"


def test_server_filename_cannot_escape_destination(server, files, tmp_path):
    dest = tmp_path / "dl"
    result, _ = run(download(server.url("small.bin", cd="../../evil.exe"), dest))
    assert result.path.parent == dest.resolve()
    assert result.path.name == "evil.exe"


def test_filename_conflict_renames(server, files, tmp_path):
    (tmp_path / "small.bin").write_bytes(b"existing")
    result, _ = run(download(server.url("small.bin"), tmp_path))
    assert result.path.name == "small (1).bin"
    assert (tmp_path / "small.bin").read_bytes() == b"existing"


def test_redirects_are_followed(server, files, tmp_path):
    result, _ = run(download(server.url("small.bin", redirect=3), tmp_path))
    assert sha(result.path) == files["small"].sha256


def test_cross_origin_redirect_strips_credentials(server):
    target = server.base_url.replace("127.0.0.1", "localhost") + "/echo-headers"
    url = f"{server.base_url}/redirect?to={target}"

    async def go():
        c = make_client()
        try:
            r = await c.get(url, {"Authorization": "Bearer secret", "Cookie": "a=b", "X-Custom": "1"})
            return await r.read_all()
        finally:
            await c.aclose()
    import json
    echoed = {k.lower(): v for k, v in json.loads(run(go())).items()}
    assert "authorization" not in echoed and "cookie" not in echoed
    assert echoed["x-custom"] == "1"


def test_redirect_from_public_to_private_is_blocked(monkeypatch):
    from fastfetch.network import http_client as hc

    class FakeResp(hc.Response):
        def __init__(self):
            self.status, self.reason, self.url = 302, "Found", ""
            self.headers = hc.Headers({"Location": "http://192.168.1.1/admin"})

        async def aiter_bytes(self, chunk_size=0):
            if False:
                yield b""

        async def aclose(self):
            pass

    class FakeTransport(hc.Transport):
        async def send(self, *a):
            return FakeResp()

        async def aclose(self):
            pass

    monkeypatch.setattr(hc, "is_local_host", lambda h, resolve=True: h.startswith("192.168."))
    client = hc.HttpClient(FakeTransport(), use_system_proxy=False)
    with pytest.raises(URLValidationError):
        run(client.get("http://example.com/file"))


def test_http_404_gives_actionable_error(server, tmp_path):
    with pytest.raises(HTTPStatusError) as ei:
        run(download(server.url("missing.bin"), tmp_path))
    assert ei.value.status == 404 and "not found" in ei.value.user_message().lower()


def test_expected_sha256_mismatch_never_completes(server, files, tmp_path):
    with pytest.raises(IntegrityError):
        run(download(server.url("small.bin"), tmp_path, expected_sha256="0" * 64))
    assert not (tmp_path / "small.bin").exists()


def test_expected_sha256_match(server, files, tmp_path):
    result, _ = run(download(server.url("small.bin"), tmp_path, expected_sha256=files["small"].sha256.upper()))
    assert result.sha256 == files["small"].sha256


def test_disk_full_is_reported(server, files, tmp_path, monkeypatch):
    def boom(self, offset, data):
        raise self._fs_error(OSError(errno.ENOSPC, "No space left on device"))
    monkeypatch.setattr(FastCoreJob, "_write_at", boom)
    with pytest.raises(DiskFullError):
        run(download(server.url("small.bin"), tmp_path))


def test_insufficient_disk_space_detected_before_start(server, files, tmp_path, monkeypatch):
    from fastfetch.core import fastcore
    monkeypatch.setattr("fastfetch.utils.file_utils.disk_free", lambda p: 1000)
    with pytest.raises(DiskFullError):
        run(download(server.url("medium.bin"), tmp_path))
    assert fastcore  # module imported for patch target resolution


def test_bandwidth_limit_is_respected(server, files, tmp_path):
    import time
    t0 = time.monotonic()
    result, _ = run(download(server.url("medium.bin"), tmp_path, connections=4, speed_limit=4 * MB))
    elapsed = time.monotonic() - t0
    assert sha(result.path) == files["medium"].sha256
    assert elapsed >= 1.6  # 8 MB at 4 MB/s, minus a 1 MB burst allowance


def test_dynamic_segmentation_splits_slow_segments(server, files, tmp_path):
    events = []
    data_url = server.url("small.bin", rate=400_000)
    result, job = run(download(data_url, tmp_path, connections=2, min_segment_size=32 * 1024,
                               on_event=events.append, dynamic_segmentation=True))
    assert sha(result.path) == files["small"].sha256
    job.plan.validate()


def test_dynamic_segmentation_takes_work_from_slowest(server, tmp_path):
    from fastfetch.core.fastcore import TransferState
    srv_file = server.add_random_file("split.bin", 2 * MB, seed=9)
    data = srv_file.data
    total = len(data)
    # Three tiny segments already done, one big one left: idle workers can
    # only get work by splitting the big one.
    cut = [0, total - 3000, total - 2000, total - 1000, total]
    segs = [{"index": i, "start": cut[i], "end": cut[i + 1] - 1, "downloaded": 0 if i == 0 else cut[i + 1] - cut[i]}
            for i in range(4)]
    temp = tmp_path / "split.bin.k.ffpart"
    temp.write_bytes(b"\0" * cut[1] + data[cut[1]:])
    url = server.url("split.bin", rate=3_000_000)
    state = TransferState(final_url=url, filename="split.bin", temp_path=str(temp), total_size=total,
                          etag=srv_file.etag, last_modified=srv_file.last_modified, accept_ranges=True,
                          mode="segmented", segments=segs, downloaded=3000)
    events = []
    result, job = run(download(url, tmp_path, connections=4, min_segment_size=64 * 1024, key="k",
                               state=state, on_event=events.append))
    assert sha(result.path) == srv_file.sha256
    job.plan.validate()
    assert len(job.plan.segments) >= 6
    assert sum("SmartSplit" in e for e in events) >= 2


def test_choose_filename():
    assert choose_filename(None, "a/b/../c.zip", None) == "c.zip"
    assert choose_filename(None, None, "application/pdf") == "download.pdf"
    assert choose_filename("CON", None, None) == "_CON"
    assert choose_filename(None, "report", "application/octet-stream") == "report"


def test_progress_callbacks_report_segments(server, files, tmp_path):
    snaps = []
    run(download(server.url("medium.bin", rate=20_000_000), tmp_path, connections=4, on_progress=snaps.append))
    assert snaps, "no progress reported"
    assert any(s.segments for s in snaps)
    assert snaps[-1].downloaded <= len(files["medium"].data)
    assert all(s.total == len(files["medium"].data) for s in snaps if s.total)
