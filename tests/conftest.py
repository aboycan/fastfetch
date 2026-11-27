from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastfetch.core.fastcore import FastCoreJob, JobOptions  # noqa: E402
from fastfetch.core.retry_manager import RetryPolicy  # noqa: E402
from fastfetch.network.http_client import HttpClient, StdlibTransport, httpx_available  # noqa: E402
from testserver.server import LocalTestServer  # noqa: E402

TRANSPORTS = ["stdlib"] + (["httpx"] if httpx_available() else [])


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("FASTFETCH_HOME", str(tmp_path / "home"))


@pytest.fixture(scope="session")
def server():
    srv = LocalTestServer().start()
    yield srv
    srv.stop()


@pytest.fixture(params=TRANSPORTS)
def transport_name(request):
    return request.param


def make_client(name: str = "stdlib", **kw) -> HttpClient:
    if name == "httpx":
        from fastfetch.network.http_client import HttpxTransport
        transport = HttpxTransport(connect_timeout=5, read_timeout=5)
    else:
        transport = StdlibTransport(connect_timeout=5, read_timeout=5)
    kw.setdefault("use_system_proxy", False)
    return HttpClient(transport, **kw)


def fast_options(**kw) -> JobOptions:
    kw.setdefault("retry", RetryPolicy(max_attempts=5, base_delay=0.01, max_delay=0.05))
    kw.setdefault("min_segment_size", 64 * 1024)
    kw.setdefault("checkpoint_interval", 0.1)
    kw.setdefault("progress_interval", 0.05)
    return JobOptions(**kw)


def run(coro):
    return asyncio.run(coro)


async def download(url: str, dest: Path, transport: str = "stdlib", key: str = "t", client=None, **kw):
    own = client is None
    client = client or make_client(transport)
    opts = kw.pop("options", None) or fast_options(**{k: kw.pop(k) for k in list(kw)
                                                      if k in JobOptions.__dataclass_fields__})
    job = FastCoreJob(client, url, dest, job_key=key, options=opts, **kw)
    try:
        result = await job.run()
        return result, job
    finally:
        if own:
            await client.aclose()
