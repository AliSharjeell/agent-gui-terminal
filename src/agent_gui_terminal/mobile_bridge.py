"""Android Emulator/ADB and iOS Simulator (WSM / native macOS) discovery, provisioning, and fast CUA bridge."""

from __future__ import annotations

import base64
import io
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from . import macos_bridge
from .models import GuiSession

DEFAULT_LIGHTWEIGHT_AVD = "buabot_lite_android"
DEFAULT_LIGHTWEIGHT_IMAGE = "system-images;android-34;google_apis;x86_64"
FALLBACK_LIGHTWEIGHT_IMAGE = "system-images;android-33;google_apis;x86_64"

ANDROID_KEYCODES: dict[str, str] = {
    "home": "KEYCODE_HOME",
    "back": "KEYCODE_BACK",
    "enter": "KEYCODE_ENTER",
    "return": "KEYCODE_ENTER",
    "recents": "KEYCODE_APP_SWITCH",
    "overview": "KEYCODE_APP_SWITCH",
    "menu": "KEYCODE_MENU",
    "delete": "KEYCODE_DEL",
    "backspace": "KEYCODE_DEL",
    "tab": "KEYCODE_TAB",
    "escape": "KEYCODE_ESCAPE",
    "esc": "KEYCODE_ESCAPE",
    "volume_up": "KEYCODE_VOLUME_UP",
    "volume_down": "KEYCODE_VOLUME_DOWN",
    "power": "KEYCODE_POWER",
}

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
# Last parsed accessibility ref table per device serial: {serial: {ref_id: {...}}}
_ANDROID_REF_CACHE: dict[str, dict[str, dict[str, Any]]] = {}


def _is_wsl() -> bool:
    if platform.system() != "Linux":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _candidate_android_sdk_dirs() -> list[Path]:
    dirs: list[Path] = []
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_key, "").strip()
        if val:
            p = Path(val)
            if _safe_exists(p):
                dirs.append(p)

    sys_name = platform.system()
    if sys_name == "Windows":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            p = Path(local_app) / "Android" / "Sdk"
            if _safe_exists(p) and p not in dirs:
                dirs.append(p)
        p2 = Path.home() / "AppData" / "Local" / "Android" / "Sdk"
        if _safe_exists(p2) and p2 not in dirs:
            dirs.append(p2)
    elif sys_name == "Darwin":
        p = Path.home() / "Library" / "Android" / "sdk"
        if _safe_exists(p) and p not in dirs:
            dirs.append(p)
    else:
        for cand in (Path.home() / "Android" / "Sdk", Path("/opt/android-sdk")):
            if _safe_exists(cand) and cand not in dirs:
                dirs.append(cand)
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
                    win_sdk = child / "AppData" / "Local" / "Android" / "Sdk"
                    if _safe_exists(win_sdk) and win_sdk not in dirs:
                        dirs.append(win_sdk)
    return dirs


def _find_tool(sdk_root: Path | None, rel_candidates: list[str], path_names: list[str]) -> str | None:
    if sdk_root:
        for rel in rel_candidates:
            p = sdk_root / rel
            if _safe_exists(p):
                return str(p)
    for name in path_names:
        found = shutil.which(name)
        if found:
            return found
    return None


_ANDROID_SDK_CACHE: tuple[float, dict[str, Any]] | None = None


def find_android_sdk(*, force_refresh: bool = False) -> dict[str, Any]:
    """Locate Android SDK and core CLI binaries (cached 30s to avoid WSL 9P stat stalls)."""
    global _ANDROID_SDK_CACHE
    now = time.monotonic()
    if not force_refresh and _ANDROID_SDK_CACHE is not None and (now - _ANDROID_SDK_CACHE[0]) < 30.0:
        return dict(_ANDROID_SDK_CACHE[1])
    candidates = _candidate_android_sdk_dirs()
    sdk_root = candidates[0] if candidates else None
    is_win_sdk = bool(
        sdk_root and (platform.system() == "Windows" or str(sdk_root).startswith("/mnt/"))
    )
    exe = ".exe" if is_win_sdk else ""
    bat = ".bat" if is_win_sdk else ""

    adb = _find_tool(sdk_root, [f"platform-tools/adb{exe}"], ["adb", "adb.exe"])
    emulator = _find_tool(sdk_root, [f"emulator/emulator{exe}"], ["emulator", "emulator.exe"])
    sdkmanager = _find_tool(
        sdk_root,
        [
            f"cmdline-tools/latest/bin/sdkmanager{bat}",
            f"cmdline-tools/bin/sdkmanager{bat}",
            f"tools/bin/sdkmanager{bat}",
        ],
        ["sdkmanager", "sdkmanager.bat"],
    )
    avdmanager = _find_tool(
        sdk_root,
        [
            f"cmdline-tools/latest/bin/avdmanager{bat}",
            f"cmdline-tools/bin/avdmanager{bat}",
            f"tools/bin/avdmanager{bat}",
        ],
        ["avdmanager", "avdmanager.bat"],
    )
    info = {
        "sdk_root": str(sdk_root) if sdk_root else None,
        "adb": adb,
        "emulator": emulator,
        "sdkmanager": sdkmanager,
        "avdmanager": avdmanager,
        "ready": bool(adb),
        "can_create_avd": bool(sdkmanager and avdmanager),
    }
    _ANDROID_SDK_CACHE = (now, info)
    return dict(info)


def detect_mobile_harnesses() -> dict[str, Any]:
    """Report available mobile AI agent controller harnesses for Android and iOS."""
    sdk = find_android_sdk()
    agent_device_bin = shutil.which("agent-device") or shutil.which("agent-device.cmd")
    mobile_mcp_bin = shutil.which("mobile-mcp") or shutil.which("mobile-mcp.cmd")
    idb_bin = shutil.which("idb")
    wsm = macos_bridge.detect_wsm()
    native_mac = macos_bridge.detect_native_macos()
    return {
        "recommended_android": "agent-device" if agent_device_bin else ("mobile-mcp" if mobile_mcp_bin else "adb-uiautomator"),
        "recommended_ios": (
            "agent-device"
            if agent_device_bin
            else ("idb" if idb_bin else ("simctl-wsm" if wsm["running"] else "simctl-macos"))
        ),
        "harnesses": [
            {
                "id": "agent-device",
                "label": "Callstack agent-device",
                "platforms": ["android", "ios"],
                "installed": bool(agent_device_bin),
                "binary": agent_device_bin,
                "install_hint": "npm i -g agent-device (or built into BUABot/T3 DeviceService)",
            },
            {
                "id": "mobile-mcp",
                "label": "Mobile MCP (@mobilenext/mobile-mcp)",
                "platforms": ["android", "ios"],
                "installed": bool(mobile_mcp_bin),
                "binary": mobile_mcp_bin,
                "install_hint": "npx -y @mobilenext/mobile-mcp",
            },
            {
                "id": "adb-uiautomator",
                "label": "Fast ADB + UIAutomator (Built-in)",
                "platforms": ["android"],
                "installed": bool(sdk["adb"]),
                "binary": sdk["adb"],
                "install_hint": "Install Android Platform Tools / SDK",
            },
            {
                "id": "simctl-ios",
                "label": "Xcode simctl + idb / WSM macOS (Built-in)",
                "platforms": ["ios"],
                "installed": bool(wsm["installed"] or native_mac["installed"]),
                "binary": idb_bin or wsm.get("wsm_cli"),
                "install_hint": "Install WSM (Windows) or Xcode (macOS)",
            },
        ],
        "android_sdk": sdk,
    }


def _run_tool(cmd: list[str], *, timeout: float = 15.0, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        input=stdin_text,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        check=False,
    )


def list_android_devices() -> dict[str, Any]:
    """Scan all running Android emulators, physical USB devices, and installed AVDs."""
    sdk = find_android_sdk()
    devices: list[dict[str, Any]] = []
    avds: list[str] = []

    if sdk["emulator"]:
        res = _run_tool([sdk["emulator"], "-list-avds"], timeout=8.0)
        if res.returncode == 0:
            avds = [line.strip() for line in res.stdout.splitlines() if line.strip() and not line.startswith("INFO")]

    running_avd_names: set[str] = set()
    if sdk["adb"]:
        res = _run_tool([sdk["adb"], "devices", "-l"], timeout=8.0)
        if res.returncode == 0:
            for line in res.stdout.splitlines()[1:]:
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) < 2:
                    continue
                serial, state = parts[0], parts[1]
                kv = dict(tok.split(":", 1) for tok in parts[2:] if ":" in tok)
                is_emu = serial.startswith("emulator-")
                avd_name: str | None = None
                if is_emu and state == "device":
                    avd_res = _run_tool([sdk["adb"], "-s", serial, "emu", "avd", "name"], timeout=3.0)
                    if avd_res.returncode == 0:
                        first_line = next((ln.strip() for ln in avd_res.stdout.splitlines() if ln.strip() and ln.strip() != "OK"), "")
                        if first_line:
                            avd_name = first_line
                            running_avd_names.add(first_line)
                devices.append(
                    {
                        "id": serial,
                        "serial": serial,
                        "platform": "android",
                        "kind": "emulator" if is_emu else "physical",
                        "name": avd_name or kv.get("model", serial).replace("_", " "),
                        "avd_name": avd_name,
                        "state": "Booted" if state == "device" else state,
                        "online": state == "device",
                        "harness": "adb-uiautomator",
                    }
                )

    for avd in avds:
        if avd in running_avd_names:
            continue
        devices.append(
            {
                "id": f"avd:{avd}",
                "serial": None,
                "platform": "android",
                "kind": "emulator",
                "name": avd.replace("_", " "),
                "avd_name": avd,
                "state": "Shutdown",
                "online": False,
                "harness": "adb-uiautomator",
            }
        )

    return {
        "ok": True,
        "sdk": sdk,
        "avds": avds,
        "devices": devices,
        "count": len(devices),
    }


def start_android_avd(avd_name: str, *, lightweight: bool = True, ram_mb: int = 1536) -> dict[str, Any]:
    """Boot an installed Android AVD with minimal-RAM, smooth GPU-accelerated flags."""
    sdk = find_android_sdk()
    if not sdk["emulator"]:
        raise RuntimeError("Android emulator binary not found. Install Android SDK emulator first.")
    cmd = [sdk["emulator"], "-avd", avd_name, "-gpu", "auto"]
    if lightweight:
        cmd.extend([
            "-memory",
            str(max(1024, min(4096, int(ram_mb)))),
            "-cores",
            "2",
            "-no-boot-anim",
            "-no-audio",
            "-no-metrics",
            "-no-snapshot-save",
        ])
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=(os.name == "posix"),
    )
    return {"ok": True, "avd_name": avd_name, "pid": proc.pid, "lightweight": lightweight, "ram_mb": ram_mb}


def stop_android_device(serial: str) -> dict[str, Any]:
    """Gracefully shut down a running Android emulator via adb emu kill."""
    sdk = find_android_sdk()
    if not sdk["adb"]:
        raise RuntimeError("adb binary not found.")
    res = _run_tool([sdk["adb"], "-s", serial, "emu", "kill"], timeout=8.0)
    return {"ok": res.returncode == 0, "serial": serial, "stdout": res.stdout.strip(), "stderr": res.stderr.strip()}


def create_lightweight_android_avd(
    *,
    name: str = DEFAULT_LIGHTWEIGHT_AVD,
    system_image: str = DEFAULT_LIGHTWEIGHT_IMAGE,
    ram_mb: int = 1536,
) -> dict[str, Any]:
    """Download a lightweight x86_64 Android system image and create a fast 720x1280 AVD."""
    sdk = find_android_sdk()
    if not sdk["sdkmanager"] or not sdk["avdmanager"]:
        raise RuntimeError(
            "Android cmdline-tools (sdkmanager/avdmanager) not found in your Android SDK. "
            "Install Android Studio Command-line Tools or download from https://developer.android.com/studio#command-line-tools-only"
        )
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", name.strip()) or DEFAULT_LIGHTWEIGHT_AVD
    yes_stream = "y\n" * 40

    # Accept licenses and download lightweight image + platform-tools/emulator if missing
    _run_tool([sdk["sdkmanager"], "--licenses"], timeout=60.0, stdin_text=yes_stream)
    install_res = _run_tool(
        [sdk["sdkmanager"], "platform-tools", "emulator", system_image],
        timeout=600.0,
        stdin_text=yes_stream,
    )
    chosen_image = system_image
    if install_res.returncode != 0 and system_image == DEFAULT_LIGHTWEIGHT_IMAGE:
        chosen_image = FALLBACK_LIGHTWEIGHT_IMAGE
        install_res = _run_tool(
            [sdk["sdkmanager"], "platform-tools", "emulator", chosen_image],
            timeout=600.0,
            stdin_text=yes_stream,
        )
    if install_res.returncode != 0:
        raise RuntimeError(
            f"sdkmanager failed installing {chosen_image}: {(install_res.stderr or install_res.stdout).strip()[-400:]}"
        )

    create_res = _run_tool(
        [sdk["avdmanager"], "create", "avd", "-n", safe_name, "-k", chosen_image, "--force"],
        timeout=45.0,
        stdin_text="no\n",
    )
    if create_res.returncode != 0:
        raise RuntimeError(
            f"avdmanager create failed: {(create_res.stderr or create_res.stdout).strip()[-400:]}"
        )

    # Tune config.ini for snappy 720x1280 lightweight operation
    avd_dirs = [Path.home() / ".android" / "avd" / f"{safe_name}.avd"]
    if _is_wsl():
        for child in Path("/mnt/c/Users").iterdir() if Path("/mnt/c/Users").exists() else []:
            avd_dirs.append(child / ".android" / "avd" / f"{safe_name}.avd")
    for avd_dir in avd_dirs:
        cfg_ini = avd_dir / "config.ini"
        if cfg_ini.exists():
            try:
                existing = cfg_ini.read_text(encoding="utf-8", errors="ignore")
                tuning = (
                    f"\nhw.ramSize={int(ram_mb)}\n"
                    "hw.lcd.width=720\n"
                    "hw.lcd.height=1280\n"
                    "hw.lcd.density=320\n"
                    "hw.gpu.enabled=yes\n"
                    "hw.gpu.mode=auto\n"
                    "hw.keyboard=yes\n"
                    "fastboot.forceColdBoot=no\n"
                )
                cfg_ini.write_text(existing + tuning, encoding="utf-8")
            except OSError:
                pass
            break

    return {
        "ok": True,
        "avd_name": safe_name,
        "system_image": chosen_image,
        "ram_mb": ram_mb,
        "resolution": "720x1280",
    }


def _adb_bin() -> str:
    sdk = find_android_sdk()
    if not sdk["adb"]:
        raise RuntimeError("adb not found. Install Android Platform Tools.")
    return str(sdk["adb"])


def parse_android_ui_xml(xml_text: str, *, query: str | None = None, limit: int = 50) -> tuple[list[dict[str, Any]], str]:
    """Parse Android UIAutomator XML into compact grounded refs ([a1], [a2], ...) for fast LLM control."""
    start = xml_text.find("<hierarchy")
    if start == -1:
        return [], "no ui hierarchy"
    clean_xml = xml_text[start:]
    end = clean_xml.rfind("</hierarchy>")
    if end != -1:
        clean_xml = clean_xml[: end + len("</hierarchy>")]

    root = ET.fromstring(clean_xml)
    q = query.strip().lower() if query else None
    controls: list[dict[str, Any]] = []
    idx = 0

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        res_id = (node.attrib.get("resource-id") or "").rsplit("/", 1)[-1]
        cls = (node.attrib.get("class") or "").rsplit(".", 1)[-1]
        clickable = node.attrib.get("clickable") == "true"
        scrollable = node.attrib.get("scrollable") == "true"
        editable = "EditText" in cls or node.attrib.get("focusable") == "true" and not clickable
        label = text or desc or res_id
        if not clickable and not scrollable and not label:
            continue
        bounds_raw = node.attrib.get("bounds") or ""
        m = _BOUNDS_RE.match(bounds_raw)
        if not m:
            continue
        x1, y1, x2, y2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        if x2 <= x1 or y2 <= y1:
            continue
        if q and q not in f"{label} {desc} {res_id} {cls}".lower():
            continue

        idx += 1
        ref_id = f"a{idx}"
        actions: list[str] = []
        if clickable:
            actions.append("tap")
        if editable:
            actions.append("type")
        if scrollable:
            actions.append("scroll")
        controls.append(
            {
                "ref": ref_id,
                "role": cls or "View",
                "label": label[:80],
                "resource_id": res_id,
                "x": (x1 + x2) // 2,
                "y": (y1 + y2) // 2,
                "bounds": [x1, y1, x2, y2],
                "actions": actions or ["read"],
            }
        )
        if len(controls) >= max(1, min(limit, 120)):
            break

    lines = [f"android controls ({len(controls)}):"]
    for c in controls:
        act = ",".join(c["actions"])
        lines.append(f"  [{c['ref']}] {c['role']} \"{c['label']}\" ({c['x']},{c['y']}) [{act}]")
    return controls, "\n".join(lines)


def android_inspect_ui(serial: str, *, query: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Dump Android accessibility hierarchy and cache grounded [aN] tap/type refs."""
    adb = _adb_bin()
    res = _run_tool([adb, "-s", serial, "exec-out", "uiautomator", "dump", "/dev/tty"], timeout=10.0)
    if res.returncode != 0 or "<hierarchy" not in res.stdout:
        _run_tool([adb, "-s", serial, "shell", "uiautomator", "dump", "/sdcard/_agui_ui.xml"], timeout=10.0)
        res = _run_tool([adb, "-s", serial, "shell", "cat", "/sdcard/_agui_ui.xml"], timeout=6.0)
    controls, summary = parse_android_ui_xml(res.stdout, query=query, limit=limit)
    _ANDROID_REF_CACHE[serial] = {c["ref"]: c for c in controls}
    return {"ok": True, "serial": serial, "controls": controls, "summary": summary}


def android_tap(serial: str, *, x: int | None = None, y: int | None = None, ref: str | None = None) -> dict[str, Any]:
    """Tap by grounded accessibility ref ([a1]) or (x, y) coordinates on Android."""
    adb = _adb_bin()
    if ref:
        clean_ref = ref.strip().lstrip("[").rstrip("]")
        hit = _ANDROID_REF_CACHE.get(serial, {}).get(clean_ref)
        if not hit:
            android_inspect_ui(serial)
            hit = _ANDROID_REF_CACHE.get(serial, {}).get(clean_ref)
        if not hit:
            raise ValueError(f"Android ref '{ref}' not found. Run device state first.")
        x, y = int(hit["x"]), int(hit["y"])
    if x is None or y is None:
        raise ValueError("Provide either (x, y) or ref.")
    res = _run_tool([adb, "-s", serial, "shell", "input", "tap", str(int(x)), str(int(y))], timeout=6.0)
    return {"ok": res.returncode == 0, "serial": serial, "x": int(x), "y": int(y), "ref": ref}


def android_swipe(serial: str, x1: int, y1: int, x2: int, y2: int, *, duration_ms: int = 220) -> dict[str, Any]:
    adb = _adb_bin()
    res = _run_tool(
        [adb, "-s", serial, "shell", "input", "swipe", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(duration_ms))],
        timeout=8.0,
    )
    return {"ok": res.returncode == 0, "serial": serial, "from": [x1, y1], "to": [x2, y2]}


def android_type(serial: str, text: str, *, enter: bool = False) -> dict[str, Any]:
    adb = _adb_bin()
    escaped = text.replace("\\", "\\\\").replace(" ", "%s").replace('"', '\\"').replace("'", "\\'")
    res = _run_tool([adb, "-s", serial, "shell", "input", "text", escaped], timeout=8.0)
    if enter:
        _run_tool([adb, "-s", serial, "shell", "input", "keyevent", "KEYCODE_ENTER"], timeout=5.0)
    return {"ok": res.returncode == 0, "serial": serial, "typed_chars": len(text), "enter": enter}


def android_key(serial: str, key: str) -> dict[str, Any]:
    adb = _adb_bin()
    code = ANDROID_KEYCODES.get(key.strip().lower(), key.strip().upper())
    if not code.startswith("KEYCODE_") and not code.isdigit():
        code = f"KEYCODE_{code}"
    res = _run_tool([adb, "-s", serial, "shell", "input", "keyevent", code], timeout=6.0)
    return {"ok": res.returncode == 0, "serial": serial, "key": code}


def android_open_app(serial: str, target: str) -> dict[str, Any]:
    adb = _adb_bin()
    if target.startswith("http://") or target.startswith("https://") or "://" in target:
        res = _run_tool([adb, "-s", serial, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", target], timeout=8.0)
    else:
        res = _run_tool([adb, "-s", serial, "shell", "monkey", "-p", target, "-c", "android.intent.category.LAUNCHER", "1"], timeout=8.0)
    return {"ok": res.returncode == 0, "serial": serial, "opened": target, "stdout": res.stdout.strip()}


def android_screenshot_bytes(serial: str, *, fmt: str = "jpeg", max_width: int | None = 480, quality: int = 72) -> bytes:
    """Capture fast 480p/720p JPEG frame from an Android emulator or USB phone."""
    adb = _adb_bin()
    proc = subprocess.run([adb, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=10.0, check=False)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"Android screenshot failed for {serial}: {proc.stderr.decode('utf-8', errors='ignore').strip()}")
    raw = proc.stdout
    if fmt.lower() == "png" and not max_width:
        return raw
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw))
        if max_width and img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.BILINEAR)
        out = io.BytesIO()
        if fmt.lower() in ("jpg", "jpeg"):
            img.convert("RGB").save(out, format="JPEG", quality=quality, optimize=True)
        else:
            img.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return raw


def ios_screenshot_bytes(
    session: GuiSession,
    udid: str,
    *,
    fmt: str = "jpeg",
    max_width: int | None = 480,
    quality: int = 72,
) -> bytes:
    """Capture a compact 480p/720p frame directly from a booted iOS Simulator (on WSM or Native Mac)."""
    ext = "png" if fmt.lower() == "png" else "jpeg"
    q_udid = shlex.quote(udid)
    q_opt = f"-s formatOptions {max(20, min(95, int(quality)))}" if ext == "jpeg" else ""
    resize = f"sips --resampleWidth {int(max_width)} {q_opt} \"$tmp\" --out \"$tmp\" >/dev/null 2>&1 || true" if max_width else ""
    script = (
        f"tmp=$(mktemp /tmp/agui_ios.XXXXXX.{ext}); trap 'rm -f \"$tmp\"' EXIT; "
        f"xcrun simctl io {q_udid} screenshot --type={ext} \"$tmp\" && {resize}; "
        f"base64 < \"$tmp\" | tr -d '\\n'"
    )
    res = macos_bridge.macos_exec(session, script, timeout=12.0)
    if not res["ok"] or not res["stdout"].strip():
        raise RuntimeError(f"iOS Simulator screenshot failed: {res['stderr'].strip() or 'no frame'}")
    return base64.b64decode(res["stdout"].strip())


def ios_open_app(session: GuiSession, udid: str, target: str) -> dict[str, Any]:
    q_udid = shlex.quote(udid)
    q_target = shlex.quote(target)
    if "://" in target:
        cmd = f"xcrun simctl openurl {q_udid} {q_target}"
    else:
        cmd = f"xcrun simctl launch {q_udid} {q_target}"
    res = macos_bridge.macos_exec(session, cmd, timeout=12.0)
    return {"ok": res["ok"], "udid": udid, "opened": target, "stdout": res["stdout"].strip(), "stderr": res["stderr"].strip()}


def ios_tap(session: GuiSession, udid: str, x: int, y: int) -> dict[str, Any]:
    """Tap inside a booted iOS Simulator using idb (preferred) or Simulator window fallback."""
    q_udid = shlex.quote(udid)
    cmd = f"idb ui tap --udid {q_udid} {int(x)} {int(y)}"
    res = macos_bridge.macos_exec(session, cmd, timeout=8.0)
    return {"ok": res["ok"], "udid": udid, "x": int(x), "y": int(y), "stderr": res["stderr"].strip()}


def ios_type(session: GuiSession, udid: str, text: str) -> dict[str, Any]:
    q_udid = shlex.quote(udid)
    cmd = f"idb ui text --udid {q_udid} {shlex.quote(text)}"
    res = macos_bridge.macos_exec(session, cmd, timeout=8.0)
    return {"ok": res["ok"], "udid": udid, "typed_chars": len(text), "stderr": res["stderr"].strip()}


# ---- Physical USB iPhone support on Windows / macOS / Linux ----


def _find_pymobiledevice3() -> list[str] | None:
    bin_path = shutil.which("pymobiledevice3") or shutil.which("pymobiledevice3.exe")
    if bin_path:
        return [bin_path]
    # Check Windows user Python / agui venv from WSL or Windows
    for cand in (
        Path.home() / ".agent-gui-terminal" / "venv" / "bin" / "pymobiledevice3",
        Path.home() / ".agent-gui-terminal" / "win-venv" / "Scripts" / "pymobiledevice3.exe",
    ):
        if cand.exists():
            return [str(cand)]
    if _is_wsl():
        users_root = Path("/mnt/c/Users")
        if _safe_exists(users_root):
            try:
                children = list(users_root.iterdir())
            except OSError:
                children = []
            for child in children:
                cand = child / ".agent-gui-terminal" / "win-venv" / "Scripts" / "pymobiledevice3.exe"
                if _safe_exists(cand):
                    return [str(cand)]
    return None


def list_physical_ios_devices() -> dict[str, Any]:
    """Scan physical USB-connected iPhones/iPads on Windows/macOS/Linux via pymobiledevice3 or libimobiledevice."""
    devices: list[dict[str, Any]] = []
    pmd3 = _find_pymobiledevice3()
    if pmd3:
        res = _run_tool([*pmd3, "usbmux", "list", "--no-color"], timeout=6.0)
        if res.returncode == 0 and res.stdout.strip():
            try:
                parsed = json.loads(res.stdout)
                if isinstance(parsed, list):
                    for item in parsed:
                        udid = str(item.get("UniqueDeviceID") or item.get("Identifier") or "").strip()
                        if not udid:
                            continue
                        devices.append(
                            {
                                "id": f"ios-usb:{udid}",
                                "udid": udid,
                                "platform": "ios",
                                "kind": "physical",
                                "transport": "usb",
                                "name": str(item.get("DeviceName") or item.get("ProductType") or "iPhone"),
                                "runtime": f"iOS {item.get('ProductVersion', '')}".strip(),
                                "state": "Connected",
                                "online": True,
                                "harness": "pymobiledevice3",
                            }
                        )
            except json.JSONDecodeError:
                pass
        return {
            "ok": True,
            "tool": "pymobiledevice3",
            "installed": True,
            "devices": devices,
            "count": len(devices),
            "install_hint": "Plug in your iPhone via USB, tap Trust This Computer, and enable Developer Mode.",
        }

    idevice_id = shutil.which("idevice_id") or shutil.which("idevice_id.exe")
    if idevice_id:
        res = _run_tool([idevice_id, "-l"], timeout=5.0)
        if res.returncode == 0:
            for udid in (ln.strip() for ln in res.stdout.splitlines() if ln.strip()):
                devices.append(
                    {
                        "id": f"ios-usb:{udid}",
                        "udid": udid,
                        "platform": "ios",
                        "kind": "physical",
                        "transport": "usb",
                        "name": f"iPhone ({udid[:8]})",
                        "runtime": "iOS USB",
                        "state": "Connected",
                        "online": True,
                        "harness": "libimobiledevice",
                    }
                )
        return {
            "ok": True,
            "tool": "libimobiledevice",
            "installed": True,
            "devices": devices,
            "count": len(devices),
            "install_hint": "Plug in your iPhone via USB and tap Trust This Computer.",
        }

    return {
        "ok": True,
        "tool": None,
        "installed": False,
        "devices": [],
        "count": 0,
        "install_hint": (
            "To connect a physical iPhone directly on Windows via USB, install Apple Devices (Microsoft Store) "
            "and run: pip install pymobiledevice3 (then enable Developer Mode on your iPhone)."
        ),
    }


def physical_ios_screenshot_bytes(udid: str, *, fmt: str = "jpeg", max_width: int | None = 480, quality: int = 72) -> bytes:
    """Capture a lightweight JPEG frame from a USB-connected iPhone via pymobiledevice3 or idevicescreenshot."""
    import tempfile

    pmd3 = _find_pymobiledevice3()
    idevice_shot = shutil.which("idevicescreenshot") or shutil.which("idevicescreenshot.exe")
    if not pmd3 and not idevice_shot:
        raise RuntimeError("Install pymobiledevice3 (pip install pymobiledevice3) to capture USB iPhone frames.")

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        if pmd3:
            res = _run_tool([*pmd3, "developer", "dvt", "screenshot", "--udid", udid, str(tmp_path)], timeout=12.0)
        else:
            res = _run_tool([str(idevice_shot), "-u", udid, str(tmp_path)], timeout=12.0)
        if res.returncode != 0 or not tmp_path.exists() or tmp_path.stat().st_size == 0:
            raise RuntimeError(f"USB iPhone screenshot failed: {(res.stderr or res.stdout).strip()}")
        raw = tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)

    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw))
        if max_width and img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.BILINEAR)
        out = io.BytesIO()
        if fmt.lower() in ("jpg", "jpeg"):
            img.convert("RGB").save(out, format="JPEG", quality=quality, optimize=True)
        else:
            img.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return raw


def physical_ios_launch_app(udid: str, bundle_id: str) -> dict[str, Any]:
    """Launch an installed iOS app by bundle ID on a USB-connected iPhone via pymobiledevice3."""
    pmd3 = _find_pymobiledevice3()
    if not pmd3:
        raise RuntimeError("Install pymobiledevice3 (pip install pymobiledevice3) to launch apps on a USB iPhone.")
    res = _run_tool([*pmd3, "developer", "dvt", "launch", "--udid", udid, bundle_id], timeout=12.0)
    return {
        "ok": res.returncode == 0,
        "udid": udid,
        "opened": bundle_id,
        "stdout": res.stdout.strip(),
        "stderr": res.stderr.strip(),
    }
