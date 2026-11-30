#!/usr/bin/env bash
# Native macOS setup script:
#  1. Installs the native macOS `agui` CLI + `agui-mcp` + optional native trycua `cua-driver`
#  2. Builds & starts the lightweight Linux Xvfb/Openbox/noVNC/Chrome container via Docker/OrbStack/Colima
#     so multiple isolated mini-GUIs run with zero macOS mouse interference and persistent master logins.
set -euo pipefail

REPO_DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
VENV_DIR="$HOME/.agent-gui-terminal/venv"
DATA_DIR="$HOME/.agent-gui-terminal/container-data"

echo "[agui] Setting up native macOS CLI..."
mkdir -p "$HOME/.local/bin" "$DATA_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[agui] python3 not found. Install via Homebrew: brew install python"
  exit 1
fi

if [ ! -d "$VENV_DIR" ]; then
  python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install -q --upgrade pip
"$VENV_DIR/bin/pip" install -q -e "$REPO_DIR"

ln -sf "$VENV_DIR/bin/agui" "$HOME/.local/bin/agui"
ln -sf "$VENV_DIR/bin/agui-mcp" "$HOME/.local/bin/agui-mcp"

if ! command -v cua-driver >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/cua-driver" ]; then
  echo "[agui] Installing native macOS trycua cua-driver..."
  curl -fsSL "https://raw.githubusercontent.com/trycua/cua/main/libs/cua-driver/scripts/install.sh" \
    | bash -s -- --no-connect --no-test || true
fi

if command -v docker >/dev/null 2>&1; then
  echo "[agui] Building agent-gui-terminal lightweight X11 runtime image..."
  docker build -t agent-gui-terminal:latest -f "$REPO_DIR/docker/Dockerfile" "$REPO_DIR"

  docker rm -f agent-gui-terminal >/dev/null 2>&1 || true
  echo "[agui] Starting agent-gui-terminal container on 127.0.0.1:7800 (noVNC 6080-6100, CDP 9220-9240)..."
  docker run -d \
    --name agent-gui-terminal \
    --restart unless-stopped \
    --shm-size=2g \
    -p 127.0.0.1:7800:7800 \
    -p 127.0.0.1:6080-6100:6080-6100 \
    -p 127.0.0.1:9220-9240:9220-9240 \
    -v "$DATA_DIR:/root/.agent-gui-terminal" \
    agent-gui-terminal:latest
  echo "[agui] macOS multi-GUI runtime is live at http://127.0.0.1:7800"
else
  echo "[agui] Docker/OrbStack/Colima not found."
  echo "       Install OrbStack (brew install --cask orbstack) or Colima (brew install colima docker) and re-run 'agui setup'."
fi

echo "[agui] macOS setup complete! Ensure ~/.local/bin is in your PATH."
