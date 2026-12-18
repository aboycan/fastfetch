"""Command-line interface (headless use, scripting and troubleshooting).

    python -m fastfetch.cli download URL [URL ...] [-o DIR] [-c 8] [--sha256 HEX]
    python -m fastfetch.cli analyze URL
    python -m fastfetch.cli list [--status completed] [--search text]
    python -m fastfetch.cli run              # process the saved queue until it is empty
    python -m fastfetch.cli convert FILE mp3
    python -m fastfetch.cli diagnostics
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from fastfetch.config.settings import Settings, app_data_dir
from fastfetch.core.errors import FastFetchError
from fastfetch.core.runtime import build_manager
from fastfetch.database.models import ACTIVE_STATUSES, DownloadStatus
from fastfetch.utils.logger import setup_logging
from fastfetch.utils.speed_calculator import format_eta, format_size, format_speed

TERMINAL = {DownloadStatus.COMPLETED, DownloadStatus.FAILED, DownloadStatus.CANCELLED, DownloadStatus.PAUSED}


def _print_progress(m, ids: list[int]) -> None:
    parts = []
    for rid in ids:
        rec = m.record(rid)
        p = m.progress(rid)
        pct = f"{rec.progress:5.1f}%" if rec.progress is not None else "  ?  "
        extra = f" {format_speed(p.speed)} ETA {format_eta(p.eta)} [{p.active_connections}c]" if p and \
            rec.status in ACTIVE_STATUSES else ""
        parts.append(f"#{rid} {rec.status.value} {pct}{extra}")
    sys.stdout.write("\r" + " | ".join(parts)[:200].ljust(120))
    sys.stdout.flush()


async def _wait(m, ids: list[int]) -> int:
    while True:
        _print_progress(m, ids)
        recs = [m.record(i) for i in ids]
        if all(r.status in TERMINAL for r in recs) and not any(i in m.active_ids() for i in ids):
            break
        await asyncio.sleep(0.5)
    print()
    code = 0
    for r in recs:
        if r.status == DownloadStatus.COMPLETED:
            print(f"✓ #{r.id} {r.final_path} ({format_size(r.total_size)})" + (f"\n  SHA-256 {r.sha256}" if r.sha256 else ""))
        else:
            code = 1
            print(f"✗ #{r.id} {r.status.value}: {r.last_error or ''}")
    return code


async def cmd_download(args, settings: Settings) -> int:
    m = build_manager(settings)
    await m.start()
    ids = []
    try:
        for url in args.urls:
            kw = {"dest_dir": args.output, "connections": args.connections, "expected_sha256": args.sha256,
                  "filename": args.name, "allow_duplicate": True,
                  "speed_limit": args.limit * 1024 if args.limit else None}
            media = {k: v for k, v in (("quality", args.quality), ("audio_only", args.audio_only),
                                       ("convert_to", args.convert)) if v}
            if media:
                kw["media_options"] = media
            try:
                ids.append((await m.add(url, **{k: v for k, v in kw.items() if v is not None})).id)
            except FastFetchError as exc:
                print(f"✗ {url}: {exc.user_message()}")
        if not ids:
            return 1
        return await _wait(m, ids)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nStopping; unfinished downloads will resume next time.")
        return 130
    finally:
        await m.shutdown()


async def cmd_run(args, settings: Settings) -> int:
    m = build_manager(settings)
    await m.start()
    try:
        ids = [r.id for r in m.list() if r.status in (DownloadStatus.QUEUED, DownloadStatus.SCHEDULED)
               or r.status in ACTIVE_STATUSES]
        if not ids:
            print("The queue is empty.")
            return 0
        return await _wait(m, ids)
    finally:
        await m.shutdown()


async def cmd_analyze(args, settings: Settings) -> int:
    m = build_manager(settings)
    try:
        a = await m.analyze(args.url)
    except FastFetchError as exc:
        print(f"✗ {exc.user_message()}")
        return 1
    finally:
        await m.client.aclose()
    print(f"Engine:   {a.engine}\nCategory: {a.category}\nName:     {a.filename}\nSize:     {format_size(a.size)}")
    if a.engine == "fastcore":
        print(f"Type:     {a.content_type}\nRanges:   {'yes' if a.accept_ranges else 'no'}")
    else:
        info = a.media
        print(f"Title:    {info.title}\nSource:   {info.extractor} {info.uploader or ''}")
        for o in info.quality_options():
            size = format_size(o.est_size) if o.est_size else "unknown"
            print(f"  [{o.key:>5}] {o.label:24s} {'≈' if o.size_is_estimate else ' '}{size}")
    for w in a.warnings:
        print(f"⚠ {w}")
    return 0


def cmd_list(args, settings: Settings) -> int:
    from fastfetch.database.database import Database
    db = Database(app_data_dir() / "fastfetch.db")
    for r in db.list(status=args.status, search=args.search, order="newest"):
        print(f"#{r.id:<5} {r.status.value:11s} {format_size(r.total_size):>11s}  {r.category:16s} {r.display_name}")
    return 0


async def cmd_convert(args, settings: Settings) -> int:
    from fastfetch.media.ffmpeg_manager import FFmpegManager
    from fastfetch.media.formatforge import FormatForge
    try:
        out = await FormatForge(FFmpegManager(settings.ffmpeg_path, settings.ffprobe_path)).convert(
            Path(args.file), args.format)
    except FastFetchError as exc:
        print(f"✗ {exc.user_message()}")
        return 1
    print(f"✓ {out}")
    return 0


def cmd_diagnostics(args, settings: Settings) -> int:
    from fastfetch.media.ffmpeg_manager import FFmpegManager
    from fastfetch.utils.diagnostics import collect, format_report
    report = collect(FFmpegManager(settings.ffmpeg_path, settings.ffprobe_path))
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="fastfetch-cli", description="FastFetch command line")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("download", help="download one or more URLs")
    d.add_argument("urls", nargs="+")
    d.add_argument("-o", "--output", help="destination folder (default: by category)")
    d.add_argument("-c", "--connections", type=int, choices=(1, 2, 4, 8, 16))
    d.add_argument("--name", help="file name for a single download")
    d.add_argument("--sha256", help="expected SHA-256 checksum")
    d.add_argument("--limit", type=int, help="speed limit in KB/s")
    d.add_argument("--quality", help="media quality: best (plays anywhere), max, 1080, 720, ..., audio")
    d.add_argument("--audio-only", action="store_true")
    d.add_argument("--convert", help="convert a copy after download (mp3, mp4, ..., or share for WhatsApp/Telegram/Signal)")
    a = sub.add_parser("analyze", help="inspect a URL without downloading")
    a.add_argument("url")
    lst = sub.add_parser("list", help="show download history")
    lst.add_argument("--status", choices=[s.value for s in DownloadStatus])
    lst.add_argument("--search")
    sub.add_parser("run", help="process the saved queue")
    c = sub.add_parser("convert", help="convert a media file with FormatForge")
    c.add_argument("file")
    c.add_argument("format")
    g = sub.add_parser("diagnostics", help="show dependency and environment report")
    g.add_argument("--json", action="store_true")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.load()
    if not settings.responsible_use_accepted:
        from fastfetch import RESPONSIBLE_USE_SUMMARY
        print(RESPONSIBLE_USE_SUMMARY + "\n\nBy continuing you agree to these terms (shown once; see RESPONSIBLE_USE.md).\n",
              file=sys.stderr)
        settings.responsible_use_accepted = True
        try:
            settings.save()
        except OSError:
            pass
    setup_logging(app_data_dir() / "logs")
    if args.cmd == "list":
        return cmd_list(args, settings)
    if args.cmd == "diagnostics":
        return cmd_diagnostics(args, settings)
    fn = {"download": cmd_download, "analyze": cmd_analyze, "run": cmd_run, "convert": cmd_convert}[args.cmd]
    try:
        return asyncio.run(fn(args, settings))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
