"""Host RAM, swap, CPU load, and per-GUI RSS resource awareness & OOM guardrails."""

from __future__ import annotations

import functools
import os
import shutil
from pathlib import Path
from typing import Any, Literal

HostProfile = Literal["low_ram", "balanced", "standard"]
PressureLevel = Literal["ok", "elevated", "critical"]

# Thresholds (MiB)
LOW_RAM_TOTAL_MB = 2200
BALANCED_RAM_TOTAL_MB = 6144
CRITICAL_FREE_MB = 140
ELEVATED_FREE_MB = 360


class ResourcePressureError(RuntimeError):
    """Raised when spawning a new mini-GUI would risk OOM / swap-thrashing the host."""

    def __init__(self, message: str, snapshot: dict[str, Any]) -> None:
        super().__init__(message)
        self.snapshot = snapshot


def _read_proc_meminfo() -> dict[str, int]:
    """Read Linux /proc/meminfo values in KiB. Returns empty dict on non-Linux hosts."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.exists():
        return {}
    out: dict[str, int] = {}
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            parts = val.strip().split()
            if parts and parts[0].isdigit():
                out[key.strip()] = int(parts[0])
    except OSError:
        return {}
    return out


def _read_loadavg() -> tuple[float, float, float]:
    try:
        if hasattr(os, "getloadavg"):
            a, b, c = os.getloadavg()
            return (round(a, 2), round(b, 2), round(c, 2))
    except OSError:
        pass
    load_file = Path("/proc/loadavg")
    if load_file.exists():
        try:
            parts = load_file.read_text(encoding="utf-8", errors="ignore").split()
            if len(parts) >= 3:
                return (round(float(parts[0]), 2), round(float(parts[1]), 2), round(float(parts[2]), 2))
        except (OSError, ValueError):
            pass
    return (0.0, 0.0, 0.0)


def _proc_mem_kb(pid: int) -> int:
    """Read proportional physical RAM (Pss) to avoid double-counting shared Chrome/WebKit libs."""
    smaps = Path(f"/proc/{pid}/smaps_rollup")
    if smaps.exists():
        try:
            for line in smaps.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("Pss:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1])
        except OSError:
            pass
    status = Path(f"/proc/{pid}/status")
    if not status.exists():
        return 0
    try:
        for line in status.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("RssAnon:") or line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1])
    except OSError:
        return 0
    return 0


def _collect_descendant_pids(root_pids: set[int]) -> set[int]:
    """Walk /proc once to include descendant child processes (e.g. Chrome renderers / WebKit web processes)."""
    proc_root = Path("/proc")
    if not proc_root.exists() or not root_pids:
        return set(root_pids)

    children_by_ppid: dict[int, list[int]] = {}
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        stat_file = entry / "stat"
        try:
            raw = stat_file.read_text(encoding="utf-8", errors="ignore")
            after = raw.rsplit(")", 1)[-1].split()
            if len(after) < 2:
                continue
            ppid = int(after[1])
        except (OSError, ValueError):
            continue
        children_by_ppid.setdefault(ppid, []).append(pid)

    found: set[int] = set(root_pids)
    stack = list(found)
    while stack:
        cur = stack.pop()
        for child in children_by_ppid.get(cur, ()):
            if child not in found:
                found.add(child)
                stack.append(child)
    return found


def measure_pids_rss_mb(pids: dict[str, int]) -> float:
    """Estimate true physical RAM (PSS MiB) used by a mini-GUI's processes and their children."""
    roots = {int(p) for p in pids.values() if p and int(p) > 0}
    if not roots:
        return 0.0
    all_pids = _collect_descendant_pids(roots)
    total_kb = sum(_proc_mem_kb(pid) for pid in all_pids)
    return round(total_kb / 1024.0, 1)


@functools.lru_cache(maxsize=1)
def _cached_available_browsers() -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    candidates = {
        "webkit": ("badwolf", "surf", "epiphany-browser", "epiphany", "luakit", "falkon", "midori"),
        "netsurf": ("netsurf-gtk", "netsurf", "dillo"),
        "chrome": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
    }
    for family, bins in candidates.items():
        for b in bins:
            path = shutil.which(b)
            if path:
                found.append((family, path))
                break
    return tuple(found)


def detect_available_browsers() -> dict[str, str]:
    """Discover installed browsers ordered from lightest WebKit/NetSurf to full Chromium/Chrome."""
    return dict(_cached_available_browsers())


def classify_host_profile(mem_total_mb: int) -> HostProfile:
    if mem_total_mb <= 0:
        return "standard"
    if mem_total_mb <= LOW_RAM_TOTAL_MB:
        return "low_ram"
    if mem_total_mb <= BALANCED_RAM_TOTAL_MB:
        return "balanced"
    return "standard"


def get_host_resources(
    *,
    sessions: list[Any] | None = None,
    override_meminfo: dict[str, int] | None = None,
    override_load: tuple[float, float, float] | None = None,
    override_cpu_count: int | None = None,
) -> dict[str, Any]:
    """Return a structured host RAM/swap/CPU/browser snapshot so agents can drive GUIs safely."""
    mem = override_meminfo if override_meminfo is not None else _read_proc_meminfo()
    load1, load5, load15 = override_load if override_load is not None else _read_loadavg()
    cpu_count = override_cpu_count or os.cpu_count() or 1

    mem_total_mb = round(mem.get("MemTotal", 0) / 1024)
    mem_avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
    mem_available_mb = round(mem_avail_kb / 1024)
    mem_used_mb = max(0, mem_total_mb - mem_available_mb) if mem_total_mb else 0
    mem_used_pct = round((mem_used_mb / mem_total_mb) * 100.0, 1) if mem_total_mb else 0.0

    swap_total_mb = round(mem.get("SwapTotal", 0) / 1024)
    swap_free_mb = round(mem.get("SwapFree", 0) / 1024)
    swap_used_mb = max(0, swap_total_mb - swap_free_mb) if swap_total_mb else 0

    profile = classify_host_profile(mem_total_mb)

    # Assess live memory & CPU pressure
    pressure: PressureLevel = "ok"
    if mem_total_mb > 0:
        swap_heavy = swap_used_mb >= 512 and mem_available_mb < 220
        if (
            mem_available_mb < CRITICAL_FREE_MB
            or mem_used_pct >= 92.0
            or swap_heavy
            or load1 >= max(4.0, cpu_count * 4.0)
        ):
            pressure = "critical"
        elif (
            mem_available_mb < ELEVATED_FREE_MB
            or mem_used_pct >= 80.0
            or load1 >= max(2.0, cpu_count * 2.0)
        ):
            pressure = "elevated"

    browsers = detect_available_browsers()
    if profile == "low_ram":
        recommended_max_guis = 1
        recommended_resolution = "1024x640"
        if "webkit" in browsers:
            recommended_browser = "webkit"
        elif "chrome" in browsers:
            recommended_browser = "chrome-lite"
        elif "netsurf" in browsers:
            recommended_browser = "netsurf"
        else:
            recommended_browser = "none"
    elif profile == "balanced":
        recommended_max_guis = max(1, min(3, mem_total_mb // 1500))
        recommended_resolution = "1280x800"
        recommended_browser = "chrome-lite" if mem_available_mb < 900 else "chrome"
    else:
        recommended_max_guis = max(2, min(8, mem_total_mb // 1200))
        recommended_resolution = "1280x800"
        recommended_browser = "chrome"

    per_session_rss: dict[str, float] = {}
    if sessions:
        for s in sessions:
            pids = getattr(s, "pids", None) or {}
            name = getattr(s, "name", "")
            if name:
                per_session_rss[name] = measure_pids_rss_mb(pids)

    # Actionable guidance for AI agents
    if pressure == "critical":
        advice = (
            f"CRITICAL RAM/CPU pressure ({mem_available_mb}/{mem_total_mb} MiB free, swap {swap_used_mb} MiB, load {load1}). "
            "Stop unused GUIs with `agui stop <name>`, avoid opening a second browser (including T3 preview_open on this host), "
            "and use `--lite --browser webkit` (or `--no-browser`)."
        )
    elif profile == "low_ram":
        advice = (
            f"Low-RAM host ({mem_total_mb} MiB RAM, {mem_available_mb} MiB free). "
            f"Auto-enabling lite mode (1024x640x16, nice/ionice, browser={recommended_browser}). "
            "Run at most 1 GUI at a time, never open a second headless preview browser on this VM, and `agui stop` when done."
        )
    elif pressure == "elevated":
        advice = (
            f"Elevated memory/CPU usage ({mem_available_mb}/{mem_total_mb} MiB free, load {load1}). "
            "Prefer `--lite` or `--browser chrome-lite` and stop finished GUIs."
        )
    else:
        advice = f"Healthy host ({mem_available_mb}/{mem_total_mb} MiB free, load {load1}); up to ~{recommended_max_guis} concurrent GUIs."

    return {
        "mem_total_mb": mem_total_mb,
        "mem_available_mb": mem_available_mb,
        "mem_used_mb": mem_used_mb,
        "mem_used_pct": mem_used_pct,
        "swap_total_mb": swap_total_mb,
        "swap_used_mb": swap_used_mb,
        "load_1m": load1,
        "load_5m": load5,
        "load_15m": load15,
        "cpu_count": cpu_count,
        "profile": profile,
        "pressure": pressure,
        "recommended_max_guis": recommended_max_guis,
        "recommended_resolution": recommended_resolution,
        "recommended_browser": recommended_browser,
        "available_browsers": sorted(browsers.keys()),
        "per_session_rss_mb": per_session_rss,
        "advice": advice,
    }


def check_spawn_budget(
    snapshot: dict[str, Any],
    *,
    active_count: int,
    wants_browser: bool,
    browser_engine: str,
    force_low_ram: bool = False,
) -> tuple[bool, str | None, ResourcePressureError | None]:
    """Guardrail preventing OOM / swap-thrashing crashes when spawning a new mini-GUI."""
    mem_total = snapshot.get("mem_total_mb", 0)
    if mem_total <= 0:
        return True, None, None

    avail = snapshot.get("mem_available_mb", 0)
    pressure = snapshot.get("pressure", "ok")
    profile = snapshot.get("profile", "standard")
    max_guis = snapshot.get("recommended_max_guis", 4)

    # Estimate minimum RAM headroom needed to spawn safely without thrashing
    if not wants_browser or browser_engine == "none":
        min_needed_mb = 75
    elif browser_engine in ("webkit", "netsurf"):
        min_needed_mb = 120
    elif browser_engine == "chrome-lite":
        min_needed_mb = 160
    else:
        min_needed_mb = 260

    if not force_low_ram:
        if pressure == "critical" or avail < min_needed_mb:
            err = ResourcePressureError(
                f"Refusing to spawn GUI: low host headroom ({avail} MiB free / {mem_total} MiB total, "
                f"swap {snapshot.get('swap_used_mb', 0)} MiB, load {snapshot.get('load_1m', 0)}; "
                f"need ~{min_needed_mb} MiB for browser='{browser_engine}'). "
                "Stop existing GUIs (`agui stop <name>`), use `--lite --browser webkit` or `--no-browser`, "
                "or pass `--force-low-ram` to override.",
                snapshot=snapshot,
            )
            return False, None, err

        if profile == "low_ram" and active_count >= max_guis:
            err = ResourcePressureError(
                f"Low-RAM host ({mem_total} MiB RAM) already has {active_count} active GUI(s) "
                f"(recommended max: {max_guis}). Stop an existing GUI (`agui stop <name>`) first "
                "to avoid swap thrashing, or pass `--force-low-ram` to override.",
                snapshot=snapshot,
            )
            return False, None, err

    warning: str | None = None
    if pressure == "elevated" or profile == "low_ram":
        warning = snapshot.get("advice")
    return True, warning, None
