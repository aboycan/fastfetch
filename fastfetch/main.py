"""FastFetch entry point (FastFetch.exe on Windows, FastFetch.app on macOS).

    FastFetch.exe                     start the desktop app (or focus the running one)
    FastFetch.exe --add URL [URL...]  hand links to the running app, starting it if needed
    FastFetch.exe cli <command> ...   command-line interface (see fastfetch/cli.py)
"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "cli":
        from fastfetch.cli import main as cli_main
        return cli_main(argv[1:])
    ap = argparse.ArgumentParser(prog="FastFetch", description="FastFetch - Download Faster. Download Smarter.")
    ap.add_argument("--add", action="append", default=[], metavar="URL", help="add a URL (repeatable)")
    ap.add_argument("--version", action="store_true")
    args, _unknown = ap.parse_known_args(argv)
    if args.version:
        from fastfetch import __version__
        print(f"FastFetch {__version__}")
        return 0

    from fastfetch.browser.ipc import send_to_running_instance
    if send_to_running_instance({"action": "ping"}, timeout=2) is not None:
        if args.add:
            for url in args.add:
                send_to_running_instance({"action": "add", "url": url, "source": "command line"})
        else:
            send_to_running_instance({"action": "show"})
        return 0

    try:
        import PySide6  # noqa: F401
    except ImportError:
        print("The FastFetch desktop interface needs PySide6:  pip install PySide6\n"
              "Without it you can use the command line:      python -m fastfetch.cli download <URL>",
              file=sys.stderr)
        return 2
    from fastfetch.gui.app import run_gui
    return run_gui(args.add)


if __name__ == "__main__":
    sys.exit(main())
