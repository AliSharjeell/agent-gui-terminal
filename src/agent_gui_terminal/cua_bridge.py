"""Pure driver-only CUA bridge: trycua cua-driver + xdotool + scrot + wmctrl + smooth lightweight cursor glide.

No LLM or autonomous agent runs inside any GUI; this module exposes clean,
deterministic CUA driver primitives for external agents (Antigravity, Codex,
Claude Code, Cursor, etc.).
"""

from __future__ import annotations

import atexit
import base64
import json
import math
import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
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
                ["xdotool", "mousemove", str(nx), str(ny)],
                env=env,
                check=False,
                timeout=2,
            )
            if i < steps:
                time.sleep(0.011)
    else:
        subprocess.run(
            ["xdotool", "mousemove", str(x), str(y)],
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
    min_repeat_ms: int = 0,
) -> dict[str, Any]:
    env = _build_env(display)
    if min_repeat_ms > 0 and len(text) > 1:
        min_repeat_s = min_repeat_ms / 1000.0
        last_sent: dict[str, float] = {}
        char_delay = str(max(1, min(delay_ms, 25)))
        for ch in text:
            prev_t = last_sent.get(ch)
            if prev_t is not None:
                wait = min_repeat_s - (time.monotonic() - prev_t)
                if wait > 0:
                    time.sleep(wait)
            subprocess.run(
                ["xdotool", "type", "--clearmodifiers", "--delay", char_delay, "--", ch],
                env=env,
                check=True,
                timeout=3,
            )
            last_sent[ch] = time.monotonic()
    else:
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
                "center_x": int(x) + max(1, int(w)) // 2,
                "center_y": int(y) + max(1, int(h)) // 2,
                "title": title.strip(),
            }
        )
    return windows


def _is_chrome_panel(title: str) -> bool:
    low = title.strip().lower()
    return low in ("", "agui-topbar", "agui-dock", "tint2", "plank", "desktop")


def get_active_window(display: str) -> dict[str, Any] | None:
    """Return geometry and title of the currently focused X11 window."""
    env = _build_env(display)
    windows = list_windows(display)
    try:
        raw_id = subprocess.check_output(
            ["xdotool", "getactivewindow"],
            env=env,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        ).strip()
        if raw_id:
            dec_id = int(raw_id)
            for w in windows:
                try:
                    if int(w["window_id"], 16) == dec_id:
                        return w
                except Exception:
                    continue
            title = subprocess.check_output(
                ["xdotool", "getwindowname", raw_id],
                env=env,
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).strip()
            pid_raw = subprocess.check_output(
                ["xdotool", "getwindowpid", raw_id],
                env=env,
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).strip()
            return {
                "window_id": hex(dec_id),
                "pid": int(pid_raw) if pid_raw.isdigit() else 0,
                "x": 0,
                "y": 0,
                "width": 0,
                "height": 0,
                "center_x": 640,
                "center_y": 400,
                "title": title,
            }
    except Exception:
        pass
    app_windows = [w for w in windows if not _is_chrome_panel(w.get("title", ""))]
    return app_windows[-1] if app_windows else None


def focus_window(display: str, window_id: str) -> bool:
    """Activate and raise a window so subsequent keyboard input lands on it."""
    env = _build_env(display)
    try:
        dec_id = str(int(window_id, 16)) if window_id.startswith("0x") else str(window_id)
        subprocess.run(
            ["xdotool", "windowactivate", "--sync", dec_id],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=2.5,
        )
        return True
    except Exception:
        return False


def wait_for_new_window(
    display: str,
    before_ids: set[str],
    *,
    timeout_s: float = 3.5,
) -> dict[str, Any] | None:
    """Wait until a newly launched application window maps, then focus it."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        windows = list_windows(display)
        for w in reversed(windows):
            if w["window_id"] not in before_ids and not _is_chrome_panel(w.get("title", "")):
                focus_window(display, w["window_id"])
                time.sleep(0.12)
                return w
        time.sleep(0.15)
    active = get_active_window(display)
    if active and active.get("window_id"):
        focus_window(display, str(active["window_id"]))
    return active


def inspect_active_ui(
    display: str,
    dbus_address: str | None = None,
    *,
    pid: int | None = None,
    max_chars: int = 2400,
) -> str | None:
    """Read live AT-SPI UI tree text of the focused window via trycua cua-driver."""
    binary = find_cua_driver()
    if not binary:
        return None
    target_pid = pid
    if not target_pid:
        active = get_active_window(display)
        if active and active.get("pid"):
            target_pid = int(active["pid"])
    if not target_pid:
        return None
    try:
        resp = call_cua_driver_tool(
            display,
            dbus_address,
            "get_window_state",
            arguments={"pid": target_pid, "tree_format": "markdown"},
        )
        content = resp.get("result", {}).get("content") if isinstance(resp, dict) else None
        if isinstance(content, list):
            texts = [
                str(item.get("text", "")).strip()
                for item in content
                if isinstance(item, dict) and item.get("type") == "text" and item.get("text")
            ]
            combined = "\n".join(texts).strip()
            if combined:
                return combined[:max_chars] + ("\n...(truncated)" if len(combined) > max_chars else "")
    except Exception:
        pass
    return None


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


class CuaDriverSession:
    """Persistent stdio JSON-RPC connection to `cua-driver mcp` for one mini-GUI DISPLAY.

    Keeping one warm worker per DISPLAY preserves AT-SPI snapshot_id / element_token handles,
    desktop capture_ids for zoom/parse_visual_regions, and CDP browser target/tab bindings
    across turns while dropping latency from ~250ms to ~15ms.
    """

    def __init__(self, binary: str, display: str, dbus_address: str | None) -> None:
        self.binary = binary
        self.display = display
        self.dbus_address = dbus_address
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._req_id = 0
        self._tools_cache: list[str] | None = None
        self.browser_binding: dict[str, Any] | None = None

    def _start_locked(self) -> None:
        self._close_locked()
        env = _build_env(self.display, self.dbus_address)
        self._proc = subprocess.Popen(
            [self.binary, "mcp", "--grant", "existing-profile"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
            bufsize=1,
        )
        self._req_id = 0
        self.browser_binding = None
        init_resp = self._send_rpc_locked(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "agent-gui-terminal", "version": "0.2.0"},
            },
            timeout=10.0,
        )
        if "error" in init_resp:
            self._close_locked()
            raise RuntimeError(f"cua-driver mcp initialize failed: {init_resp['error']}")

    def _close_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self.browser_binding = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _is_alive_locked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _readline_timeout_locked(self, timeout: float) -> str:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise RuntimeError("cua-driver mcp process not running")
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"cua-driver mcp timed out after {timeout:.1f}s")
            try:
                ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 0.25))
            except (OSError, ValueError):
                ready = [proc.stdout]
            if not ready:
                if proc.poll() is not None:
                    raise RuntimeError(f"cua-driver mcp exited (code={proc.returncode})")
                continue
            line = proc.stdout.readline()
            if line == "":
                raise RuntimeError(f"cua-driver mcp closed stdout (code={proc.poll()})")
            return line

    def _send_rpc_locked(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise RuntimeError("cua-driver mcp process not running")
        self._req_id += 1
        req_id = self._req_id
        payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        proc.stdin.write(payload + "\n")
        proc.stdin.flush()
        deadline = time.monotonic() + timeout
        while True:
            remaining = max(0.1, deadline - time.monotonic())
            line = self._readline_timeout_locked(remaining).strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == req_id:
                return msg

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        with self._lock:
            for attempt in range(2):
                try:
                    if not self._is_alive_locked():
                        self._start_locked()
                    return self._send_rpc_locked(method, params, timeout=timeout)
                except Exception:
                    self._close_locked()
                    if attempt == 1:
                        raise
            raise RuntimeError("cua-driver mcp request failed")

    def list_tools(self) -> list[str]:
        with self._lock:
            if self._tools_cache is not None and self._is_alive_locked():
                return list(self._tools_cache)
        resp = self.request("tools/list", {}, timeout=10.0)
        tools = [
            str(t.get("name", ""))
            for t in resp.get("result", {}).get("tools", [])
            if isinstance(t, dict) and t.get("name")
        ]
        with self._lock:
            self._tools_cache = tools
        return tools

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float = 18.0,
    ) -> dict[str, Any]:
        return self.request(
            "tools/call",
            {"name": tool_name, "arguments": arguments or {}},
            timeout=timeout,
        )


class CuaDriverPool:
    """Manages one persistent `CuaDriverSession` per live mini-GUI DISPLAY."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, CuaDriverSession] = {}

    def get(self, display: str, dbus_address: str | None = None) -> CuaDriverSession:
        binary = find_cua_driver()
        if not binary:
            raise RuntimeError("trycua cua-driver is not installed. Run 'agui setup'.")
        with self._lock:
            existing = self._sessions.get(display)
            if existing is not None and existing.dbus_address == dbus_address:
                return existing
            if existing is not None:
                existing.close()
            session = CuaDriverSession(binary, display, dbus_address)
            self._sessions[display] = session
            return session

    def close(self, display: str) -> None:
        with self._lock:
            session = self._sessions.pop(display, None)
        if session is not None:
            session.close()

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.close()


_cua_pool = CuaDriverPool()
atexit.register(_cua_pool.close_all)


def close_cua_session(display: str) -> None:
    """Cleanly terminate the persistent cua-driver worker for a stopped mini-GUI."""
    _cua_pool.close(display)


def extract_cua_text(resp: dict[str, Any] | None) -> str:
    """Extract concatenated text blocks from an MCP tools/call response."""
    if not isinstance(resp, dict):
        return ""
    content = resp.get("result", {}).get("content")
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(item.get("text", "")).strip()
        for item in content
        if isinstance(item, dict) and item.get("type") == "text" and item.get("text")
    ).strip()


def extract_cua_structured(resp: dict[str, Any] | None) -> dict[str, Any]:
    """Extract structuredContent dict from an MCP tools/call response."""
    if not isinstance(resp, dict):
        return {}
    sc = resp.get("result", {}).get("structuredContent")
    return sc if isinstance(sc, dict) else {}


def cua_driver_state(display: str, dbus_address: str | None = None) -> dict[str, Any]:
    """Fetch desktop UI tree / window state via persistent trycua cua-driver (with wmctrl enrichment)."""
    windows = list_windows(display)
    binary = find_cua_driver()
    cua_info: dict[str, Any] = {"installed": bool(binary), "binary": binary, "persistent": True}

    if binary:
        try:
            cua_info["mcp_tools"] = _cua_pool.get(display, dbus_address).list_tools()
        except Exception as exc:
            cua_info["mcp_probe_error"] = str(exc)

    active_window = get_active_window(display)
    ui_tree = inspect_active_ui(
        display,
        dbus_address,
        pid=active_window.get("pid") if active_window else None,
    )
    return {
        "display": display,
        "cursor": dict(zip(("x", "y"), get_mouse_location(display))),
        "active_window": active_window,
        "windows": windows,
        "ui_tree": ui_tree,
        "trycua": cua_info,
    }


def call_cua_driver_tool(
    display: str,
    dbus_address: str | None,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout: float = 18.0,
) -> dict[str, Any]:
    """Invoke any native trycua `cua-driver` MCP tool over the persistent per-GUI session."""
    session = _cua_pool.get(display, dbus_address)
    return session.call_tool(tool_name, arguments or {}, timeout=timeout)


def _extract_cua_image_bytes(resp: dict[str, Any] | None) -> bytes | None:
    if not isinstance(resp, dict):
        return None
    content = resp.get("result", {}).get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if isinstance(item, dict) and item.get("type") == "image" and isinstance(item.get("data"), str):
            try:
                return base64.b64decode(item["data"])
            except Exception:
                continue
    return None


def _is_cua_error(resp: dict[str, Any] | None) -> bool:
    if not isinstance(resp, dict):
        return True
    if "error" in resp:
        return True
    res = resp.get("result")
    return isinstance(res, dict) and bool(res.get("isError"))


def cua_click_element(
    display: str,
    dbus_address: str | None,
    element_token: str,
    *,
    pid: int | None = None,
    button: str = "left",
    count: int = 1,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Click a native AT-SPI element by `<snapshot_id>:<row>` token via trycua cua-driver."""
    target_pid = pid
    if not target_pid:
        active = get_active_window(display)
        if active and active.get("pid"):
            target_pid = int(active["pid"])
    args: dict[str, Any] = {
        "element_token": element_token,
        "button": button,
        "count": max(1, min(3, int(count))),
        "delivery_mode": "foreground",
    }
    if target_pid:
        args["pid"] = target_pid
    if session_name:
        args["session"] = session_name
    resp = call_cua_driver_tool(display, dbus_address, "click", args)
    text = extract_cua_text(resp)
    sc = extract_cua_structured(resp)
    if _is_cua_error(resp):
        raise RuntimeError(text or str(resp.get("error") or "cua click failed"))
    out: dict[str, Any] = {
        "element_token": element_token,
        "button": button,
        "count": count,
        "detail": text,
    }
    sp = sc.get("screen_point") or sc.get("point")
    if isinstance(sp, dict) and "x" in sp and "y" in sp:
        out["x"] = int(sp["x"])
        out["y"] = int(sp["y"])
    elif isinstance(sp, (list, tuple)) and len(sp) >= 2:
        out["x"] = int(sp[0])
        out["y"] = int(sp[1])
    if sc:
        out["structured"] = sc
    return out


def cua_set_value(
    display: str,
    dbus_address: str | None,
    element_token: str,
    value: str,
    *,
    pid: int | None = None,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Set the value of an AT-SPI input element directly by `element_token` via trycua."""
    target_pid = pid
    if not target_pid:
        active = get_active_window(display)
        if active and active.get("pid"):
            target_pid = int(active["pid"])
    args: dict[str, Any] = {
        "element_token": element_token,
        "value": value,
        "delivery_mode": "foreground",
    }
    if target_pid:
        args["pid"] = target_pid
    if session_name:
        args["session"] = session_name
    resp = call_cua_driver_tool(display, dbus_address, "set_value", args)
    text = extract_cua_text(resp)
    if _is_cua_error(resp):
        raise RuntimeError(text or str(resp.get("error") or "cua set_value failed"))
    return {"element_token": element_token, "value": value, "detail": text}


def cua_run_steps(
    display: str,
    dbus_address: str | None,
    steps: list[dict[str, Any]],
    *,
    observe: dict[str, Any] | None = None,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Execute a multi-step atomic trycua `run_steps` plan in one round-trip."""
    args: dict[str, Any] = {"steps": steps}
    if observe is not None:
        args["observe"] = observe
    if session_name:
        args["session"] = session_name
    resp = call_cua_driver_tool(display, dbus_address, "run_steps", args, timeout=30.0)
    text = extract_cua_text(resp)
    sc = extract_cua_structured(resp)
    if _is_cua_error(resp):
        raise RuntimeError(text or str(resp.get("error") or "cua run_steps failed"))
    return {"detail": text, "structured": sc}


def cua_verify_state(
    display: str,
    dbus_address: str | None,
    expect: list[dict[str, Any]],
    *,
    pid: int | None = None,
    window_id: int | None = None,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Deterministically verify UI predicates against the focused window via trycua `verify_state`."""
    active = get_active_window(display)
    target_pid = pid or (int(active["pid"]) if active and active.get("pid") else None)
    target_wid = window_id
    if target_wid is None and active and active.get("window_id"):
        raw_wid = str(active["window_id"])
        target_wid = int(raw_wid, 16) if raw_wid.startswith("0x") else int(raw_wid)
    args: dict[str, Any] = {"expect": expect}
    if target_pid:
        args["pid"] = target_pid
    if target_wid:
        args["window_id"] = target_wid
    if session_name:
        args["session"] = session_name
    resp = call_cua_driver_tool(display, dbus_address, "verify_state", args)
    text = extract_cua_text(resp)
    sc = extract_cua_structured(resp)
    return {
        "passed": not _is_cua_error(resp) and sc.get("status", "ok") != "failed",
        "detail": text,
        "structured": sc,
    }


def cua_zoom_bytes(
    display: str,
    dbus_address: str | None,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    pid: int | None = None,
    window_id: int | None = None,
    session_name: str | None = None,
) -> bytes:
    """Capture a padded high-clarity crop of a region via trycua `zoom` (with scrot crop fallback)."""
    if find_cua_driver() and window_id is not None:
        try:
            args: dict[str, Any] = {
                "window_id": int(window_id),
                "x1": float(x1),
                "y1": float(y1),
                "x2": float(x2),
                "y2": float(y2),
            }
            if pid:
                args["pid"] = int(pid)
            if session_name:
                args["session"] = session_name
            resp = call_cua_driver_tool(display, dbus_address, "zoom", args)
            img_bytes = _extract_cua_image_bytes(resp)
            if img_bytes:
                return img_bytes
        except Exception:
            pass

    raw = screenshot_bytes(display, fmt="png")
    img = Image.open(BytesIO(raw))
    left = min(x1, x2)
    right = max(x1, x2)
    top = min(y1, y2)
    bottom = max(y1, y2)
    pad_x = max(12.0, (right - left) * 0.2)
    pad_y = max(12.0, (bottom - top) * 0.2)
    box = (
        max(0, int(round(left - pad_x))),
        max(0, int(round(top - pad_y))),
        min(img.width, int(round(right + pad_x))),
        min(img.height, int(round(bottom + pad_y))),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        box = (0, 0, img.width, img.height)
    cropped = img.crop(box)
    out = BytesIO()
    cropped.convert("RGB").save(out, format="JPEG", quality=88, optimize=True)
    return out.getvalue()


def cua_parse_visual_regions(
    display: str,
    dbus_address: str | None,
    *,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Capture desktop state and parse text/icon visual regions via trycua `parse_visual_regions`."""
    ds_args: dict[str, Any] = {}
    if session_name:
        ds_args["session"] = session_name
    ds_resp = call_cua_driver_tool(display, dbus_address, "get_desktop_state", ds_args)
    ds_sc = extract_cua_structured(ds_resp)
    ds_text = extract_cua_text(ds_resp)
    capture_id = ds_sc.get("capture_id")
    if not capture_id:
        m = re.search(r"capture_id[=:\s\"']+(c[0-9a-zA-Z_-]+)", ds_text)
        capture_id = m.group(1) if m else None
    if not capture_id:
        return {"detail": ds_text, "structured": ds_sc, "regions": None}
    pr_args: dict[str, Any] = {"capture_id": capture_id}
    if session_name:
        pr_args["session"] = session_name
    pr_resp = call_cua_driver_tool(display, dbus_address, "parse_visual_regions", pr_args, timeout=25.0)
    return {
        "capture_id": capture_id,
        "detail": extract_cua_text(pr_resp),
        "structured": extract_cua_structured(pr_resp),
    }


def _find_browser_window(display: str) -> dict[str, Any] | None:
    """Locate the running Chrome/Chromium window inside the mini-GUI."""
    windows = list_windows(display)
    for w in reversed(windows):
        title = (w.get("title") or "").lower()
        if any(tok in title for tok in ("chrome", "chromium", "brave", "edge")):
            return w
    return None


def summarize_browser_rows(rows: list[str], total: int, limit: int) -> list[str]:
    """Keep menu items first even when a portal is at the end of the page."""
    def priority(row: str) -> int:
        role = row.partition("] ")[2].partition(" ")[0].lower()
        if row.endswith((" (offscreen)", " (hidden)")):
            return 4
        if role in {"menuitem", "menuitemradio", "menuitemcheckbox", "dialog", "alertdialog"}:
            return 0
        if role in {"statictext", "image", "paragraph", "generic", "figure"}:
            return 3
        if role == "option" and row.endswith(" (unknown)"):
            return 4
        return 2 if ' "" ' in row else 1

    selected = sorted(rows, key=priority)[:max(1, limit)]
    if not selected:
        return []
    result = [f"interactive refs ({len(selected)}/{total}):", *selected]
    if len(selected) < total:
        result.append("Partial view. Search all controls with browser-state NAME --query LABEL before concluding a control is missing.")
    return result


def format_browser_semantic_v2(
    structured: dict[str, Any],
    *,
    max_refs: int = 60,
    max_content: int = 18,
) -> str:
    """Format trycua `semantic_v2` browser snapshot into compact, actionable LLM lines."""
    page = structured.get("page") or {}
    lines: list[str] = []
    if page.get("title") or page.get("url"):
        lines.append(f"page: {page.get('title', '')} | {page.get('url', '')}")

    refs = structured.get("refs") or []
    actionable: list[str] = []
    for item in refs:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        val = item.get("value")
        role = (item.get("role") or "").strip()
        ref = item.get("ref") or ""
        if not ref:
            continue
        # Skip anonymous wrapper divs unless they carry a value or input role
        if not name and not val and role in ("generic", "none", "group", "section", ""):
            continue
        actions = item.get("actions") or []
        vis = item.get("visibility") or ""
        vis_tag = "" if vis == "in_viewport" else f" ({vis})" if vis else ""
        val_tag = f' value="{str(val)[:60]}"' if val not in (None, "") else ""
        act_tag = f" [{','.join(actions)}]" if actions else ""
        actionable.append(f'  [{ref}] {role} "{name[:80]}"{val_tag}{act_tag}{vis_tag}')
    lines.extend(summarize_browser_rows(actionable, len(refs), max_refs))

    content_refs = structured.get("content_refs") or []
    content_lines: list[str] = []
    for item in content_refs:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        role = (item.get("role") or "").strip()
        if not name or role in ("rootwebarea", "generic"):
            continue
        content_lines.append(f"  - ({role}) {name[:120]}")
        if len(content_lines) >= max_content:
            break

    if content_lines:
        lines.append("visible content:")
        lines.extend(content_lines)

    return "\n".join(lines)


def cua_browser_bind(
    display: str,
    dbus_address: str | None,
    *,
    session_name: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Attach trycua's CDP browser tools to the mini-GUI's running Chrome window and cache target/tab IDs."""
    session = _cua_pool.get(display, dbus_address)
    if not force and session.browser_binding and session.browser_binding.get("target_id") and session.browser_binding.get("tab_id"):
        return session.browser_binding

    win = _find_browser_window(display)
    if not win:
        raise RuntimeError("No Chrome/Chromium window found in this mini-GUI. Open a URL first with 'agui open <name> --url ...'.")

    pid = int(win["pid"])
    raw_wid = str(win["window_id"])
    window_id = int(raw_wid, 16) if raw_wid.startswith("0x") else int(raw_wid)
    sess_label = session_name or display

    prep_resp = session.call_tool(
        "browser_prepare",
        {
            "pid": pid,
            "window_id": window_id,
            "strategy": {"kind": "existing_profile"},
            "session": sess_label,
        },
        timeout=15.0,
    )
    if _is_cua_error(prep_resp):
        raise RuntimeError(extract_cua_text(prep_resp) or "browser_prepare failed")

    bind_resp = session.call_tool(
        "get_browser_state",
        {"pid": pid, "window_id": window_id, "session": sess_label},
        timeout=15.0,
    )
    if _is_cua_error(bind_resp):
        raise RuntimeError(extract_cua_text(bind_resp) or "get_browser_state bind failed")

    sc = extract_cua_structured(bind_resp)
    target_id = sc.get("target_id")
    tabs = sc.get("tabs") or []
    active_tab = next((t for t in tabs if isinstance(t, dict) and t.get("active")), None) or (tabs[0] if tabs else None)
    tab_id = active_tab.get("tab_id") if isinstance(active_tab, dict) else None
    if not target_id or not tab_id:
        raise RuntimeError(f"Could not resolve browser target_id/tab_id: {extract_cua_text(bind_resp)}")

    binding = {
        "pid": pid,
        "window_id": window_id,
        "target_id": target_id,
        "tab_id": tab_id,
        "tabs": tabs,
        "session": sess_label,
    }
    session.browser_binding = binding
    return binding


def cua_browser_state(
    display: str,
    dbus_address: str | None,
    *,
    session_name: str | None = None,
    query: str | None = None,
    max_refs: int = 60,
) -> dict[str, Any]:
    """Capture a `semantic_v2` interactive browser snapshot with typed DOM refs via trycua."""
    session = _cua_pool.get(display, dbus_address)
    for attempt in range(2):
        binding = cua_browser_bind(display, dbus_address, session_name=session_name, force=(attempt > 0))
        args: dict[str, Any] = {
            "target_id": binding["target_id"],
            "tab_id": binding["tab_id"],
            "snapshot_format": "semantic_v2",
            "session": binding["session"],
        }
        if query:
            args["query"] = query
        resp = session.call_tool("get_browser_state", args, timeout=18.0)
        if _is_cua_error(resp):
            if attempt == 0:
                session.browser_binding = None
                continue
            raise RuntimeError(extract_cua_text(resp) or "get_browser_state failed")
        sc = extract_cua_structured(resp)
        return {
            "target_id": binding["target_id"],
            "tab_id": binding["tab_id"],
            "tabs": binding["tabs"],
            "page": sc.get("page") or {},
            "refs_count": len(sc.get("refs") or []),
            "content_refs_count": len(sc.get("content_refs") or []),
            "summary": format_browser_semantic_v2(sc, max_refs=max_refs),
            "detail": extract_cua_text(resp),
        }
    raise RuntimeError("get_browser_state failed")


def cua_browser_click(
    display: str,
    dbus_address: str | None,
    ref: str,
    *,
    session_name: str | None = None,
    input_route: str = "trusted",
) -> dict[str, Any]:
    """Click a `semantic_v2` browser ref (e.g. `p1:14`) inside the mini-GUI's Chrome tab."""
    session = _cua_pool.get(display, dbus_address)
    binding = cua_browser_bind(display, dbus_address, session_name=session_name)
    resp = session.call_tool(
        "browser_click",
        {
            "target_id": binding["target_id"],
            "tab_id": binding["tab_id"],
            "ref": ref,
            "input_route": input_route,
            "delivery_mode": "foreground",
            "session": binding["session"],
        },
        timeout=18.0,
    )
    text = extract_cua_text(resp)
    sc = extract_cua_structured(resp)
    refused = text.lower().startswith("refused") or sc.get("status") == "refused"
    if _is_cua_error(resp) and not refused:
        raise RuntimeError(text or "browser_click failed")
    return {"ok": not refused, "ref": ref, "detail": text, "structured": sc}


def cua_browser_type(
    display: str,
    dbus_address: str | None,
    ref: str,
    text_value: str,
    *,
    replace: bool = False,
    enter: bool = False,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Type into a `semantic_v2` browser ref (e.g. search box `p1:14`) via trycua `browser_type`."""
    session = _cua_pool.get(display, dbus_address)
    binding = cua_browser_bind(display, dbus_address, session_name=session_name)
    resp = session.call_tool(
        "browser_type",
        {
            "target_id": binding["target_id"],
            "tab_id": binding["tab_id"],
            "ref": ref,
            "text": text_value,
            "replace": replace,
            "mode": "keystrokes",
            "delivery_mode": "foreground",
            "session": binding["session"],
        },
        timeout=18.0,
    )
    detail = extract_cua_text(resp)
    if _is_cua_error(resp):
        raise RuntimeError(detail or "browser_type failed")
    if enter:
        press_key(display, "Return")
    return {"ref": ref, "typed_chars": len(text_value), "enter": enter, "detail": detail}


def cua_browser_navigate(
    display: str,
    dbus_address: str | None,
    url: str,
    *,
    session_name: str | None = None,
) -> dict[str, Any]:
    """Navigate the bound Chrome tab to a new URL via trycua `browser_navigate`."""
    session = _cua_pool.get(display, dbus_address)
    binding = cua_browser_bind(display, dbus_address, session_name=session_name)
    resp = session.call_tool(
        "browser_navigate",
        {
            "target_id": binding["target_id"],
            "tab_id": binding["tab_id"],
            "url": url,
            "session": binding["session"],
        },
        timeout=20.0,
    )
    detail = extract_cua_text(resp)
    if _is_cua_error(resp):
        raise RuntimeError(detail or "browser_navigate failed")
    return {"url": url, "detail": detail}
