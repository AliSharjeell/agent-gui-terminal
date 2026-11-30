"""Pure driver-only CUA bridge: trycua cua-driver + xdotool + scrot + wmctrl + smooth lightweight cursor glide.

No LLM or autonomous agent runs inside any GUI; this module exposes clean,
deterministic CUA driver primitives for external agents (Antigravity, Codex,
Claude Code, Cursor, etc.).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from PIL import Image

BUTTON_MAP = {"left": "1", "middle": "2", "right": "3"}


def _build_env(display: str, dbus_address: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["DISPLAY"] = display
    local_bin = str(Path.home() / ".local" / "bin")
    if local_bin not in env.get("PATH", ""):
        env["PATH"] = f"{local_bin}:{env.get('PATH', '')}"
    if dbus_address:
        env["DBUS_SESSION_BUS_ADDRESS"] = dbus_address
    return env


def find_cua_driver() -> str | None:
    for candidate in (
        shutil.which("cua-driver"),
        str(Path.home() / ".local" / "bin" / "cua-driver"),
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def get_mouse_location(display: str) -> tuple[int, int]:
    """Query current X11 cursor position."""
    env = _build_env(display)
    try:
        out = subprocess.check_output(
            ["xdotool", "getmouselocation", "--shell"],
            env=env,
            text=True,
            timeout=2,
        )
        x = y = 0
        for line in out.splitlines():
            if line.startswith("X="):
                x = int(line.split("=", 1)[1])
            elif line.startswith("Y="):
                y = int(line.split("=", 1)[1])
        return x, y
    except Exception:
        return 0, 0


def move_mouse(
    display: str,
    x: int,
    y: int,
    *,
    smooth: bool = True,
    on_step: Callable[[int, int, str], None] | None = None,
) -> tuple[int, int]:
    """Move cursor to (x, y) with lightweight eased glide (<= 7 micro-steps, ~70ms total)."""
    env = _build_env(display)
    cur_x, cur_y = get_mouse_location(display)
    dist = math.hypot(x - cur_x, y - cur_y)

    if smooth and dist >= 16:
        steps = min(7, max(3, int(dist // 140) + 3))
        for i in range(1, steps + 1):
            t = i / steps
            # Cubic ease-out for natural glide with negligible CPU cost
            eased = 1.0 - (1.0 - t) ** 3
            nx = int(round(cur_x + (x - cur_x) * eased))
            ny = int(round(cur_y + (y - cur_y) * eased))
            subprocess.run(
                ["xdotool", "mousemove", "--sync", str(nx), str(ny)],
                env=env,
                check=False,
                timeout=2,
            )
            if i < steps:
                time.sleep(0.011)
    else:
        subprocess.run(
            ["xdotool", "mousemove", "--sync", str(x), str(y)],
            env=env,
            check=False,
            timeout=2,
        )

    if on_step:
        on_step(x, y, "move")
    return x, y


def click(
    display: str,
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
    smooth: bool = True,
    on_step: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    env = _build_env(display)
    move_mouse(display, x, y, smooth=smooth)
    btn = BUTTON_MAP.get(button, "1")
    cmd = ["xdotool", "click"]
    if clicks > 1:
        cmd.extend(["--repeat", str(clicks), "--delay", "60"])
    cmd.append(btn)
    subprocess.run(cmd, env=env, check=True, timeout=4)
    ev = "right_click" if button == "right" else ("double_click" if clicks >= 2 else "click")
    if on_step:
        on_step(x, y, ev)
    return {"x": x, "y": y, "button": button, "clicks": clicks, "event": ev}


def drag(
    display: str,
    from_x: int,
    from_y: int,
    to_x: int,
    to_y: int,
    *,
    button: str = "left",
    on_step: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    env = _build_env(display)
    btn = BUTTON_MAP.get(button, "1")
    move_mouse(display, from_x, from_y, smooth=True)
    subprocess.run(["xdotool", "mousedown", btn], env=env, check=True, timeout=3)
    move_mouse(display, to_x, to_y, smooth=True)
    subprocess.run(["xdotool", "mouseup", btn], env=env, check=True, timeout=3)
    if on_step:
        on_step(to_x, to_y, "drag")
    return {"from": [from_x, from_y], "to": [to_x, to_y], "button": button}


def scroll(
    display: str,
    delta_y: int,
    *,
    x: int | None = None,
    y: int | None = None,
    on_step: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    env = _build_env(display)
    if x is not None and y is not None:
        move_mouse(display, x, y, smooth=False)
    # X11 scroll buttons: 4 = wheel up, 5 = wheel down
    btn = "4" if delta_y > 0 else "5"
    steps = max(1, min(30, abs(delta_y)))
    subprocess.run(
        ["xdotool", "click", "--repeat", str(steps), "--delay", "25", btn],
        env=env,
        check=True,
        timeout=4,
    )
    cx, cy = (x, y) if (x is not None and y is not None) else get_mouse_location(display)
    if on_step:
        on_step(cx, cy, "scroll")
    return {"x": cx, "y": cy, "delta_y": delta_y}


def type_text(
    display: str,
    text: str,
    *,
    delay_ms: int = 12,
    enter: bool = False,
) -> dict[str, Any]:
    env = _build_env(display)
    subprocess.run(
        ["xdotool", "type", "--clearmodifiers", "--delay", str(max(1, delay_ms)), "--", text],
        env=env,
        check=True,
        timeout=max(5, len(text) // 10 + 5),
    )
    if enter:
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, check=True, timeout=3)
    return {"typed_chars": len(text), "enter": enter}


def press_key(display: str, keys: str) -> dict[str, Any]:
    env = _build_env(display)
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", keys],
        env=env,
        check=True,
        timeout=3,
    )
    return {"keys": keys}


def screenshot_bytes(
    display: str,
    *,
    fmt: str = "png",
    max_width: int | None = None,
    quality: int = 75,
) -> bytes:
    """Capture the virtual display framebuffer cleanly via scrot."""
    env = _build_env(display)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_path = tf.name
    try:
        subprocess.run(
            ["scrot", "-o", tmp_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=5,
        )
        raw_png = Path(tmp_path).read_bytes()
    finally:
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except OSError:
            pass

    if fmt.lower() == "png" and not max_width:
        return raw_png

    img = Image.open(BytesIO(raw_png))
    if max_width and img.width > max_width:
        ratio = max_width / float(img.width)
        img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.BILINEAR)

    out = BytesIO()
    if fmt.lower() in ("jpg", "jpeg"):
        img.convert("RGB").save(out, format="JPEG", quality=quality, optimize=True)
    else:
        img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def list_windows(display: str) -> list[dict[str, Any]]:
    """Enumerate X11 windows and geometries via wmctrl."""
    env = _build_env(display)
    if not shutil.which("wmctrl"):
        return []
    try:
        out = subprocess.check_output(["wmctrl", "-lGp"], env=env, text=True, timeout=3)
    except Exception:
        return []
    windows: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = line.split(None, 8)
        if len(parts) < 9:
            continue
        win_id, desktop, pid, x, y, w, h, _host, title = parts
        windows.append(
            {
                "window_id": win_id,
                "pid": int(pid),
                "x": int(x),
                "y": int(y),
                "width": int(w),
                "height": int(h),
                "title": title.strip(),
            }
        )
    return windows


def cua_driver_doctor(display: str, dbus_address: str | None = None) -> dict[str, Any]:
    """Run trycua cua-driver diagnostics scoped to this mini-GUI's DISPLAY."""
    binary = find_cua_driver()
    if not binary:
        return {
            "available": False,
            "binary": None,
            "note": "cua-driver not installed; xdotool/scrot/wmctrl fallback active.",
        }
    env = _build_env(display, dbus_address)
    try:
        res = subprocess.run(
            [binary, "doctor", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=6,
        )
        parsed: Any = None
        if res.stdout.strip():
            try:
                parsed = json.loads(res.stdout)
            except json.JSONDecodeError:
                parsed = res.stdout.strip()
        return {
            "available": True,
            "binary": binary,
            "exit_code": res.returncode,
            "doctor": parsed,
            "stderr": res.stderr.strip() or None,
        }
    except Exception as exc:
        return {"available": True, "binary": binary, "error": str(exc)}


def cua_driver_state(display: str, dbus_address: str | None = None) -> dict[str, Any]:
    """Fetch desktop UI tree / window state via trycua cua-driver (with wmctrl enrichment)."""
    windows = list_windows(display)
    binary = find_cua_driver()
    cua_info: dict[str, Any] = {"installed": bool(binary), "binary": binary}

    if binary:
        env = _build_env(display, dbus_address)
        # Attempt a single JSON-RPC tools/call to `cua-driver mcp` for get_desktop_state
        try:
            init_req = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "agent-gui-terminal", "version": "0.1.0"},
                    },
                }
            )
            tools_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            proc = subprocess.run(
                [binary, "mcp"],
                input=f"{init_req}\n{tools_req}\n",
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            tools_found: list[str] = []
            for line in proc.stdout.splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                msg = json.loads(line)
                if msg.get("id") == 2 and "result" in msg:
                    tools_found = [t.get("name", "") for t in msg["result"].get("tools", [])]
            cua_info["mcp_tools"] = tools_found
        except Exception as exc:
            cua_info["mcp_probe_error"] = str(exc)

    return {
        "display": display,
        "cursor": dict(zip(("x", "y"), get_mouse_location(display))),
        "windows": windows,
        "trycua": cua_info,
    }


def call_cua_driver_tool(
    display: str,
    dbus_address: str | None,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke any native trycua `cua-driver` MCP tool directly against a specific mini-GUI DISPLAY."""
    binary = find_cua_driver()
    if not binary:
        raise RuntimeError("trycua cua-driver is not installed. Run 'agui setup'.")

    env = _build_env(display, dbus_address)
    init_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "agent-gui-terminal", "version": "0.1.0"},
            },
        }
    )
    call_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments or {}},
        }
    )
    proc = subprocess.run(
        [binary, "mcp"],
        input=f"{init_req}\n{call_req}\n",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        msg = json.loads(line)
        if msg.get("id") == 2:
            return msg
    return {
        "error": proc.stderr.strip() or "No JSON-RPC response from cua-driver mcp",
        "exit_code": proc.returncode,
    }
