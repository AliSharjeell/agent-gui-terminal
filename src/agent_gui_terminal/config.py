"""Configuration and path helpers for agent-gui-terminal."""

from __future__ import annotations

import os
import platform
from pathlib import Path

DAEMON_HOST = os.environ.get("AGUI_HOST", "127.0.0.1")
DAEMON_PORT = int(os.environ.get("AGUI_PORT", "7800"))
DAEMON_URL = os.environ.get("AGUI_URL", f"http://{DAEMON_HOST}:{DAEMON_PORT}")

WSL_DISTRO = os.environ.get("AGUI_WSL_DISTRO", "Ubuntu")

# Display / port ranges
MASTER_DISPLAY = 100
FIRST_WORKER_DISPLAY = 101
MAX_DISPLAY = 199

VNC_BASE_PORT = 5900      # :100 -> 6000, :101 -> 6001
NOVNC_BASE_PORT = 6080    # :100 -> 6080, :101 -> 6081
CDP_BASE_PORT = 9220      # :100 -> 9220, :101 -> 9221

DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 800
DEFAULT_DEPTH = 24
DEFAULT_LEASE_TTL_SECONDS = 1800  # 30 min idle lease timeout unless renewed


def is_windows() -> bool:
    return platform.system().lower() == "windows"


def get_data_dir() -> Path:
    """Return persistent state directory (~/.agent-gui-terminal)."""
    override = os.environ.get("AGUI_DATA_DIR")
    base = Path(override) if override else Path.home() / ".agent-gui-terminal"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_profiles_dir() -> Path:
    d = get_data_dir() / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_master_profile_dir() -> Path:
    d = get_profiles_dir() / "master"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_sessions_dir() -> Path:
    d = get_data_dir() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_logs_dir() -> Path:
    d = get_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_state_file() -> Path:
    return get_data_dir() / "state.json"


def get_lock_file() -> Path:
    return get_data_dir() / "state.lock"


def display_to_vnc_port(display_num: int) -> int:
    return VNC_BASE_PORT + display_num


def display_to_novnc_port(display_num: int) -> int:
    return NOVNC_BASE_PORT + (display_num - MASTER_DISPLAY)


def display_to_cdp_port(display_num: int) -> int:
    return CDP_BASE_PORT + (display_num - MASTER_DISPLAY)
