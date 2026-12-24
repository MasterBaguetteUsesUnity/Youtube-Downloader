#!/usr/bin/env bash
# YTGrab installer for Ubuntu / Debian.   Usage: bash ubuntu/install.sh [--no-gui]
set -euo pipefail
cd "$(dirname "$0")/.."

NO_GUI=0
[ "${1:-}" = "--no-gui" ] && NO_GUI=1

echo "=============================================="
echo "  YTGrab installer - Ubuntu / Debian"
echo "=============================================="

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null 2>&1 || { echo "Need root or sudo to install packages."; exit 1; }
    SUDO="sudo"
fi

PKGS=(python3 python3-venv python3-pip ffmpeg curl unzip)
[ "$NO_GUI" -eq 0 ] && PKGS+=(python3-tk)
echo "-> apt packages: ${PKGS[*]}"
$SUDO apt-get update
$SUDO apt-get install -y "${PKGS[@]}"

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "!! Python 3.10+ is required (Ubuntu 22.04 or newer)."; exit 1; }

echo "-> Python virtual environment (.venv-linux) + yt-dlp"
python3 -m venv .venv-linux
# shellcheck disable=SC1091
. .venv-linux/bin/activate
pip install --upgrade pip
pip install --upgrade -r requirements.txt

# Deno: the JavaScript runtime yt-dlp needs for full YouTube support.
if command -v deno >/dev/null 2>&1 || [ -x "$HOME/.deno/bin/deno" ] || [ -x "$HOME/.local/bin/deno" ]; then
    echo "[ok] Deno already installed"
else
    echo "-> Installing Deno into ~/.local/bin"
    case "$(uname -m)" in
        x86_64)         TARGET="x86_64-unknown-linux-gnu" ;;
        aarch64|arm64)  TARGET="aarch64-unknown-linux-gnu" ;;
        *)              TARGET="" ;;
    esac
    TMP="$(mktemp -d)"
    if [ -n "$TARGET" ] \
       && curl -fsSL "https://github.com/denoland/deno/releases/latest/download/deno-${TARGET}.zip" -o "$TMP/deno.zip" \
       && unzip -oq "$TMP/deno.zip" -d "$TMP"; then
        mkdir -p "$HOME/.local/bin"
        install -m 755 "$TMP/deno" "$HOME/.local/bin/deno"
        echo "[ok] Deno installed"
    else
        echo "!! Could not install Deno automatically."
        echo "   Do it by hand:  curl -fsSL https://deno.land/install.sh | sh"
    fi
    rm -rf "$TMP"
fi

chmod +x ubuntu/run.sh ubuntu/install.sh
echo
echo "---------------- Setup check ----------------"
python ytgrab.py --doctor || true
echo "---------------------------------------------"
echo
echo "Done.  GUI:   ./ubuntu/run.sh"
echo "       CLI:   ./ubuntu/run.sh 'https://youtu.be/VIDEOID' -f mp3"
