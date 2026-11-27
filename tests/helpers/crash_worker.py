"""Runs one download that checkpoints into a database; the test kills it with SIGKILL."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastfetch.core.fastcore import FastCoreJob, JobOptions  # noqa: E402
from fastfetch.core.hypercache import HyperCache  # noqa: E402
from fastfetch.database.database import Database  # noqa: E402
from fastfetch.network.http_client import HttpClient, StdlibTransport  # noqa: E402


async def main(db_path: str, record_id: int, url: str, dest: str) -> None:
    db = Database(db_path)
    cache = HyperCache(db)
    rec = db.get(record_id)
    client = HttpClient(StdlibTransport(), use_system_proxy=False)
    job = FastCoreJob(client, url, Path(dest), job_key=f"r{record_id}",
                      options=JobOptions(connections=4, min_segment_size=64 * 1024, checkpoint_interval=0.1),
                      on_checkpoint=lambda st: cache.checkpoint(rec, st))
    await job.run()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]))
