from __future__ import annotations

import logging

import pytest

from fastfetch.config.settings import Settings
from fastfetch.core.errors import URLValidationError
from fastfetch.network.headers import parse_content_disposition, redact_headers
from fastfetch.network.range_requests import parse_content_range, validate_partial_response
from fastfetch.core.errors import RangeNotSupportedError, RemoteChangedError
from fastfetch.utils.file_utils import ensure_within, sanitize_filename, unique_path
from fastfetch.utils.logger import export_logs, redact, setup_logging
from fastfetch.utils.speed_calculator import SpeedCalculator, format_eta, format_size, format_speed
from fastfetch.utils.validators import is_local_host, normalize_url


@pytest.mark.parametrize("raw,expected", [
    ("https://Example.COM/a b.zip#frag", "https://example.com/a%20b.zip"),
    ("example.com/file.iso", "https://example.com/file.iso"),
    ("http://example.com:80/x", "http://example.com/x"),
    ("https://example.com:8443/x?q=1", "https://example.com:8443/x?q=1"),
    ("https://bücher.de/", "https://xn--bcher-kva.de/"),
    ("  'https://e.com/x'  ", "https://e.com/x"),
])
def test_normalize_url(raw, expected):
    assert normalize_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "ftp://x.com/a", "javascript:alert(1)", "file:///etc/passwd",
                                 "not a url", "https://", "https://e.com:99999/"])
def test_normalize_url_rejects(raw):
    with pytest.raises(URLValidationError):
        normalize_url(raw)


def test_local_host_detection():
    assert is_local_host("127.0.0.1") and is_local_host("localhost") and is_local_host("10.1.2.3")
    assert is_local_host("::1") and is_local_host("169.254.1.1") and is_local_host("::ffff:192.168.0.1")
    assert not is_local_host("8.8.8.8")


@pytest.mark.parametrize("raw,expected", [
    ("../../etc/passwd", "passwd"),
    ("C:\\Windows\\evil.exe", "evil.exe"),
    ('a<b>c:"d|e?f*.txt', "a_b_c__d_e_f_.txt"),
    ("NUL.txt", "_NUL.txt"),
    ("com1", "_com1"),
    ("name. . ", "name"),
    ("", "download"),
    ("...", "download"),
    ("x" * 300 + ".zip", "x" * 196 + ".zip"),
])
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_ensure_within_and_unique(tmp_path):
    with pytest.raises(Exception):
        ensure_within(tmp_path, tmp_path / ".." / "x")
    (tmp_path / "a.txt").write_text("1")
    (tmp_path / "a (1).txt").write_text("1")
    assert unique_path(tmp_path / "a.txt").name == "a (2).txt"


@pytest.mark.parametrize("value,expected", [
    ('attachment; filename="plain.zip"', "plain.zip"),
    ("attachment; filename*=UTF-8''na%C3%AFve%20file.txt", "naïve file.txt"),
    ('attachment; filename="fb.bin"; filename*=UTF-8\'\'%E5%A0%B1%E5%91%8A.pdf', "報告.pdf"),
    ("inline", None),
    (None, None),
])
def test_content_disposition(value, expected):
    assert parse_content_disposition(value) == expected


def test_content_range_parsing_and_validation():
    assert parse_content_range("bytes 0-99/1000").total == 1000
    assert parse_content_range("bytes */1000").start is None
    assert parse_content_range("bytes 5-1/10") is None
    assert parse_content_range("bytes 0-10/5") is None
    cr = validate_partial_response(206, "bytes 10-19/100", "10", 10, 19, 100)
    assert (cr.start, cr.end) == (10, 19)
    with pytest.raises(RangeNotSupportedError):
        validate_partial_response(200, None, None, 10, 19, 100)
    with pytest.raises(RangeNotSupportedError):
        validate_partial_response(206, "bytes 11-19/100", None, 10, 19, 100)
    with pytest.raises(RangeNotSupportedError):
        validate_partial_response(206, "bytes 10-19/100", "11", 10, 19, 100)
    with pytest.raises(RemoteChangedError):
        validate_partial_response(206, "bytes 10-19/101", None, 10, 19, 100)


def test_speed_calculator_rolling_window():
    t = [0.0]
    calc = SpeedCalculator(window=2.0, clock=lambda: t[0])
    for i in range(11):
        t[0] = i * 0.5
        calc.update(i * 500)
    assert calc.speed() == pytest.approx(1000)
    t[0] = 6.0
    calc.update(5000 + 8000)
    assert calc.speed() > 1000 and calc.peak >= calc.speed()


def test_formatting():
    assert format_size(512) == "512 B"
    assert format_size(1536) == "1.50 KB"
    assert format_speed(2.5 * 1024 * 1024) == "2.50 MB/s"
    assert format_speed(3 * 1024 ** 3) == "3.00 GB/s"
    assert format_speed(100 * 1024) == "100.0 KB/s"
    assert format_eta(None) == "--" and format_eta(75) == "1m 15s" and format_eta(7300) == "2h 01m"


def test_redaction():
    text = ("Authorization: Bearer abc.def\nCookie: sid=1; x=2\n"
            "GET https://u:pw@h.com/f?token=SECRET&x=1&sig=zzz")
    out = redact(text)
    for secret in ("abc.def", "sid=1", "pw@", "SECRET", "zzz"):
        assert secret not in out
    assert "x=1" in out
    assert redact_headers({"Cookie": "a", "Referer": "r"}) == {"Cookie": "[REDACTED]", "Referer": "r"}


def test_log_file_never_contains_credentials(tmp_path):
    setup_logging(tmp_path / "logs")
    lg = logging.getLogger("fastfetch.test")
    lg.info("request headers %s", {"Authorization": "Basic dXNlcjpwYXNz", "Cookie": "session=abc123"})
    lg.info("fetching https://e.com/f?access_token=tok123")
    try:
        raise RuntimeError("Cookie: leaked=1")
    except RuntimeError:
        lg.exception("boom")
    for h in logging.getLogger("fastfetch").handlers:
        h.flush()
    content = (tmp_path / "logs" / "fastfetch.log").read_text()
    for s in ("dXNlcjpwYXNz", "abc123", "tok123", "leaked=1"):
        assert s not in content
    z = export_logs(tmp_path / "out.zip", tmp_path / "logs", {"k": "Authorization: Bearer q"})
    import zipfile
    with zipfile.ZipFile(z) as zf:
        assert "fastfetch.log" in zf.namelist()
        assert "Bearer q" not in zf.read("diagnostics.json").decode()


def test_settings_roundtrip_and_validation(tmp_path):
    s = Settings(connections_per_file=64, max_simultaneous_downloads=0, theme="neon")
    assert s.connections_per_file == 16 and s.max_simultaneous_downloads == 1 and s.theme == "dark"
    s.global_speed_limit = 1000
    p = s.save(tmp_path / "s.json")
    assert Settings.load(p).global_speed_limit == 1000
    p.write_text("{broken")
    assert Settings.load(p).connections_per_file == 8


def test_cli_shows_responsible_use_notice_once(capsys):
    from fastfetch.cli import main
    assert main(["list"]) == 0
    assert "use it responsibly" in capsys.readouterr().err
    assert Settings.load().responsible_use_accepted
    main(["list"])
    assert "responsibly" not in capsys.readouterr().err
