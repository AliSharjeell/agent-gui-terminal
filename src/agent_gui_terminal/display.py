"""X11 virtual desktop process lifecycle manager (Xvfb + dbus + Openbox + x11vnc + noVNC + apps)."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from . import desktop_theme
from .config import DEFAULT_DEPTH, get_data_dir, get_logs_dir

# Built-in lightweight Linux desktop test apps agents can launch
BUILTIN_APPS: dict[str, list[str]] = {
    "galculator": ["galculator"],
    "calculator": ["galculator"],
    "mousepad": ["mousepad"],
    "editor": ["mousepad"],
    "notepad": ["mousepad"],
    "notes": ["mousepad"],
    "files": ["pcmanfm"],
    "pcmanfm": ["pcmanfm"],
    "terminal": ["xfce4-terminal", "--hide-menubar"],
    "xfce4-terminal": ["xfce4-terminal", "--hide-menubar"],
    "xterm": ["xterm", "-bg", "#09090b", "-fg", "#e4e4e7", "-fa", "DejaVu Sans Mono", "-fs", "11"],
    "xcalc": ["xcalc"],
    "xclock": ["xclock", "-digital", "-update", "1", "-bg", "#09090b", "-fg", "#e4e4e7"],
    "xeyes": ["xeyes"],
}


def find_browser_binary() -> str | None:
    for candidate in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def find_lightweight_browser(engine: str) -> tuple[str | None, str]:
    """Locate a browser binary for the requested engine ('webkit', 'netsurf', 'chrome', 'chrome-lite')."""
    if engine == "webkit":
        for cand in ("badwolf", "surf", "epiphany-browser", "epiphany", "luakit", "falkon", "midori"):
            found = shutil.which(cand)
            if found:
                return found, cand
        return None, "webkit"
    if engine == "netsurf":
        for cand in ("netsurf-gtk", "netsurf", "dillo"):
            found = shutil.which(cand)
            if found:
                return found, cand
        return None, "netsurf"
    chrome = find_browser_binary()
    return chrome, ("chrome-lite" if engine == "chrome-lite" else "chrome")


def _wrap_low_priority(cmd: list[str], *, low_priority: bool) -> list[str]:
    """Run GUI processes at lower CPU/IO priority on constrained hosts so they never starve t3/SSH."""
    if not low_priority or os.name != "posix":
        return cmd
    prefix: list[str] = []
    if shutil.which("ionice"):
        prefix.extend(["ionice", "-c", "3"])
    if shutil.which("nice"):
        prefix.extend(["nice", "-n", "10"])
    return prefix + cmd


def _open_log(session_name: str, proc_name: str):
    log_path = get_logs_dir() / f"{session_name}_{proc_name}.log"
    return open(log_path, "ab")


def _spawn_bg(
    cmd: list[str],
    env: dict[str, str],
    session_name: str,
    proc_name: str,
    *,
    low_priority: bool = False,
) -> int:
    log_fh = _open_log(session_name, proc_name)
    proc = subprocess.Popen(
        _wrap_low_priority(cmd, low_priority=low_priority),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    log_fh.close()
    return proc.pid


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # Exclude Linux zombie processes (state 'Z')
    stat_file = Path(f"/proc/{pid}/stat")
    if stat_file.exists():
        try:
            parts = stat_file.read_text(encoding="utf-8", errors="ignore").rsplit(")", 1)[-1].split()
            if parts and parts[0] == "Z":
                return False
        except OSError:
            pass
    return True


def _x11_socket_ready(display_num: int) -> bool:
    """Check both filesystem X11 socket and Linux abstract socket (used on WSLg ro /tmp/.X11-unix)."""
    if Path(f"/tmp/.X11-unix/X{display_num}").exists():
        return True
    proc_unix = Path("/proc/net/unix")
    if proc_unix.exists():
        try:
            needle = f"@/tmp/.X11-unix/X{display_num}"
            return needle in proc_unix.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            pass
    return False


def is_display_or_ports_busy(display_num: int) -> bool:
    """Return True if display X11 socket or any of its VNC/noVNC/CDP ports is currently occupied."""
    if _x11_socket_ready(display_num):
        return True
    vnc_port = 5900 + display_num
    novnc_port = 5980 + display_num
    cdp_port = 9120 + display_num
    for port in (vnc_port, novnc_port, cdp_port):
        if _port_open("127.0.0.1", port, timeout=0.05):
            return True
    return False


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _wait_for_port(host: str, port: int, timeout: float = 4.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _port_open(host, port):
            return True
        time.sleep(0.08)
    return False


def is_display_alive(pids: dict[str, int], display_num: int) -> bool:
    """Return True only if Xvfb PID is alive (not zombie) and owns this virtual display."""
    xvfb_pid = pids.get("xvfb", 0)
    if not _pid_alive(xvfb_pid):
        return False
    cmdline_file = Path(f"/proc/{xvfb_pid}/cmdline")
    if cmdline_file.exists():
        try:
            cmd = cmdline_file.read_bytes().decode("utf-8", errors="ignore")
            if "Xvfb" not in cmd:
                return False
        except OSError:
            return False
    return _x11_socket_ready(display_num)


def _has_sufficient_shm(min_mb: int = 256) -> bool:
    """Return True when /dev/shm is mounted with enough free RAM for Chrome shared memory."""
    shm = Path("/dev/shm")
    if not shm.exists() or not hasattr(os, "statvfs"):
        return False
    try:
        st = os.statvfs(str(shm))
        avail_mb = (st.f_bavail * st.f_frsize) // (1024 * 1024)
        return avail_mb >= min_mb
    except OSError:
        return False


def _build_x11vnc_cmd(display: str, vnc_port: int, *, lite: bool = False) -> list[str]:
    """Build x11vnc command tuned for responsive desktop streaming or low-CPU lite hosts."""
    cmd = [
        "x11vnc",
        "-display",
        display,
        "-rfbport",
        str(vnc_port),
        "-localhost",
        "-forever",
        "-shared",
        "-nopw",
        "-xkb",
        "-cursor",
        "arrow",
        "-quiet",
    ]
    # Keep X DAMAGE enabled. Back off while idle and shorten the wait on input.
    cmd.extend(["-nap", "-wait_ui", "2", "-wait", "30" if lite else "16",
                "-defer", "10" if lite else "5"])
    return cmd


def ensure_vnc_bridges_alive(
    *,
    session_name: str,
    display: str,
    dbus_address: str | None,
    vnc_port: int,
    novnc_port: int,
    pids: dict[str, int],
    lite: bool = False,
) -> bool:
    """Self-heal x11vnc or websockify if either died while Xvfb is still alive. Returns True if updated."""
    changed = False
    env = _x11_env(display, dbus_address)

    if shutil.which("x11vnc") and (not _pid_alive(pids.get("x11vnc", 0)) or not _port_open("127.0.0.1", vnc_port)):
        vnc_cmd = _build_x11vnc_cmd(display, vnc_port, lite=lite)
        pids["x11vnc"] = _spawn_bg(vnc_cmd, env, session_name, "x11vnc", low_priority=lite)
        _wait_for_port("127.0.0.1", vnc_port, timeout=4.0)
        changed = True

    if (
        shutil.which("websockify")
        and Path("/usr/share/novnc").exists()
        and (not _pid_alive(pids.get("novnc", 0)) or not _port_open("127.0.0.1", novnc_port))
    ):
        novnc_cmd = [
            "websockify",
            "--web=/usr/share/novnc",
            f"127.0.0.1:{novnc_port}",
            f"127.0.0.1:{vnc_port}",
        ]
        pids["novnc"] = _spawn_bg(novnc_cmd, env, session_name, "novnc")
        _wait_for_port("127.0.0.1", novnc_port, timeout=4.0)
        changed = True

    return changed


def _kill_pid(pid: int) -> None:
    if pid <= 0:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(os.getpgid(pid), sig)
        except OSError:
            try:
                os.kill(pid, sig)
            except OSError:
                return
        deadline = time.time() + 1.0
        while time.time() < deadline:
            if not _pid_alive(pid):
                return
            time.sleep(0.05)


def _x11_env(display: str, dbus_address: str | None = None) -> dict[str, str]:
    """Build an isolated X11 environment so GTK/Qt/Electron apps stay inside Xvfb (never WSLg Wayland)."""
    env = os.environ.copy()
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("GNOME_KEYRING_CONTROL", None)
    env.pop("SSH_AUTH_SOCK", None)
    env["DISPLAY"] = display
    env["GDK_BACKEND"] = "x11"
    env["QT_QPA_PLATFORM"] = "xcb"
    env["XDG_SESSION_TYPE"] = "x11"
    env["GTK_THEME"] = "Adwaita:dark"
    env["GIO_USE_VFS"] = "local"
    env["PATH"] = f"{Path.home() / '.local' / 'bin'}:{env.get('PATH', '')}"
    if dbus_address:
        env["DBUS_SESSION_BUS_ADDRESS"] = dbus_address
        env["GTK_MODULES"] = "gail:atk-bridge"
        env["NO_AT_BRIDGE"] = "0"
    return env


def _find_wsl_windows_user_home() -> Path | None:
    """Locate the primary Windows user profile folder under /mnt/c/Users when running in WSL."""
    users_root = Path("/mnt/c/Users")
    if not users_root.is_dir():
        return None
    skip = {"Public", "Default", "Default User", "All Users", "defaultuser0"}
    candidates: list[tuple[float, Path]] = []
    for child in users_root.iterdir():
        if not child.is_dir() or child.name in skip:
            continue
        dl = child / "Downloads"
        if dl.is_dir():
            try:
                candidates.append((dl.stat().st_mtime, child))
            except OSError:
                candidates.append((0.0, child))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def ensure_wsl_host_symlinks() -> dict[str, str]:
    """Expose Windows Downloads/Desktop/Documents as 1-click symlinks & GTK file-picker bookmarks in WSL."""
    win_home = _find_wsl_windows_user_home()
    if win_home is None:
        return {}
    home = Path.home()
    created: dict[str, str] = {}
    bookmark_lines: list[str] = []
    for win_name, link_name in (
        ("Downloads", "Windows-Downloads"),
        ("Desktop", "Windows-Desktop"),
        ("Documents", "Windows-Documents"),
    ):
        target = win_home / win_name
        if not target.is_dir():
            continue
        link_path = home / link_name
        if not link_path.exists() and not link_path.is_symlink():
            try:
                link_path.symlink_to(target)
            except OSError:
                pass
        created[win_name.lower()] = str(target)
        bookmark_lines.append(f"file://{link_path} {link_name}")

    # Add GTK3 bookmarks so Chrome's upload dialog and pcmanfm File Explorer list Windows folders on the left sidebar
    if bookmark_lines:
        try:
            bm_file = home / ".config" / "gtk-3.0" / "bookmarks"
            bm_file.parent.mkdir(parents=True, exist_ok=True)
            existing = bm_file.read_text(encoding="utf-8").splitlines() if bm_file.is_file() else []
            changed = False
            for line in bookmark_lines:
                if line not in existing:
                    existing.append(line)
                    changed = True
            if changed:
                bm_file.write_text("\n".join(existing) + "\n", encoding="utf-8")
        except OSError:
            pass
    return created


def start_virtual_desktop(
    *,
    session_name: str,
    display_num: int,
    width: int,
    height: int,
    vnc_port: int,
    novnc_port: int,
    profile_dir: str = "",
    cdp_port: int = 9220,
    lite: bool = False,
) -> tuple[dict[str, int], str | None]:
    """Start Xvfb, per-display D-Bus/AT-SPI, Openbox, bar/dock, x11vnc, and noVNC.

    When `lite=True` (auto-enabled on <=2.2 GB RAM hosts), uses 16-bit Xvfb without GLX,
    skips AT-SPI/wallpaper/dock overhead, throttles VNC polling, and applies nice/ionice
    so GUI workloads never starve host services like t3-serve or SSH.
    """
    ensure_wsl_host_symlinks()
    display = f":{display_num}"
    pids: dict[str, int] = {}

    # Remove stale X lock if leftover from a crash
    lock_path = Path(f"/tmp/.X{display_num}-lock")
    if lock_path.exists():
        try:
            lock_path.unlink()
        except OSError:
            pass

    base_env = _x11_env(display)

    # 1. Start Xvfb (16-bit without GLX in lite mode cuts framebuffer RAM & VNC traffic ~40%)
    depth = 16 if lite else DEFAULT_DEPTH
    xvfb_cmd = [
        "Xvfb",
        display,
        "-screen",
        "0",
        f"{width}x{height}x{depth}",
        "-ac",
        "+render",
        "-noreset",
    ]
    if not lite:
        xvfb_cmd.extend(["+extension", "GLX"])
    pids["xvfb"] = _spawn_bg(xvfb_cmd, base_env, session_name, "xvfb", low_priority=lite)

    # Wait for X11 socket (filesystem OR abstract socket on WSLg) to come up
    # Wait briefly first so an immediate Xvfb startup error (e.g., busy display) surfaces instead of matching a stale socket.
    time.sleep(0.08)
    deadline = time.time() + 6.0
    while time.time() < deadline:
        if not _pid_alive(pids["xvfb"]):
            raise RuntimeError(f"Xvfb failed to start on {display}")
        if _x11_socket_ready(display_num):
            break
        time.sleep(0.05)
    if not _pid_alive(pids["xvfb"]):
        raise RuntimeError(f"Xvfb exited right after starting on {display}")

    # 2. Start isolated per-display D-Bus session (skip heavy AT-SPI bus in lite mode)
    dbus_address: str | None = None
    if shutil.which("dbus-daemon"):
        try:
            out = subprocess.check_output(
                ["dbus-daemon", "--session", "--fork", "--print-address=1", "--print-pid=1"],
                text=True,
                timeout=3,
            ).strip().splitlines()
            if len(out) >= 2:
                dbus_address = out[0].strip()
                pids["dbus"] = int(out[1].strip())
                base_env["DBUS_SESSION_BUS_ADDRESS"] = dbus_address
                if not lite:
                    base_env["GTK_MODULES"] = "gail:atk-bridge"
                    base_env["NO_AT_BRIDGE"] = "0"
                    atspi_launcher = Path("/usr/libexec/at-spi-bus-launcher")
                    if atspi_launcher.exists():
                        pids["atspi"] = _spawn_bg(
                            [str(atspi_launcher), "--launch-immediately"],
                            base_env,
                            session_name,
                            "atspi",
                        )
        except Exception:
            pass

    # 3. Apply dark GTK config + background (solid dark zinc in lite mode; mountain wallpaper otherwise)
    desktop_theme.ensure_gtk_dark_theme()
    wallpaper = desktop_theme.get_wallpaper_path()
    if (not lite) and shutil.which("feh") and wallpaper.exists():
        subprocess.run(
            ["feh", "--no-fehbg", "--bg-fill", str(wallpaper)],
            env=base_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    elif shutil.which("xsetroot"):
        subprocess.run(
            ["xsetroot", "-solid", "#09090b"],
            env=base_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    # 4. Start Openbox window manager (~12-15 MB RAM, AguiDark macOS-inspired theme)
    if shutil.which("openbox"):
        rc_path = desktop_theme.ensure_openbox_rc()
        pids["openbox"] = _spawn_bg(
            ["openbox", "--config-file", str(rc_path)],
            base_env,
            session_name,
            "openbox",
            low_priority=lite,
        )
        time.sleep(0.2)

    # 4b. Start macOS-style top menu bar (and floating bottom dock when not in lite mode)
    if shutil.which("tint2"):
        topbar_rc, dock_rc = desktop_theme.write_session_dock_and_bar(
            session_name=session_name,
            display=display,
            profile_dir=profile_dir or str(Path.home() / ".agent-gui-terminal" / "profiles" / session_name),
            cdp_port=cdp_port,
            width=width,
            height=height,
        )
        pids["topbar"] = _spawn_bg(["tint2", "-c", str(topbar_rc)], base_env, session_name, "topbar", low_priority=lite)
        if not lite:
            pids["dock"] = _spawn_bg(["tint2", "-c", str(dock_rc)], base_env, session_name, "dock")
        time.sleep(0.2)

    # 5. Start x11vnc (adaptive X DAMAGE pacing on desktop hosts; throttled in lite mode)
    if shutil.which("x11vnc"):
        vnc_cmd = _build_x11vnc_cmd(display, vnc_port, lite=lite)
        pids["x11vnc"] = _spawn_bg(vnc_cmd, base_env, session_name, "x11vnc", low_priority=lite)
        _wait_for_port("127.0.0.1", vnc_port, timeout=4.0)

    # 6. Start websockify + noVNC for browser live view and wait until TCP port accepts connections
    if shutil.which("websockify") and Path("/usr/share/novnc").exists():
        novnc_cmd = [
            "websockify",
            "--web=/usr/share/novnc",
            f"127.0.0.1:{novnc_port}",
            f"127.0.0.1:{vnc_port}",
        ]
        pids["novnc"] = _spawn_bg(novnc_cmd, base_env, session_name, "novnc", low_priority=lite)
        _wait_for_port("127.0.0.1", novnc_port, timeout=4.0)

    return pids, dbus_address


def launch_browser(
    *,
    session_name: str,
    display: str,
    dbus_address: str | None,
    profile_dir: str,
    cdp_port: int,
    width: int,
    height: int,
    url: str | None = None,
    engine: str = "chrome",
    lite: bool = False,
) -> int:
    """Launch a browser inside the virtual display.

    Supports:
      - 'webkit': ultra-light WebKitGTK browser (badwolf, surf, epiphany, luakit, falkon, midori — ~70-130 MB RAM)
      - 'netsurf': ultra-minimal NetSurf/Dillo (~15-25 MB RAM)
      - 'chrome-lite': single-renderer low-RAM tuned Chrome/Chromium (~140-190 MB RAM, keeps CDP + shared logins)
      - 'chrome': full Chrome/Chromium with CDP & --password-store=basic
    """
    env = _x11_env(display, dbus_address)
    target_url = url or "about:blank"

    # Try lightweight non-Chromium browsers first if requested
    if engine in ("webkit", "netsurf"):
        bin_path, bin_name = find_lightweight_browser(engine)
        if bin_path:
            Path(profile_dir).mkdir(parents=True, exist_ok=True)
            env["XDG_CONFIG_HOME"] = str(Path(profile_dir) / "xdg_config")
            env["XDG_DATA_HOME"] = str(Path(profile_dir) / "xdg_data")
            env["XDG_CACHE_HOME"] = str(Path(profile_dir) / "xdg_cache")
            # Avoid WebKitGTK GPU/EGL crashes inside Xvfb
            env["WEBKIT_DISABLE_COMPOSITING_MODE"] = "1"
            env["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"

            if bin_name == "surf":
                cookie_file = str(Path(profile_dir) / "cookies.txt")
                cmd = [bin_path, "-c", cookie_file, target_url if target_url != "about:blank" else "https://example.com"]
            elif bin_name in ("epiphany-browser", "epiphany"):
                cmd = [bin_path, f"--profile={profile_dir}", target_url]
            elif bin_name == "falkon":
                cmd = [bin_path, "--profile", session_name, target_url]
            else:
                cmd = [bin_path, target_url if target_url != "about:blank" else "https://example.com"]
            return _spawn_bg(cmd, env, session_name, "browser", low_priority=True)
        # Graceful fallback to chrome-lite if requested lightweight browser isn't installed
        engine = "chrome-lite"

    bundle = get_data_dir() / "openbua"
    managed = bool(re.fullmatch(r"buabot-[a-z0-9-]+", session_name)) and all(
        (bundle / item).is_file() for item in ("desktop.mjs", "dist/bot.html", "chrome-linux64/chrome")
    ) and shutil.which("node") is not None
    browser_bin = str(bundle / "chrome-linux64/chrome") if managed else find_browser_binary()
    if not browser_bin:
        raise RuntimeError(
            "No browser binary found (checked badwolf/surf/epiphany/chrome/chromium). Run 'agui setup' first."
        )

    use_chrome_lite = lite or engine == "chrome-lite"
    cmd = _build_chrome_cmd(
        browser_bin,
        profile_dir=profile_dir,
        cdp_port=cdp_port,
        width=width,
        height=height,
        target_url=target_url,
        use_chrome_lite=use_chrome_lite,
    )
    if managed:
        cmd = ["node", str(bundle / "desktop.mjs"), session_name, *(
            flag for flag in cmd[1:] if flag != "--disable-extensions"
        )]
    return _spawn_bg(cmd, env, session_name, "browser", low_priority=use_chrome_lite)


def _build_chrome_cmd(
    browser_bin: str,
    *,
    profile_dir: str,
    cdp_port: int,
    width: int,
    height: int,
    target_url: str,
    use_chrome_lite: bool = False,
    has_sufficient_shm: bool | None = None,
) -> list[str]:
    """Build Chromium/Chrome launch flags tuned for desktop responsiveness or lite VMs."""
    cmd = [
        browser_bin,
        f"--user-data-dir={profile_dir}",
        "--password-store=basic",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-notifications",
        "--disable-infobars",
        "--disable-popup-blocking",
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        f"--window-size={width},{height}",
        "--window-position=0,0",
        "--start-maximized",
    ]
    shm_ok = _has_sufficient_shm() if has_sufficient_shm is None else has_sufficient_shm
    if not shm_ok:
        cmd.append("--disable-dev-shm-usage")

    if use_chrome_lite:
        cmd.extend(
            [
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--renderer-process-limit=1",
                "--process-per-site",
                "--js-flags=--max-old-space-size=128",
                "--disk-cache-size=16777216",
                "--media-cache-size=8388608",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-sync",
                "--disable-component-update",
                "--disable-default-apps",
                "--disable-translate",
                "--metrics-recording-only",
                "--no-pings",
                "--disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints,InterestFeedContentSuggestions,ProcessPerSiteUpToMainFrameThreshold",
            ]
        )

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        cmd.append("--no-sandbox")
    cmd.append(target_url)
    return cmd


def _resolve_cwd(cwd: str | None) -> str | None:
    """Resolve working directory, translating Windows paths (e.g. C:\\proj) to /mnt/c/proj on WSL2."""
    if not cwd:
        return None
    raw = cwd.strip()
    if not raw:
        return None
    p = Path(raw)
    if p.exists():
        return str(p)
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", raw)
    if m and Path("/mnt").exists():
        drive = m.group(1).lower()
        rest = m.group(2).replace("\\", "/")
        wsl_path = Path(f"/mnt/{drive}/{rest}")
        if wsl_path.exists():
            return str(wsl_path)
    expanded = Path(os.path.expanduser(raw))
    if expanded.exists():
        return str(expanded)
    raise ValueError(f"Working directory does not exist inside VM: '{cwd}'")


def _needs_shell(command: str) -> bool:
    return any(tok in command for tok in ("&&", "||", "|", ";", ">", "<", "$(", "`", "\n", "="))


def launch_app(
    *,
    session_name: str,
    display: str,
    dbus_address: str | None,
    app: str | None = None,
    command: str | None = None,
    cwd: str | None = None,
) -> tuple[int, str]:
    """Launch a built-in Linux GUI app (galculator, mousepad, xterm, xcalc, etc.) or custom app/command."""
    env = _x11_env(display, dbus_address)
    resolved_cwd = _resolve_cwd(cwd)

    if app:
        key = app.strip().lower()
        if key in BUILTIN_APPS:
            cmd = BUILTIN_APPS[key]
            label = key
        else:
            cmd = ["bash", "-lc", app] if _needs_shell(app) else shlex.split(app)
            label = re.sub(r"[^a-zA-Z0-9_.-]+", "_", Path(shlex.split(app)[0]).name)[:24] or "app"
    elif command:
        cmd = ["bash", "-lc", command] if _needs_shell(command) else shlex.split(command)
        first = shlex.split(command)[0] if not _needs_shell(command) else "cmd"
        label = re.sub(r"[^a-zA-Z0-9_.-]+", "_", Path(first).name)[:24] or "cmd"
    else:
        raise ValueError("Provide either app or command")

    if cmd[0] != "bash" and not shutil.which(cmd[0]) and not Path(cmd[0]).exists():
        raise RuntimeError(f"Application '{cmd[0]}' is not installed in this VM. Run 'agui setup' or install it via 'agui exec'.")

    log_fh = _open_log(session_name, f"app_{label}")
    proc = subprocess.Popen(
        cmd,
        cwd=resolved_cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    log_fh.close()
    return proc.pid, label


def exec_in_display(
    *,
    session_name: str,
    display: str,
    dbus_address: str | None,
    command: str,
    cwd: str | None = None,
    background: bool = False,
    timeout: float = 60.0,
    env_extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run a shell command or launch/test a GUI or web app inside a mini-GUI's X11 + D-Bus environment."""
    if not command or not command.strip():
        raise ValueError("Command must not be empty")

    env = _x11_env(display, dbus_address)
    if env_extra:
        env.update({str(k): str(v) for k, v in env_extra.items()})
    resolved_cwd = _resolve_cwd(cwd)

    if background:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", command.strip().split()[0])[:20].strip("_") or "app"
        log_name = f"exec_{slug}_{int(time.time())}"
        log_path = get_logs_dir() / f"{session_name}_{log_name}.log"
        with open(log_path, "ab") as log_fh:
            proc = subprocess.Popen(
                ["bash", "-lc", command],
                cwd=resolved_cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        time.sleep(0.25)
        alive = _pid_alive(proc.pid)
        initial_output = ""
        try:
            if log_path.exists():
                initial_output = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        except OSError:
            pass
        return {
            "ok": True,
            "background": True,
            "pid": proc.pid,
            "alive": alive,
            "display": display,
            "cwd": resolved_cwd or os.getcwd(),
            "log_name": log_name,
            "log_path": str(log_path),
            "initial_output": initial_output,
        }

    clamped_timeout = max(1.0, min(float(timeout), 600.0))
    t0 = time.monotonic()
    timed_out = False
    try:
        completed = subprocess.run(
            ["bash", "-lc", command],
            cwd=resolved_cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=clamped_timeout,
            check=False,
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = -1
        stdout = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        stderr = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))

    max_chars = 64_000
    truncated = len(stdout) > max_chars or len(stderr) > max_chars
    if len(stdout) > max_chars:
        stdout = stdout[-max_chars:]
    if len(stderr) > max_chars:
        stderr = stderr[-max_chars:]

    return {
        "ok": (exit_code == 0 and not timed_out),
        "background": False,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "display": display,
        "cwd": resolved_cwd or os.getcwd(),
        "stdout": stdout,
        "stderr": stderr,
        "truncated": truncated,
    }


def read_session_logs(session_name: str, *, proc: str | None = None, lines: int = 80) -> dict[str, Any]:
    """List available process logs for a mini-GUI and return the tail of the requested or latest log."""
    logs_dir = get_logs_dir()
    prefix = f"{session_name}_"
    matches = sorted(
        logs_dir.glob(f"{prefix}*.log"),
        key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
        reverse=True,
    )
    available = [p.name[len(prefix) : -4] for p in matches]
    if not matches:
        return {"session": session_name, "available": [], "proc": None, "content": ""}

    chosen = matches[0]
    if proc:
        exact = logs_dir / f"{prefix}{proc}.log"
        if exact.exists():
            chosen = exact
        else:
            partial = [p for p in matches if proc.lower() in p.name.lower()]
            if partial:
                chosen = partial[0]

    clamped = max(1, min(int(lines), 1000))
    try:
        text = chosen.read_text(encoding="utf-8", errors="replace")
        tail = "\n".join(text.splitlines()[-clamped:])
    except OSError as exc:
        tail = f"(failed to read log: {exc})"

    return {
        "session": session_name,
        "proc": chosen.name[len(prefix) : -4],
        "log_path": str(chosen),
        "available": available[:30],
        "content": tail,
    }


def stop_virtual_desktop(pids: dict[str, int], display_num: int) -> None:
    """Terminate all processes belonging to a mini-GUI session."""
    order = ("browser", "app", "dock", "topbar", "novnc", "x11vnc", "openbox", "atspi", "dbus", "xvfb")
    for key in order:
        pid = pids.get(key)
        if pid:
            _kill_pid(pid)
    for key, pid in pids.items():
        if key not in order:
            _kill_pid(pid)

    lock_path = Path(f"/tmp/.X{display_num}-lock")
    if lock_path.exists():
        try:
            lock_path.unlink()
        except OSError:
            pass
