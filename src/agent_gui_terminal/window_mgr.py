"""Hyprland-style tiling and fullscreen window manager on top of X11/Openbox + wmctrl.

Gives CUA agents deterministic, zero-overlap multi-window layouts with clean
Hyprland-style gaps while preserving one-command fullscreen toggle for dense
web apps that need the full 1280x800 viewport.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
from typing import Any, Literal

WindowAction = Literal[
    "tile",
    "fullscreen",
    "unfullscreen",
    "maximize",
    "left",
    "right",
    "focus",
    "close",
]

# Panel/chrome window titles that must never be moved or tiled
IGNORED_TITLES = {"agui_topbar", "agui_dock", "tint2", "Desktop"}


def compute_tile_rects(
    count: int,
    width: int = 1280,
    height: int = 800,
    *,
    top_margin: int = 32,
    bottom_margin: int = 68,
    gap: int = 10,
) -> list[tuple[int, int, int, int]]:
    """Compute Hyprland-style master-stack / grid (x, y, w, h) rectangles with clean gaps."""
    if count <= 0:
        return []

    x0 = gap
    y0 = top_margin
    usable_w = max(200, width - 2 * gap)
    usable_h = max(200, height - top_margin - bottom_margin)

    if count == 1:
        return [(x0, y0, usable_w, usable_h)]

    if count == 2:
        half_w = (usable_w - gap) // 2
        return [
            (x0, y0, half_w, usable_h),
            (x0 + half_w + gap, y0, usable_w - half_w - gap, usable_h),
        ]

    if count == 3:
        # Classic Hyprland master-stack: 55% master on left, 2 stacked on right
        master_w = int((usable_w - gap) * 0.56)
        stack_w = usable_w - master_w - gap
        stack_h1 = (usable_h - gap) // 2
        stack_h2 = usable_h - stack_h1 - gap
        sx = x0 + master_w + gap
        return [
            (x0, y0, master_w, usable_h),
            (sx, y0, stack_w, stack_h1),
            (sx, y0 + stack_h1 + gap, stack_w, stack_h2),
        ]

    # 4+ windows: clean grid with uniform gaps
    cols = math.ceil(math.sqrt(count))
    rows = math.ceil(count / cols)
    cell_w = (usable_w - gap * (cols - 1)) // cols
    cell_h = (usable_h - gap * (rows - 1)) // rows
    rects: list[tuple[int, int, int, int]] = []
    for idx in range(count):
        r = idx // cols
        c = idx % cols
        rx = x0 + c * (cell_w + gap)
        ry = y0 + r * (cell_h + gap)
        rects.append((rx, ry, cell_w, cell_h))
    return rects


def _env(display: str) -> dict[str, str]:
    e = os.environ.copy()
    e["DISPLAY"] = display
    return e


def list_app_windows(display: str) -> list[dict[str, Any]]:
    """List manageable app windows (excluding topbar/dock panels)."""
    if not shutil.which("wmctrl"):
        return []
    try:
        out = subprocess.check_output(["wmctrl", "-lGp"], env=_env(display), text=True, timeout=3)
    except Exception:
        return []
    windows: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = line.split(None, 8)
        if len(parts) < 9:
            continue
        win_id, desktop, pid, x, y, w, h, _host, title = parts
        title = title.strip()
        if desktop == "-1" or title in IGNORED_TITLES:
            continue
        windows.append(
            {
                "window_id": win_id,
                "pid": int(pid),
                "x": int(x),
                "y": int(y),
                "width": int(w),
                "height": int(h),
                "title": title,
            }
        )
    return windows


def _resolve_target(
    display: str,
    windows: list[dict[str, Any]],
    window_id: str | None,
    title_contains: str | None,
) -> dict[str, Any] | None:
    if window_id:
        for w in windows:
            if w["window_id"].lower() == window_id.lower():
                return w
    if title_contains:
        needle = title_contains.lower()
        for w in windows:
            if needle in w["title"].lower():
                return w
    # Fall back to active window via xdotool, else last window
    if shutil.which("xdotool"):
        try:
            active_dec = int(
                subprocess.check_output(["xdotool", "getactivewindow"], env=_env(display), text=True, timeout=2).strip()
            )
            active_hex = f"0x{active_dec:08x}"
            for w in windows:
                if int(w["window_id"], 16) == int(active_hex, 16):
                    return w
        except Exception:
            pass
    return windows[-1] if windows else None


def _apply_rect(display: str, win_id: str, x: int, y: int, w: int, h: int) -> None:
    env = _env(display)
    subprocess.run(
        ["wmctrl", "-i", "-r", win_id, "-b", "remove,maximized_vert,maximized_horz,fullscreen"],
        env=env,
        check=False,
        timeout=3,
    )
    # Subtract Openbox titlebar (~26px) so framed window fits inside exact tile slot cleanly
    client_h = max(120, h - 26)
    subprocess.run(
        ["wmctrl", "-i", "-r", win_id, "-e", f"0,{x},{y},{w},{client_h}"],
        env=env,
        check=False,
        timeout=3,
    )


def manage_window(
    display: str,
    action: WindowAction,
    *,
    width: int = 1280,
    height: int = 800,
    window_id: str | None = None,
    title_contains: str | None = None,
    gap: int = 10,
) -> dict[str, Any]:
    """Execute Hyprland-style tiling, snap, focus, close, or fullscreen toggle."""
    if not shutil.which("wmctrl"):
        raise RuntimeError("wmctrl is required for window management. Run 'agui setup'.")

    windows = list_app_windows(display)
    env = _env(display)

    if action == "tile":
        rects = compute_tile_rects(len(windows), width, height, gap=gap)
        tiled: list[dict[str, Any]] = []
        for win, (rx, ry, rw, rh) in zip(windows, rects):
            _apply_rect(display, win["window_id"], rx, ry, rw, rh)
            tiled.append({"window_id": win["window_id"], "title": win["title"], "rect": [rx, ry, rw, rh]})
        return {"ok": True, "action": "tile", "count": len(tiled), "windows": tiled}

    target = _resolve_target(display, windows, window_id, title_contains)
    if not target:
        return {"ok": False, "action": action, "error": "No matching application window found"}

    wid = target["window_id"]
    if action == "fullscreen":
        subprocess.run(["wmctrl", "-i", "-r", wid, "-b", "add,fullscreen"], env=env, check=False, timeout=3)
    elif action == "unfullscreen":
        subprocess.run(["wmctrl", "-i", "-r", wid, "-b", "remove,fullscreen"], env=env, check=False, timeout=3)
    elif action == "maximize":
        subprocess.run(
            ["wmctrl", "-i", "-r", wid, "-b", "remove,fullscreen"],
            env=env,
            check=False,
            timeout=3,
        )
        subprocess.run(
            ["wmctrl", "-i", "-r", wid, "-b", "add,maximized_vert,maximized_horz"],
            env=env,
            check=False,
            timeout=3,
        )
    elif action in ("left", "right"):
        rects = compute_tile_rects(2, width, height, gap=gap)
        rx, ry, rw, rh = rects[0] if action == "left" else rects[1]
        _apply_rect(display, wid, rx, ry, rw, rh)
    elif action == "focus":
        subprocess.run(["wmctrl", "-i", "-a", wid], env=env, check=False, timeout=3)
    elif action == "close":
        subprocess.run(["wmctrl", "-i", "-c", wid], env=env, check=False, timeout=3)

    return {"ok": True, "action": action, "window": target}
