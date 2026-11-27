#!/bin/bash
# FastFetch installer for macOS and Linux.
#
#   ./install.sh                 install everything FastFetch needs, then add a launcher
#   ./install.sh --dev           also install test/build tools and run the test suite
#   ./install.sh --no-ffmpeg     skip FFmpeg (media merging/conversion will be unavailable)
#   ./install.sh --extension-id <id>   also register the Chrome/Edge browser extension
#   ./install.sh -y              don't ask before installing system packages
#   ./install.sh --dry-run       show what would be done
#
# Needs an internet connection: it downloads Python packages (about 500 MB,
# mostly the Qt interface library) and, if missing, Python and FFmpeg.
# Safe to run again: it repairs or updates an existing installation.
# Written for bash 3.2, the version macOS ships.

set -eu

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV="$ROOT/.venv"
STATE="$ROOT/.install-state"
MIN_MINOR=12

DEV=0; FFMPEG=1; YES=0; DRY=0; EXT_ID=""
while [ $# -gt 0 ]; do
    case "$1" in
        --dev) DEV=1 ;;
        --no-ffmpeg) FFMPEG=0 ;;
        -y|--yes) YES=1 ;;
        --dry-run) DRY=1 ;;
        --extension-id) shift; EXT_ID="${1:-}" ;;
        -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1 (see --help)"; exit 2 ;;
    esac
    shift
done

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m ✗ %s\033[0m\n' "$*"; exit 1; }
run()  { if [ "$DRY" = 1 ]; then echo "   [dry-run] $*"; else "$@"; fi; }
remember() { [ "$DRY" = 1 ] || echo "$1" >> "$STATE"; }
confirm() {
    [ "$YES" = 1 ] && return 0
    printf '%s [Y/n] ' "$1"; read -r reply </dev/tty || reply=""
    case "$reply" in n|N|no|NO) return 1 ;; *) return 0 ;; esac
}

OS="$(uname -s)"
case "$OS" in Darwin|Linux) ;; *) die "Unsupported system '$OS'. On Windows run install.cmd." ;; esac
[ "$DRY" = 1 ] || : > "$STATE"

say "Checking the internet connection (needed during installation)"
if [ "$DRY" = 0 ]; then
    if curl -fsS --max-time 15 -o /dev/null https://pypi.org/simple/pip/ 2>/dev/null; then
        ok "Connected"
    else
        die "Cannot reach https://pypi.org. An internet connection is required to install FastFetch (it downloads about 500 MB of packages). Check your connection or proxy (HTTPS_PROXY), then run ./install.sh again."
    fi
fi

# --------------------------------------------------------------- 1. Python 3.12+
python_ok() {
    "$1" -c "import sys; sys.exit(0 if sys.version_info >= (3, $MIN_MINOR) else 1)" >/dev/null 2>&1
}
find_python() {
    for c in python3.14 python3.13 python3.12 python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
        if command -v "$c" >/dev/null 2>&1 && python_ok "$c"; then command -v "$c"; return 0; fi
    done
    return 1
}
have_brew() { command -v brew >/dev/null 2>&1 || [ -x /opt/homebrew/bin/brew ] || [ -x /usr/local/bin/brew ]; }
brew_cmd() {
    if command -v brew >/dev/null 2>&1; then echo brew
    elif [ -x /opt/homebrew/bin/brew ]; then echo /opt/homebrew/bin/brew
    else echo /usr/local/bin/brew; fi
}
linux_install() {  # linux_install <apt packages> <dnf packages>
    if command -v apt-get >/dev/null 2>&1; then run sudo apt-get update -qq && run sudo apt-get install -y $1
    elif command -v dnf >/dev/null 2>&1; then run sudo dnf install -y $2
    elif command -v pacman >/dev/null 2>&1; then run sudo pacman -S --noconfirm $2
    else return 1; fi
}

say "Checking Python (3.$MIN_MINOR or newer)"
PY="$(find_python || true)"
if [ -z "$PY" ]; then
    warn "Python 3.$MIN_MINOR+ was not found."
    if [ "$OS" = Darwin ]; then
        have_brew || die "Install Homebrew from https://brew.sh (or Python from https://www.python.org/downloads/), then run ./install.sh again."
        confirm "Install Python 3.12 with Homebrew?" || die "Python is required."
        run "$(brew_cmd)" install python@3.12
    else
        confirm "Install Python 3.12 with your package manager (needs sudo)?" || die "Python is required."
        linux_install "python3.12 python3.12-venv" "python3.12" || die "Install Python 3.12+ manually, then run ./install.sh again."
    fi
    PY="$(find_python || true)"
    [ -n "$PY" ] || [ "$DRY" = 1 ] || die "Python 3.$MIN_MINOR+ is still not available."
    PY="${PY:-python3}"
fi
ok "Using $("$PY" --version 2>&1) at $PY"

# --------------------------------------------------------------- 2. virtual environment + packages
say "Setting up the Python environment in .venv"
if [ -x "$VENV/bin/python" ] && ! python_ok "$VENV/bin/python"; then
    warn "Existing .venv uses an old Python; recreating it."
    run rm -rf "$VENV"
fi
if [ ! -x "$VENV/bin/python" ]; then
    run "$PY" -m venv "$VENV" || die "Could not create the virtual environment. On Debian/Ubuntu: sudo apt install python3-venv"
fi
remember "venv $VENV"
REQ="$ROOT/requirements.txt"
[ "$DEV" = 1 ] && REQ="$ROOT/requirements-dev.txt"
# pip prints "Cache entry deserialization failed" for every cache entry an older
# pip version wrote. Hide that noise, and clear the stale cache once so it stops.
pip_install() {
    if [ "$DRY" = 1 ]; then echo "   [dry-run] pip install $*"; return 0; fi
    errlog="$(mktemp)"
    rc=0
    "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check "$@" 2>"$errlog" || rc=$?
    grep -v "Cache entry deserialization failed" "$errlog" >&2 || true
    if grep -q "Cache entry deserialization failed" "$errlog"; then
        "$VENV/bin/python" -m pip cache purge >/dev/null 2>&1 && ok "Cleared pip's outdated download cache"
    fi
    rm -f "$errlog"
    return $rc
}
pip_install --upgrade pip
pip_install --upgrade -r "$REQ" || die "Package installation failed (see the messages above)."
ok "Python packages installed"

# --------------------------------------------------------------- 3. FFmpeg
ffmpeg_found() {
    command -v ffmpeg >/dev/null 2>&1 || [ -x /opt/homebrew/bin/ffmpeg ] || [ -x /usr/local/bin/ffmpeg ]
}
if [ "$FFMPEG" = 1 ]; then
    say "Checking FFmpeg (merges video/audio and converts media)"
    if ffmpeg_found; then
        ok "FFmpeg is installed"
    elif [ "$OS" = Darwin ] && have_brew && confirm "Install FFmpeg with Homebrew?"; then
        run "$(brew_cmd)" install ffmpeg && ok "FFmpeg installed"
    elif [ "$OS" = Linux ] && confirm "Install FFmpeg with your package manager (needs sudo)?"; then
        linux_install ffmpeg ffmpeg && ok "FFmpeg installed" || warn "Could not install FFmpeg automatically."
    else
        warn "FFmpeg not installed: ordinary downloads work; high-quality media merging and conversion won't."
    fi
fi

# --------------------------------------------------------------- 4. launchers
say "Creating launchers"
run chmod +x "$ROOT/fastfetch.sh" "$ROOT/uninstall.sh"
if [ "$OS" = Darwin ]; then
    APP="$HOME/Applications/FastFetch.app"
    run mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
    if [ "$DRY" = 0 ]; then
        cat > "$APP/Contents/MacOS/FastFetch" <<EOF
#!/bin/bash
exec "$ROOT/fastfetch.sh" "\$@"
EOF
        chmod +x "$APP/Contents/MacOS/FastFetch"
        cp "$ROOT/fastfetch/gui/resources/fastfetch.icns" "$APP/Contents/Resources/FastFetch.icns"
        cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>FastFetch</string>
  <key>CFBundleIdentifier</key><string>com.fastfetch.launcher</string>
  <key>CFBundleExecutable</key><string>FastFetch</string>
  <key>CFBundleIconFile</key><string>FastFetch</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF
    fi
    remember "app $APP"
    ok "FastFetch.app added to ~/Applications (find it with Spotlight or Launchpad)"
else
    DESKTOP="$HOME/.local/share/applications/fastfetch.desktop"
    run mkdir -p "$(dirname "$DESKTOP")"
    if [ "$DRY" = 0 ]; then
        cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=FastFetch
Comment=Download Faster. Download Smarter.
Exec="$ROOT/fastfetch.sh" %U
Icon=$ROOT/fastfetch/gui/resources/fastfetch.png
Categories=Network;FileTransfer;
Terminal=false
EOF
    fi
    remember "desktop $DESKTOP"
    ok "FastFetch added to your application menu"
fi
BIN="$HOME/.local/bin"
if [ -d "$BIN" ] || run mkdir -p "$BIN"; then
    run ln -sf "$ROOT/fastfetch.sh" "$BIN/fastfetch"
    remember "link $BIN/fastfetch"
    case ":$PATH:" in *":$BIN:"*) ok "Command 'fastfetch' available in Terminal" ;;
        *) warn "Add $BIN to your PATH to use the 'fastfetch' command (or run ./fastfetch.sh)." ;; esac
fi

# --------------------------------------------------------------- 5. browser extension (optional)
if [ -n "$EXT_ID" ]; then
    say "Registering the browser extension"
    run "$VENV/bin/python" -m fastfetch.browser.install_native_host --install --extension-id "$EXT_ID"
    remember "browser-host"
fi

# --------------------------------------------------------------- 6. verify
say "Checking the installation"
if [ "$DRY" = 0 ]; then
    (cd "$ROOT" && "$VENV/bin/python" -m fastfetch.cli diagnostics) || warn "Diagnostics reported a problem."
    if [ "$DEV" = 1 ]; then
        say "Running the test suite"
        (cd "$ROOT" && "$VENV/bin/python" -m pytest -q) || die "Some tests failed."
    fi
fi

echo
ok "FastFetch is installed."
echo "   Start it with:   ./fastfetch.sh   (or open FastFetch from your applications)"
echo "   Remove it with:  ./uninstall.sh"
