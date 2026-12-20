#!/usr/bin/env bash
# macOS setup script:
#   Default: Installs native macOS `agui` CLI + `agui-mcp` + native trycua `cua-driver`,
#            and optionally starts the lightweight Linux X11 Docker container when Docker is installed.
#   --native: Runs agui-daemon natively on macOS (no Docker required) with Xcode, iOS Simulator,
#             CoreGraphics/cua-driver fast CUA, and optional OpenBUA Chrome-for-Testing bundle.
set -euo pipefail

NATIVE_ONLY=false
REPO_DIR=""
for arg in "$@"; do
  if [[ "$arg" == "--native" ]]; then
    NATIVE_ONLY=true
  elif [[ -z "$REPO_DIR" ]]; then
    REPO_DIR="$arg"
  fi
done
REPO_DIR="${REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
VENV_DIR="$HOME/.agent-gui-terminal/venv"
DATA_DIR="$HOME/.agent-gui-terminal/container-data"

echo "[agui] Setting up native macOS CLI..."
mkdir -p "$HOME/.local/bin" "$DATA_DIR" "$HOME/.agent-gui-terminal/logs"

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
ln -sf "$VENV_DIR/bin/agui-daemon" "$HOME/.local/bin/agui-daemon"

if ! command -v cua-driver >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/cua-driver" ]; then
  echo "[agui] Installing native macOS trycua cua-driver (Rust binary)..."
  curl -fsSL "https://raw.githubusercontent.com/trycua/cua/main/libs/cua-driver/scripts/install.sh" \
    | bash -s -- --no-connect --no-test || true
fi

if [[ "$NATIVE_ONLY" == "true" ]]; then
  echo "[agui] Native macOS CUA mode ready!"
  echo "       - Grant Terminal/iTerm Accessibility & Screen Recording permissions in System Settings."
  echo "       - Start daemon: agui daemon  (or ssh-control from BUABot via macos-native / macos-wsm)."
  if command -v xcrun >/dev/null 2>&1; then
    echo "       - Xcode / iOS Simulator detected: $(xcrun simctl list devices available | grep -c 'iPhone' || true) iPhone simulator(s)."
  fi
  exit 0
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
  echo "[agui] Docker not found — you can run native macOS mode directly with: bash scripts/macos_setup.sh --native"
fi

echo "[agui] macOS setup complete! Ensure ~/.local/bin is in your PATH."
