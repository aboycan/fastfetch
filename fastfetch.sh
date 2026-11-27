#!/bin/bash
# Launch FastFetch (macOS / Linux).
#
#   ./fastfetch.sh                    open the app (or bring the running one to the front)
#   ./fastfetch.sh --add <URL>        hand a link to FastFetch
#   ./fastfetch.sh cli <command> ...  command line, e.g.  ./fastfetch.sh cli download <URL>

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
cd "$ROOT" && exec "$PY" -m fastfetch.main "$@"
