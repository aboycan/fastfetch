"""Repeatable FastCore benchmark against the local test server.

Compares 1/4/8/16 connections with and without dynamic segmentation on the
same file, server and procedure. The server caps every connection at
--per-conn-rate to model a real server's per-connection limit; without a cap,
loopback is so fast that the disk and CPU dominate and connection count
barely matters - which is itself a useful result (run with --per-conn-rate 0).

    python -m benchmarks.run_benchmark --size-mb 64 --per-conn-rate 4 --repeat 3

Results are printed and saved to benchmarks/results/<timestamp>.json.
No fixed speed-up is claimed: results depend on server, network, disk and size.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastfetch.core.fastcore import FastCoreJob, JobOptions, TransferState  # noqa: E402
from fastfetch.network.http_client import HttpClient, make_transport  # noqa: E402

try:
    import psutil
except ImportError:  # benchmarks still run; CPU/memory columns become n/a
    psutil = None

MB = 1024 * 1024


class Sampler:
    def __init__(self):
        self.proc = psutil.Process() if psutil else None
        self.peak_rss = 0
        self.speeds: list[float] = []

    def sample(self, progress=None):
        if self.proc:
            self.peak_rss = max(self.peak_rss, self.proc.memory_info().rss)
        if progress is not None:
            self.speeds.append(progress.speed)


async def one_run(url: str, expected_sha: str, connections: int, dynamic: bool,
                  backend: str, interrupt_at: float | None = None) -> dict:
    client = HttpClient(make_transport(backend), use_system_proxy=False)
    dest = Path(tempfile.mkdtemp(prefix="ffbench-"))
    sampler = Sampler()
    saved: list[TransferState] = []
    opts = JobOptions(connections=connections, dynamic_segmentation=dynamic, min_segment_size=1 * MB,
                      checkpoint_interval=0.2, compute_sha256=False)
    cpu0 = sampler.proc.cpu_times() if sampler.proc else None
    t0 = time.perf_counter()
    recovery = None
    job = FastCoreJob(client, url, dest, job_key="bench", options=opts, on_progress=sampler.sample,
                      on_checkpoint=lambda st: saved.append(TransferState.from_dict(st.to_dict())))
    if interrupt_at is not None:
        task = asyncio.create_task(job.run())
        while job.state.total_size is None or job.downloaded < job.state.total_size * interrupt_at:
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        r0 = time.perf_counter()
        first = {}

        def on_progress(p):
            sampler.sample(p)
            if "t" not in first and p.downloaded > saved[-1].downloaded:
                first["t"] = time.perf_counter()
        job = FastCoreJob(client, url, dest, job_key="bench", options=opts, state=saved[-1], on_progress=on_progress)
        result = await job.run()
        recovery = first.get("t", time.perf_counter()) - r0
    else:
        result = await job.run()
    elapsed = time.perf_counter() - t0
    cpu1 = sampler.proc.cpu_times() if sampler.proc else None
    h = hashlib.sha256()
    with open(result.path, "rb") as fh:
        for block in iter(lambda: fh.read(4 * MB), b""):
            h.update(block)
    sha = h.hexdigest()
    result.path.unlink()
    await client.aclose()
    cpu = ((cpu1.user + cpu1.system) - (cpu0.user + cpu0.system)) / elapsed * 100 if cpu0 else None
    return {"connections": connections, "dynamic": dynamic, "seconds": elapsed,
            "avg_MBps": result.size / elapsed / MB, "peak_MBps": max(sampler.speeds or [0]) / MB,
            "cpu_percent": cpu, "peak_rss_MB": sampler.peak_rss / MB if sampler.proc else None,
            "http_requests": client.request_count,
            "recovery_s": recovery, "integrity_ok": sha == expected_sha}


def summarize(runs: list[dict]) -> dict:
    out = dict(runs[0])
    for key in ("seconds", "avg_MBps", "peak_MBps", "cpu_percent", "peak_rss_MB", "http_requests", "recovery_s"):
        vals = [r[key] for r in runs if r[key] is not None]
        out[key] = statistics.median(vals) if vals else None
    out["integrity_ok"] = all(r["integrity_ok"] for r in runs)
    out["repeats"] = len(runs)
    return out


def fmt(v, spec=".2f"):
    return "n/a" if v is None else format(v, spec)


async def main_async(args) -> list[dict]:
    # Separate process: the server's CPU and memory must not count as FastFetch's.
    server = subprocess.Popen([sys.executable, "-m", "testserver", "--port", "0", "--size-mb", str(args.size_mb),
                               "--seed", "1234", "--json"], stdout=subprocess.PIPE, text=True,
                              cwd=str(Path(__file__).resolve().parents[1]))
    info = json.loads(server.stdout.readline())
    rate = int(args.per_conn_rate * MB) if args.per_conn_rate else None
    url = info["url"] + (f"?rate={rate}" if rate else "")

    class _F:
        sha256 = info["sha256"]
    f = _F()
    configs = [(1, False), (4, False), (8, False), (16, False), (8, True), (16, True)]
    results = []
    try:
        for conns, dynamic in configs:
            runs = [await one_run(url, f.sha256, conns, dynamic, args.backend) for _ in range(args.repeat)]
            results.append(summarize(runs))
            print(f"  {conns:>2} conn {'dynamic' if dynamic else 'static ':7s} done", flush=True)
        rec_runs = [await one_run(url, f.sha256, 8, True, args.backend, interrupt_at=0.5)
                    for _ in range(args.repeat)]
        rec = summarize(rec_runs)
        rec["scenario"] = "pause at 50% + resume"
        results.append(rec)
    finally:
        server.terminate()
        server.wait()
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size-mb", type=int, default=64)
    ap.add_argument("--per-conn-rate", type=float, default=4.0, help="MB/s cap per connection (0 = uncapped)")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--backend", default="auto", choices=("auto", "httpx", "stdlib"))
    args = ap.parse_args()
    print(f"FastFetch benchmark: {args.size_mb} MB file, per-connection cap "
          f"{args.per_conn_rate or 'none'} MB/s, {args.repeat} repeat(s), backend {args.backend}")
    results = asyncio.run(main_async(args))
    print()
    print(f"{'scenario':26s} {'time s':>8s} {'avg MB/s':>9s} {'peak MB/s':>10s} {'CPU %':>6s} {'RSS MB':>7s} "
          f"{'reqs':>5s} {'recover s':>9s} {'ok':>3s}")
    for r in results:
        name = r.get("scenario") or f"{r['connections']} conn{' + SmartSplit' if r['dynamic'] else ''}"
        print(f"{name:26s} {fmt(r['seconds']):>8s} {fmt(r['avg_MBps']):>9s} {fmt(r['peak_MBps']):>10s} "
              f"{fmt(r['cpu_percent'], '.0f'):>6s} {fmt(r['peak_rss_MB'], '.0f'):>7s} {fmt(r['http_requests'], '.0f'):>5s} "
              f"{fmt(r['recovery_s'], '.3f'):>9s} {'yes' if r['integrity_ok'] else 'NO':>3s}")
    out_dir = Path(__file__).with_name("results")
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"args": vars(args), "results": results}, indent=2))
    print(f"\nSaved {out}")
    return 0 if all(r["integrity_ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
