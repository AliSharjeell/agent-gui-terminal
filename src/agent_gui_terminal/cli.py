"""Unified cross-platform CLI (`agui`) for Windows Terminal (WSL2), native Linux, and macOS."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Optional

import httpx
import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .attach_tui import attach_terminal
from .config import DAEMON_HOST, DAEMON_PORT, DAEMON_URL, WSL_DISTRO, is_windows
from .docs_content import get_docs_markdown, get_skill_markdown

app = typer.Typer(
    name="agui",
    help="Multi-GUI mini-OS orchestrator for computer-use & browser-use agents. Run bare `agui` for Easy Mode TUI.",
    invoke_without_command=True,
    add_completion=False,
)
console = Console()


@app.callback()
def _root_callback(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        if sys.stdin.isatty() and sys.stdout.isatty():
            from .tui_menu import run_easy_tui

            _ensure_daemon()
            run_easy_tui(DAEMON_URL)
        else:
            typer.echo(ctx.get_help())


def _default_agent(agent: str | None) -> str | None:
    return agent or os.environ.get("AGUI_AGENT_ID") or None


def _daemon_healthy() -> bool:
    try:
        r = httpx.get(f"{DAEMON_URL}/api/health", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def _ensure_daemon() -> None:
    """Start the background daemon automatically if not already running."""
    if _daemon_healthy():
        return

    sys_name = platform.system().lower()
    if sys_name == "windows":
        # Spawn a hidden independent Windows `wsl.exe` process via WMI Win32_Process.Create
        # (ShowWindow=0) using -EncodedCommand so zero shell-escaping bugs can occur and the
        # WSL2 distro stays alive past Microsoft's 15-second idle shutdown timer.
        import base64

        wsl_inner = (
            "export PATH=$HOME/.local/bin:$HOME/.agent-gui-terminal/venv/bin:$PATH; "
            "mkdir -p $HOME/.agent-gui-terminal/logs; "
            "exec $HOME/.agent-gui-terminal/venv/bin/agui-daemon >> $HOME/.agent-gui-terminal/logs/daemon.log 2>&1"
        )
        ps_script = (
            "$si = New-CimInstance -ClassName Win32_ProcessStartup "
            "-Property @{ ShowWindow = [uint16]0 } -ClientOnly\n"
            f"$cmd = 'wsl.exe -d {WSL_DISTRO} -- bash -lc \"{wsl_inner}\"'\n"
            "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            "-Arguments @{ CommandLine = $cmd; ProcessStartupInformation = $si }\n"
            "exit $r.ReturnValue\n"
        )
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            check=False,
            timeout=10,
        )
        if res.returncode != 0:
            # Fallback if WMI/CIM is disabled
            subprocess.Popen(
                ["wsl.exe", "-d", WSL_DISTRO, "--", "bash", "-lc", wsl_inner],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
    elif sys_name == "linux":
        log_dir = Path.home() / ".agent-gui-terminal" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "daemon.log", "ab") as fh:
            subprocess.Popen(
                [sys.executable, "-m", "agent_gui_terminal.server"],
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    elif sys_name == "darwin":
        # On macOS, check if Docker container 'agent-gui-terminal' exists and start it
        if shutil.which("docker"):
            subprocess.run(
                ["docker", "start", "agent-gui-terminal"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    deadline = time.time() + 10.0
    while time.time() < deadline:
        if _daemon_healthy():
            return
        time.sleep(0.25)

    console.print(
        f"[red]Daemon not reachable at {DAEMON_URL}.[/red]\n"
        f"Run [bold]agui setup[/bold] (Windows/Linux/macOS) or [bold]agui daemon[/bold] first."
    )
    raise typer.Exit(code=1)


def _api(method: str, path: str, *, json_body: dict[str, Any] | None = None, params: dict[str, Any] | None = None) -> dict[str, Any]:
    _ensure_daemon()
    try:
        resp = httpx.request(
            method,
            f"{DAEMON_URL}{path}",
            json=json_body,
            params=params,
            timeout=30.0,
        )
    except httpx.RequestError as exc:
        console.print(f"[red]Request error:[/red] {exc}")
        raise typer.Exit(code=1)

    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        if isinstance(detail, dict):
            console.print(json.dumps(detail, indent=2))
        else:
            console.print(f"[red]Error ({resp.status_code}):[/red] {detail}")
        raise typer.Exit(code=2 if resp.status_code in (409, 423) else 1)

    return resp.json()


def _print_json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2))


@app.command("version")
def cmd_version() -> None:
    """Print version and runtime platform."""
    typer.echo(f"agent-gui-terminal {__version__} ({platform.system()} / {DAEMON_URL})")


@app.command("daemon")
def cmd_daemon(
    host: str = typer.Option(DAEMON_HOST, "--host"),
    port: int = typer.Option(DAEMON_PORT, "--port"),
) -> None:
    """Run the orchestrator daemon in the foreground (Linux/WSL2)."""
    import uvicorn

    uvicorn.run("agent_gui_terminal.server:app", host=host, port=port, log_level="info")


@app.command("setup")
def cmd_setup() -> None:
    """Install/verify the virtual desktop stack (Xvfb, Openbox, noVNC, Chrome, apps, trycua cua-driver)."""
    repo_root = Path(__file__).resolve().parents[2]
    sys_name = platform.system().lower()

    if sys_name == "windows":
        # Convert Windows path to /mnt/<drive>/...
        drive = repo_root.drive.rstrip(":").lower()
        rest = repo_root.as_posix().split(":", 1)[-1]
        wsl_repo = f"/mnt/{drive}{rest}"
        console.print(f"[dim]Running WSL2 setup inside distro '{WSL_DISTRO}'...[/dim]")
        res = subprocess.run(
            ["wsl", "-d", WSL_DISTRO, "--", "bash", f"{wsl_repo}/scripts/wsl_setup.sh", wsl_repo]
        )
        raise typer.Exit(code=res.returncode)
    elif sys_name == "linux":
        script = repo_root / "scripts" / "linux_setup.sh"
        res = subprocess.run(["bash", str(script), str(repo_root)])
        raise typer.Exit(code=res.returncode)
    elif sys_name == "darwin":
        script = repo_root / "scripts" / "macos_setup.sh"
        res = subprocess.run(["bash", str(script), str(repo_root)])
        raise typer.Exit(code=res.returncode)
    else:
        console.print(f"[red]Unsupported OS: {sys_name}[/red]")
        raise typer.Exit(code=1)


@app.command("health")
def cmd_health(json_out: bool = typer.Option(False, "--json")) -> None:
    """Check daemon health and trycua driver availability."""
    data = _api("GET", "/api/health")
    if json_out:
        _print_json(data)
        return
    console.print(
        f"[green]ok[/green]  v{data['version']}  "
        f"guis={data['sessions_total']} (active={data['sessions_active']})  "
        f"cua-driver={'ready' if data['cua_driver_installed'] else 'fallback'}"
    )


@app.command("ls")
def cmd_ls(
    active: bool = typer.Option(False, "--active", "--busy", help="Only show GUIs actively leased/used by agents or needing human."),
    needs_human: bool = typer.Option(False, "--needs-human", help="Only show GUIs waiting on human action."),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON for agents."),
) -> None:
    """List mini-GUIs, active agent leases, displays, CDP URLs, and live noVNC links."""
    data = _api("GET", "/api/guis", params={"active_only": active, "needs_human": needs_human})
    guis = data.get("guis", [])
    if json_out:
        _print_json(data)
        return

    if not guis:
        console.print("[dim]No matching mini-GUIs running. Spawn one with: agui spawn --agent <id>[/dim]")
        return

    table = Table(show_header=True, header_style="dim", box=None, pad_edge=False)
    table.add_column("NAME", style="bold")
    table.add_column("DISP")
    table.add_column("STATUS")
    table.add_column("AGENT")
    table.add_column("APP / ACTION", style="dim")
    table.add_column("CDP")
    table.add_column("LIVE VIEW")

    for g in guis:
        status = g["status"]
        if status == "needs_human":
            st = "[yellow]needs_human[/yellow]"
        elif status == "busy":
            st = "[green]active[/green]"
        else:
            st = "[dim]free[/dim]"
        lease = g.get("lease") or {}
        owner = lease.get("agent_id") or ("master" if g.get("is_master") else "-")
        detail = (
            (g.get("human_request") or {}).get("reason")
            if status == "needs_human"
            else (lease.get("last_action") or g.get("active_app") or "-")
        )
        table.add_row(
            g["name"],
            g["display"],
            st,
            owner,
            str(detail)[:36],
            f":{g['cdp_port']}",
            f"http://127.0.0.1:{g['novnc_port']}",
        )
    console.print(table)


@app.command("master")
def cmd_master(
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Open the master GUI in your browser."),
    url: Optional[str] = typer.Option(None, "--url", help="Initial URL to open in master Chrome."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Start (or show) the persistent 'master' login GUI whose sessions clone to all workers."""
    data = _api(
        "POST",
        "/api/guis",
        json_body={"name": "master", "is_master": True, "from_master": False, "url": url},
    )
    gui = data["gui"]
    if open_browser and not json_out:
        webbrowser.open(gui["novnc_url"])
    if json_out:
        _print_json(data)
    else:
        console.print(
            f"[bold]master[/bold] ready on {gui['display']}  live: {gui['novnc_url']}\n"
            f"[dim]Log into your apps here once; workers spawned with --from-master inherit these sessions.[/dim]"
        )


@app.command("spawn")
def cmd_spawn(
    name: Optional[str] = typer.Argument(None, help="Optional GUI name (auto-generated if omitted)."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a", help="Exclusive agent ID leasing this GUI."),
    width: int = typer.Option(1280, "--width"),
    height: int = typer.Option(800, "--height"),
    from_master: bool = typer.Option(True, "--from-master/--fresh", help="Clone logged-in Chrome sessions from master."),
    browser: bool = typer.Option(True, "--browser/--no-browser", help="Launch Chrome automatically."),
    url: Optional[str] = typer.Option(None, "--url", help="Initial URL to open."),
    app_name: Optional[str] = typer.Option(None, "--app", help="Launch a desktop app instead (galculator, mousepad, xterm, xcalc)."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Spawn a new isolated mini-GUI (pre-logged-in from master by default)."""
    agent_id = _default_agent(agent)
    data = _api(
        "POST",
        "/api/guis",
        json_body={
            "name": name,
            "agent_id": agent_id,
            "width": width,
            "height": height,
            "from_master": from_master,
            "launch_browser": browser and not bool(app_name),
            "url": url,
            "app": app_name,
        },
    )
    gui = data["gui"]
    if json_out:
        _print_json(data)
        return
    console.print(
        f"[bold]{gui['name']}[/bold] spawned  display={gui['display']}  "
        f"owner={agent_id or 'free'}  cdp={gui['cdp_url']}  view={gui['novnc_url']}"
    )


@app.command("stop")
def cmd_stop(
    name: str = typer.Argument(..., help="GUI name to stop and destroy."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    force: bool = typer.Option(False, "--force", "-f"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Stop a mini-GUI and terminate its Xvfb/Openbox/noVNC processes."""
    data = _api(
        "DELETE",
        f"/api/guis/{name}",
        params={"agent_id": _default_agent(agent), "force": force},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"[dim]stopped[/dim] {name} ({data.get('display')})")


@app.command("claim")
def cmd_claim(
    name: str = typer.Argument(...),
    agent: str = typer.Option(..., "--agent", "-a", help="Your unique agent ID."),
    ttl: int = typer.Option(1800, "--ttl"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Acquire an exclusive lease on a free GUI (fails with 409 if another agent holds it)."""
    data = _api("POST", f"/api/guis/{name}/claim", json_body={"agent_id": agent, "ttl_seconds": ttl})
    if json_out:
        _print_json(data)
    else:
        console.print(f"[green]claimed[/green] {name} for agent '{agent}'")


@app.command("release")
def cmd_release(
    name: str = typer.Argument(...),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    force: bool = typer.Option(False, "--force", "-f"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Release an agent lease so another agent can use this GUI."""
    data = _api("POST", f"/api/guis/{name}/release", json_body={"agent_id": _default_agent(agent), "force": force})
    if json_out:
        _print_json(data)
    else:
        console.print(f"[dim]released[/dim] {name}")


@app.command("need-human")
def cmd_need_human(
    name: str = typer.Argument(...),
    reason: str = typer.Option(..., "--reason", "-r", help="What the user needs to do (e.g. 'Please log into GitHub')."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    app_or_url: Optional[str] = typer.Option(None, "--target"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Pause agent control and request human intervention (login, 2FA, CAPTCHA)."""
    data = _api(
        "POST",
        f"/api/guis/{name}/need-human",
        json_body={"reason": reason, "agent_id": _default_agent(agent), "app_or_url": app_or_url},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(data["message_for_user"])


@app.command("resume")
def cmd_resume(
    name: str = typer.Argument(...),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Mark a human-intervention request resolved and hand the GUI back to the agent."""
    data = _api("POST", f"/api/guis/{name}/resume", json_body={})
    if json_out:
        _print_json(data)
    else:
        console.print(f"[green]resumed[/green] {name} — handed back to agent")


@app.command("sync-back")
def cmd_sync_back(
    name: str = typer.Argument(...),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Copy updated browser cookies & storage from a worker GUI back into master."""
    data = _api("POST", f"/api/guis/{name}/sync-back")
    if json_out:
        _print_json(data)
    else:
        console.print(f"[green]synced[/green] {data.get('synced_items', 0)} auth items from '{name}' -> master")


# ---- Direct CUA driver actions ----


@app.command("move")
def cmd_move(
    name: str = typer.Argument(...),
    x: int = typer.Argument(...),
    y: int = typer.Argument(...),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    instant: bool = typer.Option(False, "--instant", help="Disable smooth cursor glide."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Move cursor to (x, y) with smooth lightweight glide animation."""
    data = _api(
        "POST",
        f"/api/guis/{name}/move",
        json_body={"x": x, "y": y, "agent_id": _default_agent(agent), "smooth": not instant},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"moved {name} -> ({x}, {y})")


@app.command("click")
def cmd_click(
    name: str = typer.Argument(...),
    x: int = typer.Argument(...),
    y: int = typer.Argument(...),
    button: str = typer.Option("left", "--button", "-b"),
    clicks: int = typer.Option(1, "--clicks", "-c"),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    instant: bool = typer.Option(False, "--instant"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Click at (x, y) inside a mini-GUI."""
    data = _api(
        "POST",
        f"/api/guis/{name}/click",
        json_body={
            "x": x,
            "y": y,
            "button": button,
            "clicks": clicks,
            "agent_id": _default_agent(agent),
            "smooth": not instant,
        },
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"clicked {name} ({button} x{clicks}) at ({x}, {y})")


@app.command("drag")
def cmd_drag(
    name: str = typer.Argument(...),
    from_x: int = typer.Argument(...),
    from_y: int = typer.Argument(...),
    to_x: int = typer.Argument(...),
    to_y: int = typer.Argument(...),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Drag mouse from (from_x, from_y) to (to_x, to_y)."""
    data = _api(
        "POST",
        f"/api/guis/{name}/drag",
        json_body={
            "from_x": from_x,
            "from_y": from_y,
            "to_x": to_x,
            "to_y": to_y,
            "agent_id": _default_agent(agent),
        },
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"dragged {name} ({from_x},{from_y}) -> ({to_x},{to_y})")


@app.command("scroll")
def cmd_scroll(
    name: str = typer.Argument(...),
    delta_y: int = typer.Argument(-3, help="Negative scrolls down, positive scrolls up."),
    x: Optional[int] = typer.Option(None, "--x"),
    y: Optional[int] = typer.Option(None, "--y"),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Scroll inside a mini-GUI."""
    data = _api(
        "POST",
        f"/api/guis/{name}/scroll",
        json_body={"x": x, "y": y, "delta_y": delta_y, "agent_id": _default_agent(agent)},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"scrolled {name} delta={delta_y}")


@app.command("type")
def cmd_type(
    name: str = typer.Argument(...),
    text: str = typer.Argument(...),
    enter: bool = typer.Option(False, "--enter"),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Type literal text into the focused window of a mini-GUI."""
    data = _api(
        "POST",
        f"/api/guis/{name}/type",
        json_body={"text": text, "enter": enter, "agent_id": _default_agent(agent)},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"typed {len(text)} chars into {name}")


@app.command("key")
def cmd_key(
    name: str = typer.Argument(...),
    keys: str = typer.Argument(..., help="X11 key combo, e.g. Return, ctrl+l, Alt+F4."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Press a key or shortcut inside a mini-GUI."""
    data = _api("POST", f"/api/guis/{name}/key", json_body={"keys": keys, "agent_id": _default_agent(agent)})
    if json_out:
        _print_json(data)
    else:
        console.print(f"pressed {keys} in {name}")


@app.command("open")
def cmd_open(
    name: str = typer.Argument(...),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Open a URL in Chrome."),
    app_name: Optional[str] = typer.Option(None, "--app", help="Open a desktop app (galculator, mousepad, xterm, xcalc, xclock)."),
    command: Optional[str] = typer.Option(None, "--cmd", help="Run an arbitrary GUI command."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Open a URL or desktop application inside a mini-GUI."""
    data = _api(
        "POST",
        f"/api/guis/{name}/open",
        json_body={"url": url, "app": app_name, "command": command, "agent_id": _default_agent(agent)},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"opened {data.get('opened')} in {name}")


@app.command("shot")
def cmd_shot(
    name: str = typer.Argument(...),
    output: Path = typer.Option(Path("screenshot.png"), "--out", "-o"),
) -> None:
    """Capture a PNG screenshot of a mini-GUI."""
    _ensure_daemon()
    resp = httpx.get(f"{DAEMON_URL}/api/guis/{name}/screenshot", params={"fmt": "png"}, timeout=15.0)
    if resp.status_code != 200:
        console.print(f"[red]Screenshot failed ({resp.status_code}):[/red] {resp.text}")
        raise typer.Exit(code=1)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(resp.content)
    console.print(f"saved {output.resolve()} ({len(resp.content)} bytes)")


@app.command("state")
def cmd_state(
    name: str = typer.Argument(...),
    json_out: bool = typer.Option(True, "--json/--pretty"),
) -> None:
    """Inspect windows, cursor coordinates, and trycua cua-driver tools for a mini-GUI."""
    data = _api("GET", f"/api/guis/{name}/state")
    if json_out:
        _print_json(data)
    else:
        console.print(data)


@app.command("cua-doctor")
def cmd_cua_doctor(name: str = typer.Argument(...)) -> None:
    """Run trycua cua-driver doctor scoped to a mini-GUI's DISPLAY."""
    _print_json(_api("GET", f"/api/guis/{name}/cua-doctor"))


@app.command("cua")
def cmd_cua_tool(
    name: str = typer.Argument(...),
    tool: str = typer.Argument(..., help="Native trycua cua-driver MCP tool name (e.g. get_desktop_state)."),
    args: str = typer.Option("{}", "--args", help="JSON object of tool arguments."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
) -> None:
    """Call any native trycua cua-driver tool directly against a mini-GUI."""
    parsed = json.loads(args)
    data = _api(
        "POST",
        f"/api/guis/{name}/cua-tool",
        json_body={"tool": tool, "arguments": parsed, "agent_id": _default_agent(agent)},
    )
    _print_json(data)


@app.command("window")
def cmd_window(
    name: str = typer.Argument(..., help="Mini-GUI name."),
    action: str = typer.Argument(
        "tile",
        help="Hyprland-style action: tile | fullscreen | unfullscreen | maximize | left | right | focus | close",
    ),
    title: Optional[str] = typer.Option(None, "--title", "-t", help="Match window by substring."),
    window_id: Optional[str] = typer.Option(None, "--id", help="Match window by X11 hex ID."),
    gap: int = typer.Option(10, "--gap", help="Hyprland tile gap in pixels."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Hyprland-style window tiling, snapping, focus, and fullscreen toggle."""
    data = _api(
        "POST",
        f"/api/guis/{name}/window",
        json_body={
            "action": action,
            "title": title,
            "window_id": window_id,
            "gap": gap,
            "agent_id": _default_agent(agent),
        },
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"window[{action}] on {name}: ok={data.get('ok')}")


# ---- Live Viewing (Web & In-Terminal) ----


@app.command("view")
def cmd_view(
    name: Optional[str] = typer.Argument(None, help="Optional single GUI to open; omit for the dark-zinc multi-GUI grid."),
    pop: bool = typer.Option(False, "--pop", help="Open in a clean borderless app window (Edge/Chrome --app)."),
) -> None:
    """Open the minimal dark-zinc live multi-GUI viewer in your browser."""
    _ensure_daemon()
    if name:
        gui = _api("GET", f"/api/guis/{name}")["gui"]
        target_url = gui["novnc_url"]
    else:
        target_url = DAEMON_URL

    if pop:
        for browser in ("msedge", "chrome", "google-chrome", "chromium"):
            exe = shutil.which(browser)
            if exe:
                subprocess.Popen([exe, f"--app={target_url}"])
                console.print(f"opened pop-out window -> {target_url}")
                return
    webbrowser.open(target_url)
    console.print(f"opened {target_url}")


@app.command("tui")
def cmd_tui() -> None:
    """Open the interactive Easy Mode terminal control center."""
    from .tui_menu import run_easy_tui

    _ensure_daemon()
    run_easy_tui(DAEMON_URL)


@app.command("attach")
def cmd_attach(
    name: str = typer.Argument(..., help="Mini-GUI name to attach to interactively inside your terminal."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    fps: float = typer.Option(5.0, "--fps", help="Refresh rate (1-15 FPS)."),
    sixel: bool = typer.Option(False, "--sixel", help="Use Sixel pixel graphics (Windows Terminal 1.22+, WezTerm, iTerm2)."),
) -> None:
    """Attach live inside your terminal with mouse clicks, scroll, and keyboard (Ctrl+] to detach)."""
    _ensure_daemon()
    attach_terminal(DAEMON_URL, name, agent_id=_default_agent(agent), fps=fps, sixel=sixel)


# ---- Agent Skills, Docs & MCP ----


@app.command("skill")
def cmd_skill() -> None:
    """Print the built-in agent SKILL.md operating guide so agents never get stuck."""
    typer.echo(get_skill_markdown())


@app.command("docs")
def cmd_docs() -> None:
    """Print the built-in CLI & agent workflow documentation."""
    typer.echo(get_docs_markdown())


@app.command("mcp")
def cmd_mcp() -> None:
    """Run the stdio MCP server exposing all multi-GUI + trycua driver tools to external agents."""
    from .mcp_server import run_mcp_stdio

    _ensure_daemon()
    run_mcp_stdio()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
