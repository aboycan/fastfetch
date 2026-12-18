#!/bin/bash
# Launch FastFetch (macOS / Linux).
#
#   ./fastfetch.sh                    open the app (or bring the running one to the front)
#   ./fastfetch.sh --add <URL>        hand a link to FastFetch
#   ./fastfetch.sh --foreground       open the app but stay attached to the terminal (debugging)
#   ./fastfetch.sh cli <command> ...  command line, e.g.  ./fastfetch.sh cli download <URL>
#
# Started from a terminal, the app runs in the background: the prompt comes back at once and
# closing the terminal does not stop downloads. "cli" commands stay in the foreground.

SOURCE="$0"
while [ -L "$SOURCE" ]; do  # follow the ~/.local/bin/fastfetch symlink back to the project
    DIR="$(cd "$(dirname "$SOURCE")" && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    case "$SOURCE" in /*) ;; *) SOURCE="$DIR/$SOURCE" ;; esac
done
ROOT="$(cd "$(dirname "$SOURCE")" && pwd)"
PY="$ROOT/.venv/bin/python"

if [ ! -x "$PY" ]; then
    echo "FastFetch is not installed yet. Run:  $ROOT/install.sh" >&2
    command -v osascript >/dev/null 2>&1 && osascript -e \
        "display alert \"FastFetch is not installed\" message \"Open Terminal and run: $ROOT/install.sh\"" >/dev/null 2>&1
    exit 1
fi
# Finder/Launchpad start apps with a minimal PATH; make Homebrew tools (ffmpeg) visible.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$ROOT" || exit 1

BACKGROUND=0
# No terminal means Finder/Launchpad or a desktop entry: stay attached so the system tracks the app.
if [ -t 0 ] || [ -t 1 ] || [ -t 2 ]; then BACKGROUND=1; fi
[ "${1:-}" = cli ] && BACKGROUND=0
if [ "${1:-}" = --foreground ]; then BACKGROUND=0; shift; fi
for arg in "$@"; do
    case "$arg" in -h|--help|--version) BACKGROUND=0 ;; esac
done
[ "$BACKGROUND" = 1 ] || exec "$PY" -m fastfetch.main "$@"

# Start the app in its own session (macOS has no setsid command), then watch it for a moment
# so that a failed start is reported here instead of disappearing into the log.
exec "$PY" - "$@" <<'EOF'
import subprocess
import sys

from fastfetch.config.settings import app_data_dir

log_path = app_data_dir() / "logs" / "launcher.log"
log_path.parent.mkdir(parents=True, exist_ok=True)
with open(log_path, "ab") as log:
    start = log.tell()
    app = subprocess.Popen([sys.executable, "-m", "fastfetch.main", *sys.argv[1:]],
                           stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
try:
    code = app.wait(timeout=1)
except subprocess.TimeoutExpired:
    print(f"FastFetch is running in the background (PID {app.pid}).")
    code = 0
else:
    if code:
        with open(log_path, "rb") as log:
            log.seek(start)
            sys.stderr.write(log.read().decode(errors="replace"))
        print(f"FastFetch could not start (exit code {code}). Log: {log_path}", file=sys.stderr)
    else:
        print("FastFetch is already running.")
sys.exit(code)
EOF
