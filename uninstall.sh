#!/bin/bash
# Remove FastFetch from this Mac / Linux PC.
#
#   ./uninstall.sh            remove the app environment, launchers and browser registration
#   ./uninstall.sh --purge    also delete settings, download history, logs and saved sign-ins
#   ./uninstall.sh -y         don't ask for confirmation
#
# Never touches the files you downloaded, the project source, Python or FFmpeg.

set -eu
ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV="$ROOT/.venv"
PURGE=0; YES=0
while [ $# -gt 0 ]; do
    case "$1" in
        --purge) PURGE=1 ;;
        -y|--yes) YES=1 ;;
        -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1 (see --help)"; exit 2 ;;
    esac
    shift
done

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !\033[0m %s\n' "$*"; }

if [ "$(uname -s)" = Darwin ]; then
    DATA="$HOME/Library/Application Support/FastFetch"
else
    DATA="${XDG_CONFIG_HOME:-$HOME/.config}/fastfetch"
fi

if [ "$YES" = 0 ]; then
    echo "This removes FastFetch's environment (.venv), launchers and browser registration."
    [ "$PURGE" = 1 ] && echo "It also DELETES your settings, download history and logs in: $DATA"
    echo "Downloaded files are kept."
    printf 'Continue? [y/N] '; read -r reply </dev/tty || reply=""
    case "$reply" in y|Y|yes|YES) ;; *) echo "Cancelled."; exit 0 ;; esac
fi

if pgrep -f "fastfetch.main" >/dev/null 2>&1; then
    warn "FastFetch is running; quitting it (running downloads resume if you reinstall)."
    pkill -f "fastfetch.main" || true
    sleep 1
fi

say "Removing browser registration"
if [ -x "$VENV/bin/python" ]; then
    (cd "$ROOT" && "$VENV/bin/python" -m fastfetch.browser.install_native_host --uninstall) >/dev/null 2>&1 || true
fi
for d in "$HOME/Library/Application Support/Google/Chrome" "$HOME/Library/Application Support/Microsoft Edge" \
         "$HOME/Library/Application Support/Chromium" "$HOME/Library/Application Support/BraveSoftware/Brave-Browser" \
         "$HOME/.config/google-chrome" "$HOME/.config/microsoft-edge" "$HOME/.config/chromium" \
         "$HOME/.config/BraveSoftware/Brave-Browser"; do
    rm -f "$d/NativeMessagingHosts/com.fastfetch.native.json"
done
ok "Browser registration removed (remove the extension itself from the browser's extensions page)"

say "Removing launchers"
rm -rf "$HOME/Applications/FastFetch.app"
rm -f "$HOME/.local/share/applications/fastfetch.desktop"
if [ -L "$HOME/.local/bin/fastfetch" ]; then rm -f "$HOME/.local/bin/fastfetch"; fi
ok "Launchers removed"

if [ "$PURGE" = 1 ] && [ -x "$VENV/bin/python" ]; then
    say "Removing saved sign-ins from the system keychain"
    (cd "$ROOT" && "$VENV/bin/python" - <<'EOF'
from fastfetch.database.database import Database
from fastfetch.config.settings import app_data_dir
from fastfetch.utils.credentials import CredentialStore
db_path = app_data_dir() / "fastfetch.db"
if db_path.exists():
    store = CredentialStore()
    for rec in Database(db_path).list():
        store.delete(f"download:{rec.id}")
EOF
    ) >/dev/null 2>&1 || true
    ok "Saved sign-ins removed"
fi

say "Removing the Python environment"
rm -rf "$VENV" "$ROOT/.install-state" "$ROOT/.pytest_cache"
find "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
ok ".venv removed"

if [ "$PURGE" = 1 ]; then
    say "Deleting settings, history and logs"
    rm -rf "$DATA"
    ok "Removed $DATA"
else
    echo "   Your settings and history were kept in: $DATA  (use --purge to delete them)"
fi

echo
ok "FastFetch was uninstalled. Python and FFmpeg were left installed (other apps may use them)."
echo "   To delete the program completely, also delete this folder: $ROOT"
