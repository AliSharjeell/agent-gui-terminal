#!/usr/bin/env bash
# Start agui-daemon cleanly inside WSL2 or native Linux.
set -euo pipefail

export PATH="$HOME/.local/bin:$HOME/.agent-gui-terminal/venv/bin:$PATH"
mkdir -p "$HOME/.agent-gui-terminal/logs"

if curl -fsS http://127.0.0.1:${AGUI_PORT:-7800}/api/health >/dev/null 2>&1; then
  echo "[agui] daemon already running on :${AGUI_PORT:-7800}"
  exit 0
fi

exec "$HOME/.agent-gui-terminal/venv/bin/agui-daemon" >> "$HOME/.agent-gui-terminal/logs/daemon.log" 2>&1
