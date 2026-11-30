#!/usr/bin/env bash
# Native Linux setup script (Ubuntu/Debian/Fedora/Arch): installs Xvfb, Openbox,
# x11vnc, noVNC, xdotool, scrot, AT-SPI, basic test apps, Chrome/Chromium,
# trycua cua-driver, and the agui CLI + daemon.
set -euo pipefail

REPO_DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"

if command -v apt-get >/dev/null 2>&1; then
  echo "[agui] Detected Debian/Ubuntu (apt)"
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    xvfb openbox x11vnc novnc websockify xdotool scrot xclip wmctrl \
    dbus-x11 at-spi2-core fonts-dejavu-core fonts-liberation \
    galculator mousepad pcmanfm xfce4-terminal feh tint2 papirus-icon-theme gnome-themes-extra \
    xterm x11-apps curl ca-certificates jq python3-venv python3-pip
  if ! command -v google-chrome >/dev/null 2>&1 && ! command -v chromium >/dev/null 2>&1; then
    TMP_DEB="$(mktemp /tmp/google-chrome-XXXXXX.deb)"
    curl -fsSL "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb" -o "$TMP_DEB"
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$TMP_DEB"
    rm -f "$TMP_DEB"
  fi
elif command -v dnf >/dev/null 2>&1; then
  echo "[agui] Detected Fedora/RHEL (dnf)"
  sudo dnf install -y \
    xorg-x11-server-Xvfb openbox x11vnc novnc python3-websockify xdotool scrot \
    xclip wmctrl dbus-x11 at-spi2-core galculator mousepad xterm chromium curl jq python3-pip
elif command -v pacman >/dev/null 2>&1; then
  echo "[agui] Detected Arch Linux (pacman)"
  sudo pacman -Sy --noconfirm \
    xorg-server-xvfb openbox x11vnc websockify xdotool scrot xclip wmctrl \
    at-spi2-core galculator mousepad xterm chromium curl jq python-pip
else
  echo "[agui] Unsupported package manager. Please install: xvfb openbox x11vnc novnc websockify xdotool scrot xclip wmctrl at-spi2-core chromium."
fi

if ! command -v cua-driver >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/cua-driver" ]; then
  echo "[agui] Installing trycua cua-driver..."
  curl -fsSL "https://raw.githubusercontent.com/trycua/cua/main/libs/cua-driver/scripts/install.sh" \
    | bash -s -- --no-connect --no-test || echo "[agui] Warning: cua-driver install skipped; xdotool/scrot active."
fi

VENV_DIR="$HOME/.agent-gui-terminal/venv"
if [ ! -d "$VENV_DIR" ]; then
  python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install -q --upgrade pip
"$VENV_DIR/bin/pip" install -q -e "$REPO_DIR"

mkdir -p "$HOME/.local/bin"
ln -sf "$VENV_DIR/bin/agui" "$HOME/.local/bin/agui"
ln -sf "$VENV_DIR/bin/agui-daemon" "$HOME/.local/bin/agui-daemon"
ln -sf "$VENV_DIR/bin/agui-mcp" "$HOME/.local/bin/agui-mcp"
sudo loginctl enable-linger "$USER" 2>/dev/null || true

echo "[agui] Native Linux setup complete! Ensure ~/.local/bin is in your PATH."
echo "[agui] Run: agui health && agui spawn --agent demo"
