"""Unified cross-platform CLI (`agui`) for Windows Terminal (WSL2), native Linux, and macOS."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from enum import Enum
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
        r = httpx.get(f"{DAEMON_URL}/api/ping", timeout=3.0)
        if r.status_code == 200:
            return True
    except Exception:
        pass
    try:
        r = httpx.get(f"{DAEMON_URL}/api/health", timeout=4.5)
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
        # (ShowWindow=0) pointing directly at scripts/start_daemon.sh so zero shell-escaping
        # bugs occur and WSL2 stays alive past Microsoft's 15-second idle shutdown timer.
        import base64

        repo_root = Path(__file__).resolve().parents[2]
        drive = repo_root.drive.rstrip(":").lower()
        rest = repo_root.as_posix().split(":", 1)[-1]
        wsl_script = f"/mnt/{drive}{rest}/scripts/start_daemon.sh"
        cmdline = f"wsl.exe -d {WSL_DISTRO} -- bash {wsl_script}"

        ps_script = (
            "$si = New-CimInstance -ClassName Win32_ProcessStartup "
            "-Property @{ ShowWindow = [uint16]0 } -ClientOnly\n"
            f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            f"-Arguments @{{ CommandLine = '{cmdline}'; ProcessStartupInformation = $si }}\n"
            "exit $r.ReturnValue\n"
        )
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=no_window,
            check=False,
            timeout=20,
        )
        if res.returncode != 0:
            subprocess.Popen(
                ["wsl.exe", "-d", WSL_DISTRO, "--", "bash", wsl_script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=no_window,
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

    deadline = time.time() + 20.0
    while time.time() < deadline:
        if _daemon_healthy():
            return
        time.sleep(0.25)

    console.print(
        f"[red]Daemon not reachable at {DAEMON_URL}.[/red]\n"
        f"Run [bold]agui setup[/bold] (Windows/Linux/macOS) or [bold]agui daemon[/bold] first."
    )
    raise typer.Exit(code=1)


def _api(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    _ensure_daemon()
    try:
        resp = httpx.request(
            method,
            f"{DAEMON_URL}{path}",
            json=json_body,
            params=params,
            timeout=timeout,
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


def _to_wsl_path(path: Path) -> str:
    resolved = path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    rest = resolved.as_posix().split(":", 1)[-1]
    return f"/mnt/{drive}{rest}"


def _sync_agent_skills(repo_dir: Path) -> list[str]:
    """Copy skills/agent-gui-terminal/SKILL.md into standard detected AI agent skill directories."""
    skill_src = repo_dir / "skills" / "agent-gui-terminal" / "SKILL.md"
    if not skill_src.exists():
        return []
    home = Path.home()
    targets: list[Path] = [home / ".agents" / "skills" / "agent-gui-terminal"]
    for agent_root in (
        home / ".gemini" / "antigravity",
        home / ".claude",
        home / ".codex",
        home / ".cursor",
    ):
        if agent_root.exists():
            targets.append(agent_root / "skills" / "agent-gui-terminal")
    synced: list[str] = []
    for target in targets:
        try:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(skill_src, target / "SKILL.md")
            synced.append(str(target / "SKILL.md"))
        except OSError:
            pass
    return synced


def _find_update_repo(explicit_dir: Path | None = None) -> Path:
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(explicit_dir)
    env_dir = os.environ.get("AGUI_INSTALL_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(Path(__file__).resolve().parents[2])
    candidates.append(Path.home() / ".agent-gui-terminal" / "src")
    for cand in candidates:
        if cand and (cand / ".git").exists():
            return cand.resolve()
    raise RuntimeError(
        "No git checkout of agent-gui-terminal found. Re-install via install.ps1 / install.sh or pass --dir <repo-path>."
    )


@app.command("update")
def cmd_update(
    branch: str = typer.Option("main", "--branch", "-b", help="GitHub branch to pull from."),
    repo_dir: Optional[Path] = typer.Option(None, "--dir", help="Optional git checkout directory to update."),
    restart: bool = typer.Option(True, "--restart/--no-restart", help="Restart agui-daemon after updating so new routes & features take effect immediately."),
    run_setup: bool = typer.Option(False, "--setup", help="Also re-run `agui setup` to refresh OS/WSL2/Docker dependencies."),
    force: bool = typer.Option(False, "--force", "-f", help="Force reinstall, skill re-sync, and daemon restart even if already on latest commit."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Update agent-gui-terminal from the latest GitHub commit, sync agent skills, and refresh the daemon."""
    try:
        repo = _find_update_repo(repo_dir)
    except RuntimeError as exc:
        if json_out:
            _print_json({"ok": False, "error": str(exc)})
        else:
            console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    old_commit = _git("rev-parse", "--short", "HEAD").stdout.strip() or "unknown"
    status_out = _git("status", "--porcelain").stdout.strip()
    if status_out:
        msg = f"Local uncommitted changes in {repo} prevent fast-forward update. Commit or stash them first."
        if json_out:
            _print_json({"ok": False, "error": msg, "repo_dir": str(repo), "dirty": True})
        else:
            console.print(f"[yellow]{msg}[/yellow]")
        raise typer.Exit(code=1)

    fetch = _git("fetch", "origin", branch)
    if fetch.returncode != 0:
        msg = f"git fetch failed: {(fetch.stderr or fetch.stdout).strip()}"
        if json_out:
            _print_json({"ok": False, "error": msg, "repo_dir": str(repo)})
        else:
            console.print(f"[red]{msg}[/red]")
        raise typer.Exit(code=1)

    pull = _git("pull", "--ff-only", "origin", branch)
    if pull.returncode != 0:
        msg = f"git pull --ff-only failed: {(pull.stderr or pull.stdout).strip()}"
        if json_out:
            _print_json({"ok": False, "error": msg, "repo_dir": str(repo)})
        else:
            console.print(f"[red]{msg}[/red]")
        raise typer.Exit(code=1)

    new_commit = _git("rev-parse", "--short", "HEAD").stdout.strip() or old_commit
    updated = old_commit != new_commit
    commits: list[str] = []
    if updated:
        log_res = _git("log", "--oneline", f"{old_commit}..{new_commit}")
        commits = [line.strip() for line in log_res.stdout.splitlines() if line.strip()]

    reinstalled = False
    wsl_reinstalled = False
    daemon_restarted = False
    sys_name = platform.system().lower()

    if updated or force or run_setup:
        pip_res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "-e", str(repo)],
            capture_output=True,
            text=True,
            check=False,
        )
        reinstalled = pip_res.returncode == 0

        if sys_name == "windows" and shutil.which("wsl"):
            wsl_repo = _to_wsl_path(repo)
            wsl_pip = subprocess.run(
                [
                    "wsl",
                    "-d",
                    WSL_DISTRO,
                    "--",
                    "bash",
                    "-lc",
                    f"if [ -x \"$HOME/.agent-gui-terminal/venv/bin/pip\" ]; then "
                    f"\"$HOME/.agent-gui-terminal/venv/bin/pip\" install -q -e '{wsl_repo}'; fi",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            wsl_reinstalled = wsl_pip.returncode == 0

    skills_synced = _sync_agent_skills(repo)

    if run_setup:
        if sys_name == "windows":
            wsl_repo = _to_wsl_path(repo)
            subprocess.run(["wsl", "-d", WSL_DISTRO, "--", "bash", f"{wsl_repo}/scripts/wsl_setup.sh", wsl_repo], check=False)
        elif sys_name == "linux":
            subprocess.run(["bash", str(repo / "scripts" / "linux_setup.sh"), str(repo)], check=False)
        elif sys_name == "darwin":
            subprocess.run(["bash", str(repo / "scripts" / "macos_setup.sh"), str(repo)], check=False)

    if restart and (updated or force or run_setup):
        # Gracefully restart ONLY the FastAPI daemon (running Xvfb/Openbox/noVNC mini-GUIs stay alive!)
        if sys_name == "windows" and shutil.which("wsl"):
            subprocess.run(
                [
                    "wsl",
                    "-d",
                    WSL_DISTRO,
                    "--",
                    "bash",
                    "-lc",
                    "pkill -f 'agent_gui_terminal.server|agui-daemon' 2>/dev/null || true",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.5)
            _ensure_daemon()
            daemon_restarted = _daemon_healthy()
        elif sys_name == "linux":
            subprocess.run(
                ["bash", "-lc", "pkill -f 'agent_gui_terminal.server|agui-daemon' 2>/dev/null || true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.5)
            _ensure_daemon()
            daemon_restarted = _daemon_healthy()

    result = {
        "ok": True,
        "repo_dir": str(repo),
        "branch": branch,
        "old_commit": old_commit,
        "new_commit": new_commit,
        "updated": updated,
        "commits": commits,
        "reinstalled": reinstalled,
        "wsl_reinstalled": wsl_reinstalled,
        "skills_synced": len(skills_synced),
        "daemon_restarted": daemon_restarted,
    }
    if json_out:
        _print_json(result)
        return

    if updated:
        console.print(f"[green]Updated[/green] agent-gui-terminal: [dim]{old_commit}[/dim] -> [bold]{new_commit}[/bold] ({len(commits)} new commit{'s' if len(commits) != 1 else ''})")
        for c in commits[:10]:
            console.print(f"  [dim]•[/dim] {c}")
    else:
        console.print(f"[green]Already up to date[/green] at [bold]{new_commit}[/bold] ({repo})")
    console.print(
        f"[dim]skills_synced={len(skills_synced)}  daemon_restarted={daemon_restarted}[/dim]"
    )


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
    """Check daemon health, host RAM/CPU headroom, and trycua driver availability."""
    data = _api("GET", "/api/health")
    if json_out:
        _print_json(data)
        return
    res = data.get("resources") or {}
    ram_str = ""
    if res.get("mem_total_mb"):
        ram_str = (
            f"  ram={res['mem_available_mb']}/{res['mem_total_mb']}MiB free "
            f"(profile={res.get('profile')}, pressure={res.get('pressure')}, load={res.get('load_1m')})"
        )
    console.print(
        f"[green]ok[/green]  v{data['version']}  "
        f"guis={data['sessions_total']} (active={data['sessions_active']})  "
        f"cua-driver={'ready' if data['cua_driver_installed'] else 'fallback'}{ram_str}"
    )


@app.command("stats")
def cmd_stats(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show host RAM, swap, CPU load, per-GUI RSS usage, and safe concurrency advice."""
    data = _api("GET", "/api/resources")
    if json_out:
        _print_json(data)
        return
    r = data.get("resources") or {}
    pressure = r.get("pressure", "ok")
    p_color = {"ok": "green", "elevated": "yellow", "critical": "red"}.get(pressure, "dim")
    console.print(
        f"[bold]Host Resources[/bold]  profile=[cyan]{r.get('profile')}[/cyan]  "
        f"pressure=[{p_color}]{pressure}[/{p_color}]"
    )
    console.print(
        f"  RAM: {r.get('mem_used_mb', 0)}/{r.get('mem_total_mb', 0)} MiB used "
        f"({r.get('mem_available_mb', 0)} MiB free, {r.get('mem_used_pct', 0)}%)  "
        f"Swap: {r.get('swap_used_mb', 0)}/{r.get('swap_total_mb', 0)} MiB"
    )
    console.print(
        f"  CPU: {r.get('cpu_count', 1)} vCPU  load={r.get('load_1m', 0)} / {r.get('load_5m', 0)} / {r.get('load_15m', 0)}  "
        f"recommended_browser={r.get('recommended_browser')}  max_guis={r.get('recommended_max_guis')}"
    )
    per_rss = r.get("per_session_rss_mb") or {}
    if per_rss:
        rss_parts = ", ".join(f"{k}={v}MiB" for k, v in per_rss.items())
        console.print(f"  GUIs RSS: {rss_parts}")
    if r.get("advice"):
        console.print(f"  [dim]{r['advice']}[/dim]")


@app.command("ls")
def cmd_ls(
    active: bool = typer.Option(False, "--active", "--busy", help="Only show GUIs actively leased/used by agents or needing human."),
    needs_human: bool = typer.Option(False, "--needs-human", help="Only show GUIs waiting on human action."),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON for agents."),
) -> None:
    """List mini-GUIs, active agent leases, displays, RAM usage, CDP URLs, and live noVNC links."""
    data = _api("GET", "/api/guis", params={"active_only": active, "needs_human": needs_human})
    guis = data.get("guis", [])
    res = data.get("resources") or {}
    if json_out:
        _print_json(data)
        return

    if not guis:
        console.print("[dim]No matching mini-GUIs running. Spawn one with: agui spawn --agent <id>[/dim]")
        if res.get("mem_total_mb"):
            console.print(
                f"[dim]Host: {res['mem_available_mb']}/{res['mem_total_mb']} MiB free · "
                f"profile={res.get('profile')} · recommended_browser={res.get('recommended_browser')}[/dim]"
            )
        return

    table = Table(show_header=True, header_style="dim", box=None, pad_edge=False)
    table.add_column("NAME", style="bold")
    table.add_column("DISP")
    table.add_column("STATUS")
    table.add_column("AGENT")
    table.add_column("RAM", style="dim")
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
        rss = f"{g['rss_mb']:.0f}M" if g.get("rss_mb") is not None else "-"
        table.add_row(
            g["name"],
            g["display"],
            st,
            owner,
            rss,
            str(detail)[:32],
            f":{g['cdp_port']}",
            f"http://127.0.0.1:{g['novnc_port']}",
        )
    console.print(table)
    if res.get("mem_total_mb"):
        console.print(
            f"[dim]Host: {res['mem_available_mb']}/{res['mem_total_mb']} MiB free · "
            f"swap {res.get('swap_used_mb', 0)} MiB · load {res.get('load_1m', 0)} · "
            f"pressure={res.get('pressure')}[/dim]"
        )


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


@app.command("devices")
def cmd_devices(
    session: Optional[str] = typer.Option(None, "--session", "-s", help="Optional macOS session name to include Xcode iOS Simulators."),
    create_lightweight_android: bool = typer.Option(
        False,
        "--create-lightweight-android",
        help="Download lightweight Android x86_64 image and create buabot_lite_android AVD (1536 MiB RAM, 720x1280).",
    ),
    boot_android: Optional[str] = typer.Option(None, "--boot-android", help="Boot an Android AVD by name (minimal-RAM lightweight flags)."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Scan Android emulators/USB phones, USB iPhones, and iOS Simulators (or create/boot a lightweight Android emulator)."""
    if create_lightweight_android:
        data = _api("POST", "/api/devices/android/create-lightweight", json_body={}, timeout=600.0)
        if json_out:
            _print_json(data)
            return
        console.print(f"[green]created[/green] lightweight Android AVD [bold]{data['avd_name']}[/bold] ({data['resolution']}, {data['ram_mb']} MiB RAM)")
        return

    if boot_android:
        data = _api("POST", "/api/devices/android/boot", json_body={"avd_name": boot_android, "lightweight": True})
        if json_out:
            _print_json(data)
            return
        console.print(f"[green]booting[/green] Android AVD [bold]{boot_android}[/bold] (pid={data.get('pid')})")
        return

    data = _api("GET", "/api/devices", params={"session": session} if session else None)
    if json_out:
        _print_json(data)
        return
    devices = data.get("devices", [])
    if not devices:
        console.print("[dim]No Android/iOS devices detected. Run `agui devices --create-lightweight-android` or plug in a USB device.[/dim]")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("ID")
    table.add_column("PLATFORM")
    table.add_column("NAME")
    table.add_column("STATE")
    table.add_column("HARNESS", style="dim")
    for d in devices:
        st = f"[green]{d.get('state')}[/green]" if d.get("online") else f"[dim]{d.get('state')}[/dim]"
        table.add_row(str(d.get("id")), str(d.get("platform")), str(d.get("name")), st, str(d.get("harness") or "-"))
    console.print(table)


@app.command("device-state")
def cmd_device_state(
    serial: str = typer.Argument(..., help="Android serial (e.g. emulator-5554)."),
    query: Optional[str] = typer.Option(None, "--query", "-q"),
    limit: int = typer.Option(50, "--limit"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Inspect grounded Android accessibility controls ([a1], [a2], ...)."""
    data = _api("GET", f"/api/devices/android/{serial}/state", params={"query": query, "limit": limit})
    if json_out:
        _print_json(data)
    else:
        typer.echo(data.get("summary") or "")


@app.command("device-tap")
def cmd_device_tap(
    serial: str = typer.Argument(..., help="Android serial (e.g. emulator-5554)."),
    ref: Optional[str] = typer.Option(None, "--ref", help="Accessibility ref from device-state (e.g. a3)."),
    x: Optional[int] = typer.Option(None, "--x"),
    y: Optional[int] = typer.Option(None, "--y"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Tap a grounded Android ref or (x, y) coordinate."""
    data = _api("POST", f"/api/devices/android/{serial}/tap", json_body={"ref": ref, "x": x, "y": y})
    if json_out:
        _print_json(data)
    else:
        console.print(f"tapped {serial} -> {ref or f'({x},{y})'}")


@app.command("device-type")
def cmd_device_type(
    serial: str = typer.Argument(..., help="Android serial (e.g. emulator-5554)."),
    text: str = typer.Argument(...),
    enter: bool = typer.Option(False, "--enter"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Type text into the focused Android input field."""
    data = _api("POST", f"/api/devices/android/{serial}/type", json_body={"text": text, "enter": enter})
    if json_out:
        _print_json(data)
    else:
        console.print(f"typed {len(text)} chars into {serial}")


@app.command("device-key")
def cmd_device_key(
    serial: str = typer.Argument(..., help="Android serial (e.g. emulator-5554)."),
    key: str = typer.Argument(..., help="Key name: home, back, enter, recents, delete, etc."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Press a hardware/navigation key on Android."""
    data = _api("POST", f"/api/devices/android/{serial}/key", json_body={"key": key})
    if json_out:
        _print_json(data)
    else:
        console.print(f"pressed {data.get('key', key)} on {serial}")


@app.command("platforms")
def cmd_platforms(json_out: bool = typer.Option(False, "--json")) -> None:
    """List available OS desktop backends (Linux, macOS via WSM, Native macOS, Windows + WacOS)."""
    data = _api("GET", "/api/platforms")
    if json_out:
        _print_json(data)
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("OS ID")
    table.add_column("LABEL")
    table.add_column("STATUS")
    table.add_column("CAPABILITIES", style="dim")
    for p in data.get("platforms", []):
        st = (
            "[green]ready[/green]"
            if p.get("running")
            else ("[yellow]installed (stopped)[/yellow]" if p.get("installed") else "[dim]not installed[/dim]")
        )
        table.add_row(p["id"], p["label"], st, ", ".join(p.get("capabilities", [])))
    console.print(table)


@app.command("simulators")
def cmd_simulators(
    name: str = typer.Argument(..., help="macOS session name."),
    boot: Optional[str] = typer.Option(None, "--boot", help="Boot a simulator by UDID or device name (e.g. 'iPhone 16 Pro')."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List or boot Xcode iOS Simulators inside a macOS (WSM or native) session."""
    if boot:
        data = _api("POST", f"/api/guis/{name}/simulators/boot", json_body={"device": boot, "open_app": True})
        if json_out:
            _print_json(data)
            return
        console.print(f"booted simulator {data.get('udid') or boot} in {name}")
        return
    data = _api("GET", f"/api/guis/{name}/simulators")
    if json_out:
        _print_json(data)
        return
    if not data.get("ok"):
        console.print(f"[red]{data.get('error') or 'Unable to list simulators'}[/red]")
        raise typer.Exit(code=1)
    for d in data.get("devices", []):
        console.print(f"{d.get('state'):<10}  {d.get('name'):<28}  {d.get('runtime'):<16}  {d.get('udid')}")


@app.command("spawn")
def cmd_spawn(
    name: Optional[str] = typer.Argument(None, help="Optional GUI name (auto-generated if omitted)."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a", help="Exclusive agent ID leasing this GUI."),
    os_platform: str = typer.Option(
        "linux",
        "--os",
        help="Desktop OS backend: linux | macos-wsm | macos-native | windows-wacos.",
    ),
    ssh_host: Optional[str] = typer.Option(None, "--ssh-host", help="Optional SSH host for macos-native / macos-wsm."),
    ssh_port: Optional[int] = typer.Option(None, "--ssh-port", help="Optional SSH port (default 2222 for WSM, 22 for macos-native)."),
    ssh_user: Optional[str] = typer.Option(None, "--ssh-user", help="Optional SSH username (default 'wsm' for WSM)."),
    ssh_key: Optional[str] = typer.Option(None, "--ssh-key", help="Optional SSH private key path."),
    width: int = typer.Option(1280, "--width"),
    height: int = typer.Option(800, "--height"),
    from_master: bool = typer.Option(True, "--from-master/--fresh", help="Clone logged-in Chrome sessions from master."),
    browser: bool = typer.Option(True, "--browser/--no-browser", help="Launch browser automatically."),
    browser_engine: str = typer.Option(
        "auto",
        "--engine",
        "--browser-engine",
        help="Browser engine: auto | chrome | chrome-lite | webkit (badwolf/surf/epiphany) | netsurf | none.",
    ),
    lite: Optional[bool] = typer.Option(
        None,
        "--lite/--full",
        help="Low-RAM desktop mode (1024x640x16, no GLX/AT-SPI/dock, nice/ionice). Auto-enabled on <=2.2 GB hosts.",
    ),
    force_low_ram: bool = typer.Option(
        False,
        "--force-low-ram",
        help="Override the low-RAM OOM guardrail (use with caution on 1 GB VMs).",
    ),
    url: Optional[str] = typer.Option(None, "--url", help="Initial URL to open."),
    app_name: Optional[str] = typer.Option(None, "--app", help="Launch a desktop app instead (galculator, mousepad, xterm, xcalc, Xcode, Simulator)."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Spawn a new isolated mini-GUI (Linux X11, macOS via WSM, Native macOS, or Windows + WacOS)."""
    agent_id = _default_agent(agent)
    data = _api(
        "POST",
        "/api/guis",
        json_body={
            "name": name,
            "agent_id": agent_id,
            "os_platform": os_platform,
            "ssh_host": ssh_host,
            "ssh_port": ssh_port,
            "ssh_user": ssh_user,
            "ssh_key": ssh_key,
            "width": width,
            "height": height,
            "from_master": from_master,
            "launch_browser": browser and not bool(app_name) and browser_engine != "none",
            "browser": browser_engine,
            "lite": lite,
            "force_low_ram": force_low_ram,
            "url": url,
            "app": app_name,
        },
    )
    gui = data["gui"]
    if json_out:
        _print_json(data)
        return
    mode_tag = f"lite/{gui.get('browser_engine')}" if gui.get("lite") else str(gui.get("browser_engine") or "desktop")
    console.print(
        f"[bold]{gui['name']}[/bold] spawned  display={gui['display']} ({gui['width']}x{gui['height']} {mode_tag})  "
        f"owner={agent_id or 'free'}  cdp={gui['cdp_url']}  view={gui['novnc_url']}"
    )
    if data.get("resource_warning"):
        console.print(f"[yellow]note:[/yellow] {data['resource_warning']}")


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


def _print_visual_feedback(data: dict[str, Any]) -> None:
    """Print concise post-action active window plus browser semantic_v2 or AT-SPI UI readout."""
    win = data.get("active_window")
    if isinstance(win, dict) and win.get("title"):
        console.print(
            f"[dim]window:[/dim] {win['title']} "
            f"[dim]({win.get('width', 0)}x{win.get('height', 0)} at {win.get('x', 0)},{win.get('y', 0)})[/dim]"
        )
    browser_summary = data.get("browser_summary")
    if isinstance(browser_summary, str) and browser_summary.strip():
        typer.echo("--- browser ui ---")
        typer.echo(browser_summary.strip())
        typer.echo("--- end browser ---")
        return
    ui_tree = data.get("ui_tree")
    if isinstance(ui_tree, str) and ui_tree.strip():
        typer.echo("--- screen ui ---")
        typer.echo(ui_tree.strip())
        typer.echo("--- end ui ---")


@app.command("click")
def cmd_click(
    name: str = typer.Argument(...),
    x: Optional[int] = typer.Argument(None, help="X pixel coordinate (omit when using --el)."),
    y: Optional[int] = typer.Argument(None, help="Y pixel coordinate (omit when using --el)."),
    element_token: Optional[str] = typer.Option(
        None,
        "--el",
        "--element",
        help="AT-SPI element token from --- screen ui --- (e.g. s00000001:14).",
    ),
    pid: Optional[int] = typer.Option(None, "--pid", help="Optional target window PID for --el."),
    button: str = typer.Option("left", "--button", "-b"),
    clicks: int = typer.Option(1, "--clicks", "-c"),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    instant: bool = typer.Option(False, "--instant"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Click an AT-SPI element by --el token or at (x, y) coordinates inside a mini-GUI."""
    if not element_token and (x is None or y is None):
        console.print("[red]Provide either (x y) coordinates or --el <snapshot_id>:<row>.[/red]")
        raise typer.Exit(code=2)
    data = _api(
        "POST",
        f"/api/guis/{name}/click",
        json_body={
            "x": x,
            "y": y,
            "element_token": element_token,
            "pid": pid,
            "button": button,
            "clicks": clicks,
            "agent_id": _default_agent(agent),
            "smooth": not instant,
        },
    )
    if json_out:
        _print_json(data)
    else:
        target = element_token if element_token else f"({x}, {y})"
        console.print(f"clicked {name} ({button} x{clicks}) -> {target}")
        if data.get("detail"):
            console.print(f"[dim]{data['detail']}[/dim]")
        _print_visual_feedback(data)


@app.command("set-value")
def cmd_set_value(
    name: str = typer.Argument(...),
    element_token: str = typer.Argument(..., help="AT-SPI element token (e.g. s00000001:11)."),
    value: str = typer.Argument(..., help="Exact text value to set."),
    pid: Optional[int] = typer.Option(None, "--pid"),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Atomically set an AT-SPI text/input element value via trycua cua-driver."""
    data = _api(
        "POST",
        f"/api/guis/{name}/set-value",
        json_body={
            "element_token": element_token,
            "value": value,
            "pid": pid,
            "agent_id": _default_agent(agent),
        },
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"set-value {element_token} in {name}")
        _print_visual_feedback(data)


@app.command("steps")
def cmd_steps(
    name: str = typer.Argument(...),
    steps_json: str = typer.Argument(..., help="JSON array of trycua run_steps actions."),
    observe_json: Optional[str] = typer.Option(None, "--observe", help="Optional JSON observe spec."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Execute a multi-step atomic trycua run_steps sequence in one call."""
    steps = json.loads(steps_json)
    observe = json.loads(observe_json) if observe_json else None
    data = _api(
        "POST",
        f"/api/guis/{name}/steps",
        json_body={"steps": steps, "observe": observe, "agent_id": _default_agent(agent)},
        timeout=45.0,
    )
    if json_out:
        _print_json(data)
    else:
        if data.get("detail"):
            typer.echo(data["detail"])
        _print_visual_feedback(data)


@app.command("verify")
def cmd_verify(
    name: str = typer.Argument(...),
    expect_json: str = typer.Argument(..., help="JSON array of trycua verify_state predicates."),
    pid: Optional[int] = typer.Option(None, "--pid"),
    window_id: Optional[int] = typer.Option(None, "--window-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Deterministically verify UI predicates against the focused window via trycua."""
    expect = json.loads(expect_json)
    data = _api(
        "POST",
        f"/api/guis/{name}/verify",
        json_body={"expect": expect, "pid": pid, "window_id": window_id},
    )
    if json_out:
        _print_json(data)
    else:
        status = "[green]PASSED[/green]" if data.get("passed") else "[red]FAILED[/red]"
        console.print(f"verify {name}: {status}")
        if data.get("detail"):
            typer.echo(data["detail"])


@app.command("zoom")
def cmd_zoom(
    name: str = typer.Argument(...),
    x1: float = typer.Argument(...),
    y1: float = typer.Argument(...),
    x2: float = typer.Argument(...),
    y2: float = typer.Argument(...),
    output: Path = typer.Option(Path("zoom.jpg"), "--out", "-o"),
    pid: Optional[int] = typer.Option(None, "--pid"),
    window_id: Optional[int] = typer.Option(None, "--window-id"),
) -> None:
    """Capture a padded high-clarity crop of a region for visual inspection."""
    _ensure_daemon()
    resp = httpx.post(
        f"{DAEMON_URL}/api/guis/{name}/zoom",
        json={"x1": x1, "y1": y1, "x2": x2, "y2": y2, "pid": pid, "window_id": window_id},
        timeout=20.0,
    )
    if resp.status_code != 200:
        console.print(f"[red]Zoom failed ({resp.status_code}):[/red] {resp.text}")
        raise typer.Exit(code=1)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(resp.content)
    console.print(f"saved {output.resolve()} ({len(resp.content)} bytes)")


@app.command("parse")
def cmd_parse(
    name: str = typer.Argument(...),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Parse desktop screenshot into text and icon visual regions via trycua."""
    data = _api("GET", f"/api/guis/{name}/parse", timeout=30.0)
    if json_out:
        _print_json(data)
    else:
        if data.get("detail"):
            typer.echo(data["detail"])
        else:
            _print_json(data)


def _browser_snapshot(name: str, query: str | None, limit: int) -> dict[str, Any]:
    from .cua_bridge import summarize_browser_rows

    # A running older daemon may cut off portals before ordering the refs.
    data = _api("GET", f"/api/guis/{name}/browser/state",
                params={"query": query, "max_refs": max(limit, 512)}, timeout=25.0)
    summary = data.get("summary") or ""
    lines = summary.splitlines()
    for start, line in enumerate(lines):
        match = re.fullmatch(r"interactive refs \((\d+)/(\d+)\):", line)
        if not match:
            continue
        stop = start + 1 + int(match[1])
        rows = lines[start + 1:stop]
        if stop < len(lines) and lines[stop].startswith("Partial view."):
            stop += 1
        data["summary"] = "\n".join([
            *lines[:start], *summarize_browser_rows(rows, int(match[2]), limit), *lines[stop:],
        ])
        break
    return data


@app.command("browser-state")
def cmd_browser_state(
    name: str = typer.Argument(...),
    query: Optional[str] = typer.Option(None, "--query", "-q", help="Optional semantic filter query."),
    max_refs: int = typer.Option(60, "--max-refs", help="Max interactive refs to print."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Inspect Chrome tab via trycua semantic_v2 and print typed interactive refs (p1:0, p1:14, ...)."""
    data = _browser_snapshot(name, query, max_refs)
    if json_out:
        _print_json(data)
    else:
        if data.get("summary"):
            typer.echo(data["summary"])
        else:
            typer.echo(data.get("detail") or "")


class ClickRoute(str, Enum):
    trusted = "trusted"
    dom_event = "dom_event"


@app.command("browser-click")
def cmd_browser_click(
    name: str = typer.Argument(...),
    ref: str = typer.Argument(..., help="Semantic browser ref from browser-state (e.g. p1:14)."),
    input_route: ClickRoute = typer.Option(ClickRoute.trusted, "--input-route", help="Use dom_event for a verified element. Check the result after dispatch."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Click a semantic_v2 browser ref inside the mini-GUI's Chrome tab."""
    data = _api(
        "POST",
        f"/api/guis/{name}/browser/click",
        json_body={"ref": ref, "input_route": input_route.value, "agent_id": _default_agent(agent)},
        timeout=25.0,
    )
    summary = data.get("summary") or ""
    clipped = re.search(r"interactive refs \((\d+)/(\d+)\)", summary)
    if not summary or (clipped and int(clipped[1]) < int(clipped[2]) and "Partial view." not in summary):
        try:
            snapshot = _browser_snapshot(name, None, 45)
            data["summary"] = snapshot.get("summary")
            data["page"] = snapshot.get("page")
        except typer.Exit:
            data["summary"] = "Page check failed. Inspect browser-state or take a screenshot before repeating any action."
    if json_out:
        _print_json(data)
    else:
        console.print(f"browser-click {ref} in {name}")
        if data.get("detail"):
            typer.echo(data["detail"])
        if data.get("summary"):
            typer.echo("--- browser ui ---")
            typer.echo(data["summary"])
            typer.echo("--- end browser ---")
    if data.get("ok") is False or str(data.get("detail", "")).lower().startswith("refused"):
        raise typer.Exit(code=1)


@app.command("browser-type")
def cmd_browser_type(
    name: str = typer.Argument(...),
    ref: str = typer.Argument(..., help="Semantic browser input ref (e.g. p1:14)."),
    text: str = typer.Argument(..., help="Text to type into the ref."),
    replace: bool = typer.Option(False, "--replace", help="Select and replace existing field text."),
    enter: bool = typer.Option(False, "--enter", help="Press Return after typing."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Type into a semantic_v2 browser input ref inside the mini-GUI's Chrome tab."""
    data = _api(
        "POST",
        f"/api/guis/{name}/browser/type",
        json_body={
            "ref": ref,
            "text": text,
            "replace": replace,
            "enter": enter,
            "agent_id": _default_agent(agent),
        },
        timeout=25.0,
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"browser-type {len(text)} chars -> {ref} in {name}")
        if data.get("summary"):
            typer.echo("--- browser ui ---")
            typer.echo(data["summary"])
            typer.echo("--- end browser ---")


@app.command("browser-nav")
def cmd_browser_nav(
    name: str = typer.Argument(...),
    url: str = typer.Argument(..., help="Destination http(s) URL."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Navigate the mini-GUI's bound Chrome tab to a new URL and return updated semantic_v2 refs."""
    data = _api(
        "POST",
        f"/api/guis/{name}/browser/navigate",
        json_body={"url": url, "agent_id": _default_agent(agent)},
        timeout=25.0,
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"browser-nav {url} in {name}")
        if data.get("summary"):
            typer.echo("--- browser ui ---")
            typer.echo(data["summary"])
            typer.echo("--- end browser ---")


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


@app.command("scroll", context_settings={"ignore_unknown_options": True})
def cmd_scroll(
    name: str = typer.Argument(...),
    delta_y: Optional[int] = typer.Argument(None, help="Negative scrolls down, positive scrolls up (e.g. -5 or 5)."),
    down: Optional[int] = typer.Option(None, "--down", help="Scroll down by N wheel steps."),
    up: Optional[int] = typer.Option(None, "--up", help="Scroll up by N wheel steps."),
    x: Optional[int] = typer.Option(None, "--x"),
    y: Optional[int] = typer.Option(None, "--y"),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Scroll inside a mini-GUI and return updated visual feedback."""
    if down is not None:
        resolved_delta = -abs(down)
    elif up is not None:
        resolved_delta = abs(up)
    elif delta_y is not None:
        resolved_delta = delta_y
    else:
        resolved_delta = -3
    data = _api(
        "POST",
        f"/api/guis/{name}/scroll",
        json_body={"x": x, "y": y, "delta_y": resolved_delta, "agent_id": _default_agent(agent)},
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"scrolled {name} delta={resolved_delta}")
        _print_visual_feedback(data)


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
        _print_visual_feedback(data)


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
        _print_visual_feedback(data)


@app.command("open")
def cmd_open(
    name: str = typer.Argument(...),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Open a URL in the GUI's browser."),
    browser_engine: Optional[str] = typer.Option(None, "--engine", "--browser-engine", help="Override browser engine: chrome | chrome-lite | webkit | netsurf."),
    app_name: Optional[str] = typer.Option(None, "--app", help="Open a desktop app (files, terminal, mousepad, galculator, xterm, xcalc)."),
    command: Optional[str] = typer.Option(None, "--cmd", help="Run an arbitrary GUI command."),
    cwd: Optional[str] = typer.Option(None, "--cwd", help="Optional working directory inside the VM (Windows paths auto-translate on WSL2)."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Open a URL or desktop application inside a mini-GUI."""
    data = _api(
        "POST",
        f"/api/guis/{name}/open",
        json_body={
            "url": url,
            "browser": browser_engine,
            "app": app_name,
            "command": command,
            "cwd": cwd,
            "agent_id": _default_agent(agent),
        },
    )
    if json_out:
        _print_json(data)
    else:
        console.print(f"opened {data.get('opened')} in {name}")
        _print_visual_feedback(data)


@app.command("exec")
def cmd_exec(
    name: str = typer.Argument(..., help="Mini-GUI name."),
    command: str = typer.Argument(..., help="Shell command or app to run inside the mini-GUI's X11 display."),
    cwd: Optional[str] = typer.Option(None, "--cwd", help=r"Working directory (Windows paths like C:\proj auto-translate on WSL2)."),
    background: bool = typer.Option(False, "--bg", "--background", help="Run detached in the background (ideal for GUI apps & dev servers)."),
    timeout: float = typer.Option(60.0, "--timeout", "-t", help="Timeout in seconds for synchronous commands (1-600)."),
    agent: Optional[str] = typer.Option(None, "--agent", "-a"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Run commands, launch apps, or execute tests inside a mini-GUI's X11 + D-Bus environment."""
    data = _api(
        "POST",
        f"/api/guis/{name}/exec",
        json_body={
            "command": command,
            "cwd": cwd,
            "background": background,
            "timeout": timeout,
            "agent_id": _default_agent(agent),
        },
        timeout=max(30.0, timeout + 15.0) if not background else 30.0,
    )
    if json_out:
        _print_json(data)
        return
    if background:
        state = "[green]running[/green]" if data.get("alive") else "[yellow]exited[/yellow]"
        console.print(f"exec[bg] {name} pid={data.get('pid')} {state}  log={data.get('log_name')}")
        if data.get("initial_output"):
            typer.echo(data["initial_output"].rstrip())
        return
    if data.get("stdout"):
        typer.echo(data["stdout"], nl=False)
    if data.get("stderr"):
        typer.echo(data["stderr"], err=True, nl=False)
    if data.get("timed_out"):
        console.print(f"\n[yellow]Timed out after {timeout}s[/yellow]")
        raise typer.Exit(code=124)
    rc = int(data.get("exit_code", 0))
    if rc != 0:
        raise typer.Exit(code=rc)


@app.command("logs")
def cmd_logs(
    name: str = typer.Argument(..., help="Mini-GUI name."),
    proc: Optional[str] = typer.Option(None, "--proc", "-p", help="Optional process/log filter (e.g. exec_npm, app_python, browser)."),
    lines: int = typer.Option(80, "--lines", "-n", help="Number of tail lines to show."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Read stdout/stderr logs of apps and background processes running inside a mini-GUI."""
    data = _api("GET", f"/api/guis/{name}/logs", params={"proc": proc, "lines": lines})
    if json_out:
        _print_json(data)
        return
    if not data.get("proc"):
        console.print(f"[dim]No logs found for '{name}'.[/dim]")
        return
    console.print(f"[bold]{name}[/bold]  log=[cyan]{data['proc']}[/cyan]  [dim](available: {', '.join(data.get('available', [])[:8])})[/dim]")
    if data.get("content"):
        typer.echo(data["content"])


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
    if is_windows():
        # Windows pipes inherit the legacy code page, even for Unicode page text.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
    app()


if __name__ == "__main__":
    main()
