#!/usr/bin/env bash
# Setup script for WSL2 Ubuntu: installs lightweight X11 mini-GUI stack,
# basic desktop test apps, Google Chrome, trycua cua-driver, and the
# agent-gui-terminal Python daemon environment.
set -euo pipefail

echo "[agui] Updating apt package lists..."
sudo apt-get update -qq

echo "[agui] Installing Xvfb, Openbox, x11vnc, noVNC, xdotool, scrot, AT-SPI, and basic test apps..."
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  xvfb \
  openbox \
  x11vnc \
  novnc \
  websockify \
  xdotool \
  scrot \
  xclip \
  wmctrl \
  dbus-x11 \
  at-spi2-core \
  fonts-dejavu-core \
  fonts-liberation \
  galculator \
  mousepad \
  pcmanfm \
  xfce4-terminal \
  feh \
  tint2 \
  papirus-icon-theme \
  gir1.2-gtk-3.0 \
  gnome-themes-extra \
  xterm \
  x11-apps \
  curl \
  ca-certificates \
  wget \
  jq \
  python3-venv \
  python3-pip

# Prevent gnome-keyring / gcr-prompter from ever popping host WSLg dialogs
systemctl --user mask gnome-keyring-daemon.service gnome-keyring-daemon.socket 2>/dev/null || true
# Keep systemd --user (and agui-daemon + mini-GUIs) alive after ephemeral wsl commands exit
sudo loginctl enable-linger "$USER" 2>/dev/null || true

if ! command -v google-chrome >/dev/null 2>&1 && ! command -v chromium >/dev/null 2>&1; then
  echo "[agui] Installing Google Chrome Stable (.deb)..."
  TMP_DEB="$(mktemp /tmp/google-chrome-XXXXXX.deb)"
  curl -fsSL "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb" -o "$TMP_DEB"
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$TMP_DEB"
  rm -f "$TMP_DEB"
else
  echo "[agui] Browser already installed: $(command -v google-chrome || command -v chromium)"
fi

if ! command -v cua-driver >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/cua-driver" ]; then
  echo "[agui] Installing trycua cua-driver (Rust X11/AT-SPI CUA engine)..."
  curl -fsSL "https://raw.githubusercontent.com/trycua/cua/main/libs/cua-driver/scripts/install.sh" \
    | bash -s -- --no-connect --no-test || echo "[agui] Warning: cua-driver install failed; xdotool/scrot fallback remains active."
else
  echo "[agui] cua-driver already installed."
fi

export PATH="$HOME/.local/bin:$PATH"

REPO_WSL_DIR="${1:-}"
VENV_DIR="$HOME/.agent-gui-terminal/venv"

if [ ! -d "$VENV_DIR" ]; then
  echo "[agui] Creating Python virtual environment at $VENV_DIR..."
  if command -v uv >/dev/null 2>&1; then
    uv venv "$VENV_DIR"
  else
    python3 -m venv "$VENV_DIR"
  fi
fi

if [ -n "$REPO_WSL_DIR" ] && [ -f "$REPO_WSL_DIR/pyproject.toml" ]; then
  echo "[agui] Installing agent-gui-terminal into WSL venv from $REPO_WSL_DIR..."
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV_DIR/bin/python" -e "$REPO_WSL_DIR[dev]"
  else
    "$VENV_DIR/bin/pip" install -q -e "$REPO_WSL_DIR[dev]"
  fi
fi

mkdir -p "$HOME/.agent-gui-terminal/profiles/master" "$HOME/.agent-gui-terminal/sessions" "$HOME/.agent-gui-terminal/logs"

echo "[agui] WSL2 setup complete!"
echo "  Xvfb:        $(command -v Xvfb)"
echo "  Openbox:     $(command -v openbox)"
echo "  x11vnc:      $(command -v x11vnc)"
echo "  noVNC:       /usr/share/novnc"
echo "  xdotool:     $(command -v xdotool)"
echo "  scrot:       $(command -v scrot)"
echo "  Browser:     $(command -v google-chrome || command -v chromium || echo none)"
echo "  cua-driver:  $(command -v cua-driver || echo "$HOME/.local/bin/cua-driver")"
echo "  Apps:        galculator, mousepad, xterm, xcalc, xclock"
