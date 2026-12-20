"""Native macOS, WSM (Windows Subsystem for macOS), and WacOS host discovery and fast CUA bridge."""

from __future__ import annotations

import base64
import json
import os
import platform
import shlex
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import get_data_dir
from .models import GuiSession

WSM_DEFAULT_SSH_PORT = 2222
WSM_DEFAULT_SSH_USER = "wsm"
WSM_RELEASES_URL = "https://github.com/mxhm11cr/WSM/releases"
WACOS_RELEASES_URL = "https://github.com/renzyxreal/WacOS/releases"

MACOS_APP_ALIASES: dict[str, str] = {
    "xcode": "Xcode",
    "simulator": "Simulator",
    "ios-simulator": "Simulator",
    "safari": "Safari",
    "chrome": "Google Chrome",
    "browser": "Google Chrome",
    "finder": "Finder",
    "files": "Finder",
    "terminal": "Terminal",
    "notes": "Notes",
    "notepad": "TextEdit",
    "editor": "TextEdit",
    "calculator": "Calculator",
    "settings": "System Settings",
}


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_wsl() -> bool:
    if platform.system() != "Linux":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


_WSL_WIN_PORT_CACHE: dict[int, tuple[float, bool]] = {}


def _wsl_windows_ssh_exe() -> str | None:
    if not _is_wsl():
        return None
    for candidate in (
        "/mnt/c/Windows/System32/OpenSSH/ssh.exe",
        shutil.which("ssh.exe"),
    ):
        if candidate and _safe_exists(Path(candidate)):
            return str(candidate)
    return None


def _wsl_to_windows_path(path_str: str) -> str:
    if len(path_str) >= 7 and path_str.startswith("/mnt/") and path_str[6] == "/":
        drive = path_str[5].upper()
        rest = path_str[7:].replace("/", "\\")
        return f"{drive}:\\{rest}"
    return path_str


def _wsl_windows_port_open(port: int) -> bool:
    """Check if Windows loopback (127.0.0.1:<port>) is LISTENING from inside WSL2 NAT mode."""
    if not _is_wsl():
        return False
    now = time.monotonic()
    cached = _WSL_WIN_PORT_CACHE.get(port)
    if cached is not None and (now - cached[0]) < 2.0:
        return cached[1]
    netstat = "/mnt/c/Windows/System32/NETSTAT.EXE"
    if not _safe_exists(Path(netstat)):
        netstat = shutil.which("netstat.exe") or ""
    if not netstat:
        _WSL_WIN_PORT_CACHE[port] = (now, False)
        return False
    try:
        proc = subprocess.run(
            [netstat, "-ano", "-p", "TCP"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2.0,
            check=False,
        )
        needle = f":{port} "
        found = any(
            needle in line and "LISTENING" in line and ("127.0.0.1" in line or "0.0.0.0" in line)
            for line in proc.stdout.splitlines()
        )
    except Exception:
        found = False
    _WSL_WIN_PORT_CACHE[port] = (now, found)
    return found


def _wsl_windows_host_ip() -> str:
    """Resolve the Windows host loopback/gateway IP from inside WSL2."""
    if _port_open("127.0.0.1", WSM_DEFAULT_SSH_PORT, timeout=0.15):
        return "127.0.0.1"
    if _wsl_windows_port_open(WSM_DEFAULT_SSH_PORT):
        return "127.0.0.1"
    try:
        for line in Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("nameserver "):
                ip = line.split()[1].strip()
                if ip:
                    return ip
    except OSError:
        pass
    return "127.0.0.1"


_APPDATA_CACHE: tuple[float, list[Path]] | None = None


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _windows_local_appdata_dirs() -> list[Path]:
    """Return candidate Windows %LOCALAPPDATA% directories (cached 30s to avoid WSL 9P stat stalls)."""
    global _APPDATA_CACHE
    now = time.monotonic()
    if _APPDATA_CACHE is not None and (now - _APPDATA_CACHE[0]) < 30.0:
        return list(_APPDATA_CACHE[1])
    dirs: list[Path] = []
    if platform.system() == "Windows":
        raw = os.environ.get("LOCALAPPDATA")
        if raw and _safe_exists(Path(raw)):
            dirs.append(Path(raw))
        fallback = Path.home() / "AppData" / "Local"
        if _safe_exists(fallback) and fallback not in dirs:
            dirs.append(fallback)
        _APPDATA_CACHE = (now, dirs)
        return list(dirs)
    if _is_wsl():
        users_root = Path("/mnt/c/Users")
        if _safe_exists(users_root):
            try:
                children = list(users_root.iterdir())
            except OSError:
                children = []
            for child in children:
                if child.name.lower() in ("public", "default", "default user", "all users"):
                    continue
                local = child / "AppData" / "Local"
                if _safe_exists(local):
                    dirs.append(local)
    _APPDATA_CACHE = (now, dirs)
    return list(dirs)


def detect_wsm() -> dict[str, Any]:
    """Detect mxhm11cr/WSM (Windows Subsystem for macOS) install, runtime, and SSH bridge."""
    wsm_root: Path | None = None
    wsm_exe: Path | None = None
    wsm_manager: Path | None = None
    ssh_key: Path | None = None
    vm_provisioned = False

    for local_app in _windows_local_appdata_dirs():
        cfg_dir = local_app / "WSM"
        root_txt = cfg_dir / "root.txt"
        candidates: list[Path] = []
        if _safe_exists(root_txt):
            try:
                raw_root = root_txt.read_text(encoding="utf-8", errors="ignore").strip()
                if raw_root:
                    if platform.system() != "Windows" and len(raw_root) >= 3 and raw_root[1] == ":":
                        drive = raw_root[0].lower()
                        rest = raw_root[2:].replace("\\", "/").lstrip("/")
                        candidates.append(Path(f"/mnt/{drive}/{rest}"))
                    else:
                        candidates.append(Path(raw_root))
            except OSError:
                pass
        candidates.extend([local_app / "Programs" / "WSM", cfg_dir])
        for cand in candidates:
            if _safe_exists(cand):
                wsm_root = cand
                for exe_rel in ("wsm.exe", "bin/wsm.exe", "wsmd.exe", "bin/wsmd.exe"):
                    exe_path = cand / exe_rel
                    if _safe_exists(exe_path):
                        wsm_exe = exe_path
                        break
                for mgr_rel in ("bin/WsmManager.exe", "WsmManager.exe"):
                    mgr_path = cand / mgr_rel
                    if _safe_exists(mgr_path):
                        wsm_manager = mgr_path
                        break
                vms_dir = cand / "runtime" / "reims-ctl" / "vms"
                if _safe_exists(vms_dir):
                    try:
                        vm_provisioned = any(
                            p.suffix.lower() in (".qcow2", ".img", ".vhdx", ".raw")
                            for p in vms_dir.rglob("*")
                            if p.is_file()
                        )
                    except OSError:
                        pass
                if wsm_exe or wsm_manager:
                    break
        for key_name in ("wsm_ed25519", "id_ed25519", "wsm_rsa", "id_rsa"):
            kp = cfg_dir / key_name
            if _safe_exists(kp):
                ssh_key = kp
                break
            if wsm_root:
                kp2 = wsm_root / "runtime" / "ssh" / key_name
                if _safe_exists(kp2):
                    ssh_key = kp2
                    break

    if not wsm_exe:
        found = shutil.which("wsm") or shutil.which("wsm.exe")
        if found:
            wsm_exe = Path(found)
            wsm_root = wsm_root or wsm_exe.parent

    ssh_host = os.environ.get("AGUI_WSM_SSH_HOST") or (_wsl_windows_host_ip() if _is_wsl() else "127.0.0.1")
    ssh_port = int(os.environ.get("AGUI_WSM_SSH_PORT", str(WSM_DEFAULT_SSH_PORT)))
    ssh_user = os.environ.get("AGUI_WSM_SSH_USER", WSM_DEFAULT_SSH_USER)
    native_reachable = _port_open(ssh_host, ssh_port, timeout=0.2) or (
        ssh_host != "127.0.0.1" and _port_open("127.0.0.1", ssh_port, timeout=0.2)
    )
    windows_loopback_reachable = (not native_reachable) and _wsl_windows_port_open(ssh_port)
    ssh_reachable = native_reachable or windows_loopback_reachable
    if windows_loopback_reachable or (ssh_host != "127.0.0.1" and _port_open("127.0.0.1", ssh_port, timeout=0.15)):
        ssh_host = "127.0.0.1"

    installed = bool(wsm_root or wsm_exe or wsm_manager or ssh_reachable)
    if ssh_reachable:
        setup_hint = "WSM macOS runtime is running and reachable on SSH."
    elif installed and not vm_provisioned:
        setup_hint = (
            "WSM is installed, but macOS setup is not finished yet. Open WSM Manager "
            "to download and set up macOS Tahoe (~40 GB free space needed during setup, ~20 GB after), "
            "then start WSM before booting a macOS (WSM) bot."
        )
    elif installed:
        setup_hint = (
            "WSM macOS VM is installed but not running. Open WSM Manager (or run 'wsm launch') "
            "so WSM starts macOS on SSH 127.0.0.1:2222."
        )
    else:
        setup_hint = (
            "Install WSM from https://github.com/mxhm11cr/WSM/releases, complete the macOS Tahoe setup wizard, "
            "and start the WSM runtime so SSH on 127.0.0.1:2222 is reachable."
        )

    return {
        "id": "macos-wsm",
        "label": "macOS (WSM)",
        "description": "Real macOS Tahoe/27 VM on Windows via mxhm11cr/WSM with Xcode, iOS Simulator, and OpenBUA.",
        "installed": installed,
        "available": installed,
        "running": ssh_reachable,
        "vm_provisioned": vm_provisioned or ssh_reachable,
        "wsm_root": str(wsm_root) if wsm_root else None,
        "wsm_cli": str(wsm_exe) if wsm_exe else None,
        "wsm_manager": str(wsm_manager) if wsm_manager else None,
        "ssh_host": ssh_host,
        "ssh_port": ssh_port,
        "ssh_user": ssh_user,
        "ssh_key": str(ssh_key) if ssh_key else None,
        "capabilities": ["macos-apps", "xcode", "ios-simulator", "chrome-openbua", "cua-driver"],
        "download_url": WSM_RELEASES_URL,
        "setup_hint": setup_hint,
    }


def launch_wsm_manager() -> dict[str, Any]:
    """Launch WSM Manager GUI on Windows (from native Windows or WSL2 interop)."""
    wsm = detect_wsm()
    manager = wsm.get("wsm_manager")
    if not manager:
        raise RuntimeError(
            "WSM Manager was not found. Download WSM from https://github.com/mxhm11cr/WSM/releases first."
        )
    subprocess.Popen(
        [manager],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"ok": True, "manager": manager}


def detect_wacos() -> dict[str, Any]:
    """Detect renzyxreal/WacOS (native Rust macOS desktop shell for Windows 11)."""
    wacos_root: Path | None = None
    for local_app in _windows_local_appdata_dirs():
        for rel in ("WacOS", "Programs/WacOS"):
            cand = local_app / rel
            if _safe_exists(cand):
                wacos_root = cand
                break
        if wacos_root:
            break
    if not wacos_root:
        found = shutil.which("WacOSShell.exe") or shutil.which("WacOS.exe")
        if found:
            wacos_root = Path(found).parent

    installed = wacos_root is not None
    return {
        "id": "windows-wacos",
        "label": "Windows + WacOS",
        "description": "Native Windows 11 with renzyxreal/WacOS Liquid Glass macOS shell (~1% CPU) + paired Chrome/OpenBUA.",
        "installed": installed,
        "available": platform.system() == "Windows" or _is_wsl(),
        "running": installed,
        "wacos_root": str(wacos_root) if wacos_root else None,
        "capabilities": ["windows-apps", "chrome-openbua", "wacos-shell"],
        "download_url": WACOS_RELEASES_URL,
        "setup_hint": (
            "WacOS is a native Windows 11 macOS shell (not a macOS kernel). Install from "
            "https://github.com/renzyxreal/WacOS/releases; for Xcode & iOS Simulator choose macOS (WSM) or Native macOS."
        ),
    }


def detect_native_macos() -> dict[str, Any]:
    """Detect native local macOS host or configured remote macOS SSH host."""
    is_darwin = platform.system() == "Darwin"
    env_host = os.environ.get("AGUI_MACOS_SSH_HOST", "").strip()
    env_port = int(os.environ.get("AGUI_MACOS_SSH_PORT", "22"))
    env_user = os.environ.get("AGUI_MACOS_SSH_USER", "").strip() or None
    env_key = os.environ.get("AGUI_MACOS_SSH_KEY", "").strip() or None

    remote_reachable = bool(env_host and _port_open(env_host, env_port, timeout=0.25))
    has_xcode = bool(is_darwin and shutil.which("xcrun"))
    has_cua = bool(is_darwin and (shutil.which("cua-driver") or (Path.home() / ".local" / "bin" / "cua-driver").exists()))
    has_openbua = bool(is_darwin and (Path.home() / ".agent-gui-terminal" / "openbua" / "desktop.mjs").exists())

    return {
        "id": "macos-native",
        "label": "Native macOS",
        "description": "Local Mac or remote Mac over SSH with native Xcode, iOS Simulator, cua-driver, and OpenBUA.",
        "installed": is_darwin or bool(env_host),
        "available": is_darwin or remote_reachable,
        "running": is_darwin or remote_reachable,
        "local": is_darwin,
        "ssh_host": None if is_darwin else (env_host or None),
        "ssh_port": None if is_darwin else env_port,
        "ssh_user": None if is_darwin else env_user,
        "ssh_key": None if is_darwin else env_key,
        "has_xcode": has_xcode,
        "has_cua_driver": has_cua,
        "has_openbua": has_openbua,
        "capabilities": ["macos-apps", "xcode", "ios-simulator", "chrome-openbua", "cua-driver"],
        "setup_hint": (
            "On a Mac, run scripts/macos_setup.sh --native. From Windows/Linux, enter your Mac's SSH host "
            "(LAN or Tailscale IP) and username in the bot's desktop settings."
        ),
    }


def detect_available_platforms() -> list[dict[str, Any]]:
    """Return availability and capability matrix for all selectable OS backends."""
    linux_ready = bool(shutil.which("Xvfb") or _is_wsl() or shutil.which("docker"))
    return [
        {
            "id": "linux",
            "label": "Linux Mini-Desktop",
            "description": "Lightweight isolated Xvfb + Openbox + noVNC + OpenBUA Chrome + trycua/cua.",
            "installed": linux_ready,
            "available": linux_ready,
            "running": linux_ready,
            "capabilities": ["linux-apps", "chrome-openbua", "novnc", "cua-driver"],
            "setup_hint": "Ready out of the box via WSL2 / Linux X11.",
        },
        detect_wsm(),
        detect_native_macos(),
        detect_wacos(),
    ]


def _ssh_control_dir() -> Path:
    d = get_data_dir() / "ssh"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_ssh_command(
    *,
    host: str,
    port: int = 22,
    user: str | None = None,
    key_path: str | None = None,
    remote_cmd: str,
) -> list[str]:
    """Build a low-latency SSH command (ControlMaster on Unix; Windows ssh.exe for WSL2 NAT loopback)."""
    target = f"{user}@{host}" if user else host
    # In WSL2 NAT mode, Windows QEMU hostfwd on 127.0.0.1:<port> is reachable via Windows ssh.exe.
    if (
        _is_wsl()
        and host in ("127.0.0.1", "localhost")
        and not _port_open("127.0.0.1", port, timeout=0.15)
        and _wsl_windows_port_open(port)
    ):
        win_ssh = _wsl_windows_ssh_exe()
        if win_ssh:
            cmd = [
                win_ssh,
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=4",
                "-o",
                "StrictHostKeyChecking=accept-new",
                "-p",
                str(port),
            ]
            if key_path:
                cmd.extend(["-i", _wsl_to_windows_path(key_path)])
            cmd.extend([target, remote_cmd])
            return cmd

    control_path = str(_ssh_control_dir() / "cm-%r@%h-%p")
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=4",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ControlMaster=auto",
        "-o",
        f"ControlPath={control_path}",
        "-o",
        "ControlPersist=600",
        "-p",
        str(port),
    ]
    if key_path:
        cmd.extend(["-i", key_path])
    cmd.extend([target, remote_cmd])
    return cmd


def is_local_macos(session: GuiSession) -> bool:
    return session.os_platform == "macos-native" and platform.system() == "Darwin" and not session.ssh_host


def resolve_macos_ssh(session: GuiSession) -> tuple[str, int, str | None, str | None]:
    if session.os_platform == "macos-wsm":
        wsm = detect_wsm()
        host = session.ssh_host or wsm["ssh_host"] or "127.0.0.1"
        port = session.ssh_port or wsm["ssh_port"] or WSM_DEFAULT_SSH_PORT
        user = session.ssh_user or wsm["ssh_user"] or WSM_DEFAULT_SSH_USER
        key = session.ssh_key or wsm["ssh_key"]
        return host, int(port), user, key
    host = session.ssh_host or os.environ.get("AGUI_MACOS_SSH_HOST", "").strip()
    port = session.ssh_port or int(os.environ.get("AGUI_MACOS_SSH_PORT", "22"))
    user = session.ssh_user or os.environ.get("AGUI_MACOS_SSH_USER", "").strip() or None
    key = session.ssh_key or os.environ.get("AGUI_MACOS_SSH_KEY", "").strip() or None
    return host, int(port), user, key


def macos_is_alive(session: GuiSession) -> bool:
    if is_local_macos(session):
        return True
    host, port, _user, _key = resolve_macos_ssh(session)
    if not host:
        return False
    if _port_open(host, port, timeout=0.35):
        return True
    if session.os_platform == "macos-wsm" and host in ("127.0.0.1", "localhost"):
        return _wsl_windows_port_open(port)
    return False


def macos_exec(
    session: GuiSession,
    command: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Run a shell command on local macOS or over multiplexed SSH (WSM / remote Mac)."""
    t0 = time.monotonic()
    clamped = max(1.0, min(float(timeout), 300.0))
    if is_local_macos(session):
        argv = ["bash", "-lc", command]
    else:
        host, port, user, key = resolve_macos_ssh(session)
        if not host:
            raise RuntimeError("No macOS SSH host configured for this session.")
        wrapped = f"export PATH=\"$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH\"; {command}"
        argv = build_ssh_command(host=host, port=port, user=user, key_path=key, remote_cmd=wrapped)

    timed_out = False
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=clamped,
            check=False,
        )
        exit_code = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = -1
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")

    return {
        "ok": exit_code == 0 and not timed_out,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "stdout": stdout[-64_000:],
        "stderr": stderr[-64_000:],
        "os_platform": session.os_platform,
    }


def macos_screenshot_bytes(
    session: GuiSession,
    *,
    fmt: str = "jpeg",
    max_width: int | None = 854,
    quality: int = 72,
) -> bytes:
    """Capture a lightweight macOS desktop frame via screencapture + sips (~40-80 KB JPEG)."""
    ext = "png" if fmt.lower() == "png" else "jpg"
    q_opt = f"-s formatOptions {max(20, min(95, int(quality)))}" if ext == "jpg" else ""
    resize_cmd = (
        f"sips --resampleWidth {int(max_width)} {q_opt} \"$tmp\" --out \"$tmp\" >/dev/null 2>&1 || true"
        if max_width
        else ""
    )
    script = (
        f"tmp=$(mktemp /tmp/agui_shot.XXXXXX.{ext}); "
        f"trap 'rm -f \"$tmp\"' EXIT; "
        f"screencapture -x -t {ext} \"$tmp\" && {resize_cmd}; "
        f"base64 < \"$tmp\" | tr -d '\\n'"
    )
    res = macos_exec(session, script, timeout=12.0)
    if not res["ok"] or not res["stdout"].strip():
        raise RuntimeError(f"macOS screenshot failed: {res['stderr'].strip() or 'no image data'}")
    return base64.b64decode(res["stdout"].strip())


def macos_open(
    session: GuiSession,
    *,
    url: str | None = None,
    app: str | None = None,
    command: str | None = None,
) -> dict[str, Any]:
    """Open a URL (preferring OpenBUA Chrome if installed), macOS .app, or custom command."""
    if url:
        q_url = shlex.quote(url)
        q_scope = shlex.quote(session.name)
        script = (
            f"if [ -f \"$HOME/.agent-gui-terminal/openbua/desktop.mjs\" ] && command -v node >/dev/null 2>&1; then "
            f"  nohup node \"$HOME/.agent-gui-terminal/openbua/desktop.mjs\" {q_scope} {q_url} >/tmp/agui_openbua.log 2>&1 & "
            f"elif [ -d \"/Applications/Google Chrome.app\" ]; then "
            f"  open -a 'Google Chrome' {q_url}; "
            f"else open {q_url}; fi"
        )
        res = macos_exec(session, script, timeout=12.0)
        return {"ok": res["ok"], "opened": url, "os_platform": session.os_platform, "stderr": res["stderr"]}

    if app:
        resolved = MACOS_APP_ALIASES.get(app.strip().lower(), app.strip())
        res = macos_exec(session, f"open -a {shlex.quote(resolved)}", timeout=12.0)
        return {"ok": res["ok"], "opened": resolved, "os_platform": session.os_platform, "stderr": res["stderr"]}

    if command:
        res = macos_exec(session, f"nohup bash -lc {shlex.quote(command)} >/tmp/agui_app.log 2>&1 &", timeout=10.0)
        return {"ok": res["ok"], "opened": command, "os_platform": session.os_platform, "stderr": res["stderr"]}

    raise ValueError("Provide url, app, or command")


def macos_click(
    session: GuiSession,
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
) -> dict[str, Any]:
    """Dispatch a sub-20ms native CoreGraphics mouse click inside macOS."""
    py_code = (
        "import Quartz, time\n"
        f"x, y, btn, cnt = {int(x)}, {int(y)}, {button!r}, {max(1, int(clicks))}\n"
        "down_t = Quartz.kCGEventRightMouseDown if btn == 'right' else Quartz.kCGEventLeftMouseDown\n"
        "up_t = Quartz.kCGEventRightMouseUp if btn == 'right' else Quartz.kCGEventLeftMouseUp\n"
        "mb = Quartz.kCGMouseButtonRight if btn == 'right' else Quartz.kCGMouseButtonLeft\n"
        "Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), mb))\n"
        "for i in range(1, cnt + 1):\n"
        "    e1 = Quartz.CGEventCreateMouseEvent(None, down_t, (x, y), mb)\n"
        "    Quartz.CGEventSetIntegerValueField(e1, Quartz.kCGMouseEventClickState, i)\n"
        "    e2 = Quartz.CGEventCreateMouseEvent(None, up_t, (x, y), mb)\n"
        "    Quartz.CGEventSetIntegerValueField(e2, Quartz.kCGMouseEventClickState, i)\n"
        "    Quartz.CGEventPost(Quartz.kCGHIDEventTap, e1)\n"
        "    Quartz.CGEventPost(Quartz.kCGHIDEventTap, e2)\n"
        "    time.sleep(0.03)\n"
    )
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    # Fallback to cliclick when PyObjC Quartz isn't installed in system Python.
    cliclick_cmd = f"cliclick {'rc' if button == 'right' else ('dc' if clicks >= 2 else 'c')}:{int(x)},{int(y)}"
    cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64}'))\" 2>/dev/null || {cliclick_cmd}"
    res = macos_exec(session, cmd, timeout=8.0)
    return {"ok": res["ok"], "x": x, "y": y, "button": button, "clicks": clicks, "stderr": res["stderr"]}


def macos_scroll(session: GuiSession, delta_y: int, *, x: int | None = None, y: int | None = None) -> dict[str, Any]:
    """Dispatch native CoreGraphics wheel scroll inside macOS."""
    move_line = (
        f"Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, ({int(x)}, {int(y)}), Quartz.kCGMouseButtonLeft))\n"
        if x is not None and y is not None
        else ""
    )
    py_code = (
        "import Quartz\n"
        + move_line
        + f"ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, {int(delta_y)})\n"
        + "Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)\n"
    )
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    res = macos_exec(session, f"python3 -c \"import base64; exec(base64.b64decode('{b64}'))\"", timeout=8.0)
    return {"ok": res["ok"], "x": x or 0, "y": y or 0, "delta_y": delta_y, "stderr": res["stderr"]}


def macos_type(session: GuiSession, text: str, *, enter: bool = False) -> dict[str, Any]:
    """Type exact UTF-8 text into the frontmost macOS application via clipboard/AppleScript."""
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    enter_clause = ' -e "tell application \\"System Events\\" to key code 36"' if enter else ""
    # Copy to pasteboard & Cmd+V for instant, lossless Unicode/multiline entry (fast & reliable).
    cmd = (
        f"printf '%s' {shlex.quote(b64)} | base64 -d | pbcopy && "
        f"osascript -e 'tell application \"System Events\" to keystroke \"v\" using command down'{enter_clause}"
    )
    res = macos_exec(session, cmd, timeout=10.0)
    return {"ok": res["ok"], "typed_chars": len(text), "enter": enter, "stderr": res["stderr"]}


def macos_press_key(session: GuiSession, keys: str) -> dict[str, Any]:
    """Press a key or modifier chord (e.g. 'Return', 'Escape', 'cmd+l', 'cmd+shift+s') in macOS."""
    raw = keys.strip()
    key_codes = {
        "return": 36,
        "enter": 36,
        "tab": 48,
        "space": 49,
        "backspace": 51,
        "delete": 51,
        "escape": 53,
        "esc": 53,
        "left": 123,
        "right": 124,
        "down": 125,
        "up": 126,
        "page_up": 116,
        "page_down": 121,
    }
    parts = [p.strip().lower() for p in raw.split("+") if p.strip()]
    mod_map = {
        "cmd": "command down",
        "command": "command down",
        "super": "command down",
        "meta": "command down",
        "ctrl": "control down",
        "control": "control down",
        "alt": "option down",
        "option": "option down",
        "shift": "shift down",
    }
    mods = [mod_map[p] for p in parts[:-1] if p in mod_map]
    main_key = parts[-1] if parts else raw.lower()
    using = f" using {{{', '.join(mods)}}}" if mods else ""

    if main_key in key_codes:
        script = f'tell application "System Events" to key code {key_codes[main_key]}{using}'
    else:
        escaped = main_key.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "System Events" to keystroke "{escaped}"{using}'

    res = macos_exec(session, f"osascript -e {shlex.quote(script)}", timeout=8.0)
    return {"ok": res["ok"], "keys": keys, "stderr": res["stderr"]}


def macos_get_active_window(session: GuiSession) -> dict[str, Any] | None:
    """Read frontmost macOS application name and window title."""
    script = (
        'tell application "System Events"\n'
        "  set p to first application process whose frontmost is true\n"
        "  set appName to name of p\n"
        '  set winTitle to ""\n'
        "  try\n"
        "    set winTitle to name of front window of p\n"
        "  end try\n"
        '  return appName & " :: " & winTitle\n'
        "end tell"
    )
    res = macos_exec(session, f"osascript -e {shlex.quote(script)}", timeout=5.0)
    if not res["ok"] or not res["stdout"].strip():
        return None
    raw = res["stdout"].strip()
    app_name, _, win_title = raw.partition(" :: ")
    title = win_title.strip() or app_name.strip()
    return {
        "window_id": app_name.strip(),
        "pid": 0,
        "x": 0,
        "y": 0,
        "width": session.width,
        "height": session.height,
        "center_x": session.width // 2,
        "center_y": session.height // 2,
        "title": f"{title} ({app_name.strip()})" if win_title.strip() and win_title.strip() != app_name.strip() else title,
    }


def macos_list_simulators(session: GuiSession) -> dict[str, Any]:
    """List available iOS / iPadOS / watchOS simulators via xcrun simctl."""
    res = macos_exec(session, "xcrun simctl list devices available --json", timeout=12.0)
    if not res["ok"]:
        return {
            "ok": False,
            "devices": [],
            "error": res["stderr"].strip() or "xcrun simctl unavailable (install Xcode inside macOS).",
        }
    try:
        parsed = json.loads(res["stdout"])
    except json.JSONDecodeError:
        return {"ok": False, "devices": [], "error": "Invalid JSON returned by xcrun simctl."}

    devices: list[dict[str, Any]] = []
    for runtime_id, entries in (parsed.get("devices") or {}).items():
        runtime_label = runtime_id.rsplit(".", 1)[-1].replace("-", " ")
        for entry in entries or []:
            if not entry.get("isAvailable", True):
                continue
            devices.append(
                {
                    "udid": entry.get("udid"),
                    "name": entry.get("name"),
                    "state": entry.get("state"),
                    "runtime": runtime_label,
                    "runtime_id": runtime_id,
                }
            )
    devices.sort(key=lambda d: (0 if d.get("state") == "Booted" else 1, str(d.get("runtime")), str(d.get("name"))))
    return {"ok": True, "devices": devices, "count": len(devices)}


def macos_boot_simulator(session: GuiSession, device: str, *, open_app: bool = True) -> dict[str, Any]:
    """Boot an iOS Simulator by UDID or device name and open Simulator.app."""
    target = device.strip()
    if not target:
        raise ValueError("Provide a simulator UDID or device name.")

    # Resolve friendly name (e.g. 'iPhone 16 Pro') to UDID when not already a UUID
    udid = target
    if len(target) != 36 or target.count("-") != 4:
        listing = macos_list_simulators(session)
        for item in listing.get("devices", []):
            if str(item.get("name", "")).lower() == target.lower():
                udid = str(item["udid"])
                break

    q_udid = shlex.quote(udid)
    open_cmd = f" && open -a Simulator --args -CurrentDeviceUDID {q_udid}" if open_app else ""
    res = macos_exec(
        session,
        f"(xcrun simctl boot {q_udid} 2>&1 || true){open_cmd}",
        timeout=25.0,
    )
    return {
        "ok": res["ok"],
        "udid": udid,
        "device": target,
        "stdout": res["stdout"].strip(),
        "stderr": res["stderr"].strip(),
    }
