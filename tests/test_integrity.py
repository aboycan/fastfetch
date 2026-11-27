from __future__ import annotations

import hashlib

import pytest

from fastfetch.core.errors import IntegrityError
from fastfetch.core.integrity_manager import normalize_checksum, sha256_file, verify_sha256, verify_size


def test_sha256_file_matches_hashlib(tmp_path):
    p = tmp_path / "f"
    data = bytes(range(256)) * 50_000
    p.write_bytes(data)
    seen = []
    assert sha256_file(p, seen.append, chunk=1 << 20) == hashlib.sha256(data).hexdigest()
    assert seen[-1] == len(data)


def test_verify_size(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"12345")
    assert verify_size(p, 5) == 5
    assert verify_size(p, None) == 5
    with pytest.raises(IntegrityError):
        verify_size(p, 6)


def test_checksum_normalisation_and_verify():
    h = "A" * 64
    assert normalize_checksum(f"sha256:{h}") == "a" * 64
    assert normalize_checksum(None) is None
    with pytest.raises(IntegrityError):
        normalize_checksum("abc")
    verify_sha256("a" * 64, h)
    with pytest.raises(IntegrityError):
        verify_sha256("b" * 64, h)
