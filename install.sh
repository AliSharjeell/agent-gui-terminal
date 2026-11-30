#!/usr/bin/env bash
# Universal single-line installer for native Linux and macOS:
#   curl -fsSL https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.sh | bash
set -euo pipefail

REPO_URL="${AGUI_REPO_URL:-https://github.com/AliSharjeell/agent-gui-terminal.git}"
INSTALL_DIR="${AGUI_INSTALL_DIR:-$HOME/.agent-gui-terminal/src}"

echo "[agui] Installing agent-gui-terminal ($(uname -s))..."

if [ -d "$INSTALL_DIR/.git" ]; then
  git -C "$INSTALL_DIR" pull --ff-only
else
  mkdir -p "$(dirname "$INSTALL_DIR")"
  git clone "$REPO_URL" "$INSTALL_DIR"
fi

case "$(uname -s)" in
  Linux*)
    bash "$INSTALL_DIR/scripts/linux_setup.sh" "$INSTALL_DIR"
    ;;
  Darwin*)
    bash "$INSTALL_DIR/scripts/macos_setup.sh" "$INSTALL_DIR"
    ;;
  *)
    echo "[agui] Unsupported OS: $(uname -s). On Windows, run install.ps1 in PowerShell."
    exit 1
    ;;
esac

echo ""
echo "[agui] Done! Try:"
echo "  agui health"
echo "  agui master"
echo "  agui spawn --agent demo"
echo "  agui view"
