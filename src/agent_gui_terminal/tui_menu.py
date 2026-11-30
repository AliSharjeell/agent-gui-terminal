"""Interactive Easy Mode Terminal Control Center (`agui` with no args / `agui tui`).

Designed for ordinary human users: navigate running mini-GUIs with arrow keys
and trigger actions with single keypresses — no flags to memorize. External AI
agents continue using non-interactive subcommands (`agui ls --json`, etc.).
"""

from __future__ import annotations

import os
import sys
import webbrowser
from typing import Any

import httpx
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .attach_tui import attach_terminal
from .config import DAEMON_URL


def _read_key() -> str:
    """Read a single logical keypress across Windows, macOS, and Linux."""
    if os.name == "nt":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ext = msvcrt.getwch()
            return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(ext, "")
        if ch == "\r":
            return "ENTER"
        if ch == "\x1b":
            return "ESC"
        if ch == "\x03":
            return "q"
        return ch
    else:
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                seq = sys.stdin.read(2) if _stdin_has_data(0.02) else ""
                if seq == "[A":
                    return "UP"
                if seq == "[B":
                    return "DOWN"
                if seq == "[C":
                    return "RIGHT"
                if seq == "[D":
                    return "LEFT"
                return "ESC"
            if ch in ("\r", "\n"):
                return "ENTER"
            if ch == "\x03":
                return "q"
            return ch
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _stdin_has_data(timeout: float) -> bool:
    import select

    r, _, _ = select.select([sys.stdin], [], [], timeout)
    return bool(r)


def _render_screen(
    console: Console,
    health: dict[str, Any],
    guis: list[dict[str, Any]],
    selected_idx: int,
    status_msg: str,
    mode: str,
) -> None:
    console.clear()
    active_cnt = sum(1 for g in guis if g.get("lease") or g["status"] in ("busy", "needs_human"))
    cua_ok = "ready" if health.get("cua_driver_installed") else "fallback"

    head = Text()
    head.append("agui", style="bold white")
    head.append(f"  {active_cnt} active · {len(guis)} total", style="bright_black")
    head.append("   |   ", style="bright_black")
    head.append(f"trycua: {cua_ok}", style="dim")
    head.append("   |   ", style="bright_black")
    head.append(DAEMON_URL, style="dim")
    console.print(head)
    console.print()

    if mode == "spawn_picker":
        picker = Text()
        picker.append("Spawn new mini-GUI (shared logins from master)\n\n", style="bold white")
        picker.append("  [1] ", style="bold cyan")
        picker.append("Browser (Chrome — pre-logged-in from master)\n", style="white")
        picker.append("  [2] ", style="bold cyan")
        picker.append("Clean Mini-OS Desktop (wallpaper + macOS bar & dock)\n", style="white")
        picker.append("  [3] ", style="bold cyan")
        picker.append("Notes (Mousepad)\n", style="white")
        picker.append("  [4] ", style="bold cyan")
        picker.append("Terminal (xfce4-terminal)\n", style="white")
        picker.append("  [5] ", style="bold cyan")
        picker.append("Files (pcmanfm)\n", style="white")
        picker.append("  [6] ", style="bold cyan")
        picker.append("Calculator (galculator)\n\n", style="white")
        picker.append("  Press 1-6 to spawn, or Esc to cancel", style="bright_black")
        console.print(Panel(picker, border_style="bright_black", padding=(1, 2)))
        return

    if not guis:
        empty = Text()
        empty.append("No mini-GUIs running yet.\n\n", style="dim")
        empty.append("  Press ", style="bright_black")
        empty.append("n", style="bold white")
        empty.append(" to spawn a new mini-GUI, or ", style="bright_black")
        empty.append("m", style="bold white")
        empty.append(" to start your master login desktop.", style="bright_black")
        console.print(Panel(empty, border_style="bright_black", padding=(1, 2)))
    else:
        table = Table(show_header=True, header_style="bright_black", box=None, expand=True, pad_edge=False)
        table.add_column("", width=2)
        table.add_column("GUI", style="bold")
        table.add_column("DISP", width=6)
        table.add_column("STATUS", width=13)
        table.add_column("AGENT", width=14)
        table.add_column("ACTIVITY / NOTE")
        table.add_column("LIVE", justify="right", style="dim")

        for idx, g in enumerate(guis):
            is_sel = idx == selected_idx
            pointer = "▸" if is_sel else " "
            row_style = "on grey15" if is_sel else ""

            st = g["status"]
            if st == "needs_human":
                st_txt = "[yellow]● needs human[/yellow]"
            elif st == "busy":
                st_txt = "[green]● active[/green]"
            else:
                st_txt = "[bright_black]○ free[/bright_black]"

            lease = g.get("lease") or {}
            owner = lease.get("agent_id") or ("master" if g.get("is_master") else "-")
            detail = (
                (g.get("human_request") or {}).get("reason")
                if st == "needs_human"
                else (lease.get("last_action") or g.get("active_app") or "-")
            )
            table.add_row(
                f"[white]{pointer}[/white]",
                g["name"],
                g["display"],
                st_txt,
                owner,
                str(detail)[:44],
                f":{g['novnc_port']}",
                style=row_style,
            )

        console.print(Panel(table, border_style="bright_black", padding=(0, 1)))

    console.print()
    if status_msg:
        console.print(Text(f"  {status_msg}", style="dim"))
        console.print()

    hints = Text()
    pairs = [
        ("↑/↓", "select"),
        ("enter", "attach"),
        ("v", "web grid"),
        ("n", "new"),
        ("m", "master"),
        ("t", "tile"),
        ("f", "fullscreen"),
        ("h", "hand back"),
        ("s", "sync"),
        ("x", "stop"),
        ("r", "refresh"),
        ("q", "quit"),
    ]
    for i, (k, label) in enumerate(pairs):
        if i:
            hints.append("  ·  ", style="bright_black")
        hints.append(k, style="bold white")
        hints.append(f" {label}", style="bright_black")
    console.print(hints)


def run_easy_tui(daemon_url: str = DAEMON_URL) -> None:
    """Launch the interactive Easy Mode terminal control center."""
    console = Console()
    client = httpx.Client(base_url=daemon_url, timeout=20.0)
    selected = 0
    status_msg = "ready"
    mode = "list"

    try:
        while True:
            try:
                health = client.get("/api/health").json()
                guis = client.get("/api/guis").json().get("guis", [])
            except Exception as exc:
                health = {}
                guis = []
                status_msg = f"daemon error: {exc}"

            if guis:
                selected = max(0, min(selected, len(guis) - 1))
            else:
                selected = 0

            _render_screen(console, health, guis, selected, status_msg, mode)
            key = _read_key()

            if mode == "spawn_picker":
                presets: dict[str, tuple[str, dict[str, Any]]] = {
                    "1": ("browser", {"from_master": True, "launch_browser": True}),
                    "2": ("desktop", {"from_master": True, "launch_browser": False}),
                    "3": ("notes", {"from_master": False, "launch_browser": False, "app": "mousepad"}),
                    "4": ("terminal", {"from_master": False, "launch_browser": False, "app": "terminal"}),
                    "5": ("files", {"from_master": False, "launch_browser": False, "app": "files"}),
                    "6": ("calc", {"from_master": False, "launch_browser": False, "app": "galculator"}),
                }
                if key in presets:
                    label, body = presets[key]
                    try:
                        res = client.post("/api/guis", json=body)
                        res.raise_for_status()
                        created = res.json()["gui"]
                        status_msg = f"spawned {created['name']} ({created['display']}) [{label}]"
                    except Exception as exc:
                        status_msg = f"spawn failed: {exc}"
                mode = "list"
                continue

            if key in ("q", "Q"):
                break
            elif key == "UP" and guis:
                selected = (selected - 1) % len(guis)
            elif key == "DOWN" and guis:
                selected = (selected + 1) % len(guis)
            elif key in ("r", "R"):
                status_msg = "refreshed"
            elif key in ("n", "N"):
                mode = "spawn_picker"
            elif key in ("m", "M"):
                try:
                    res = client.post(
                        "/api/guis",
                        json={"name": "master", "is_master": True, "from_master": False},
                    )
                    res.raise_for_status()
                    gui = res.json()["gui"]
                    webbrowser.open(gui["novnc_url"])
                    status_msg = f"master ready on {gui['display']} — opened in browser"
                except Exception as exc:
                    status_msg = f"master error: {exc}"
            elif key == "v":
                webbrowser.open(daemon_url)
                status_msg = f"opened dark zinc grid -> {daemon_url}"
            elif key == "V" and guis:
                webbrowser.open(guis[selected]["novnc_url"])
                status_msg = f"opened {guis[selected]['name']} in browser"
            elif key in ("ENTER", "a", "A") and guis:
                name = guis[selected]["name"]
                attach_terminal(daemon_url, name)
                status_msg = f"detached from {name}"
            elif key in ("t", "T") and guis:
                name = guis[selected]["name"]
                r = client.post(f"/api/guis/{name}/window", json={"action": "tile"})
                status_msg = f"tiled windows in {name}" if r.status_code < 400 else r.text
            elif key in ("f", "F") and guis:
                name = guis[selected]["name"]
                r = client.post(f"/api/guis/{name}/window", json={"action": "fullscreen"})
                status_msg = f"fullscreen toggled on {name}" if r.status_code < 400 else r.text
            elif key in ("h", "H") and guis:
                name = guis[selected]["name"]
                r = client.post(f"/api/guis/{name}/resume", json={})
                status_msg = f"handed {name} back to agent" if r.status_code < 400 else r.text
            elif key in ("s", "S") and guis:
                name = guis[selected]["name"]
                r = client.post(f"/api/guis/{name}/sync-back")
                status_msg = f"synced cookies from {name} -> master" if r.status_code < 400 else r.text
            elif key in ("x", "X") and guis:
                name = guis[selected]["name"]
                r = client.delete(f"/api/guis/{name}", params={"force": True})
                status_msg = f"stopped {name}" if r.status_code < 400 else r.text
    finally:
        console.clear()
        client.close()
