"""Shared browser session cloning and sync-back for Chromium/Chrome profiles.

Chrome/Chromium places SingletonLock on a user-data-dir so two processes cannot
open the same profile simultaneously. We solve shared logged-in sessions cleanly:
  1. Launch Chrome with `--password-store=basic` so cookies decrypt identically
     across cloned profiles on Linux without keyring lockouts.
  2. Clone only auth/session artifacts (Cookies, Local Storage, IndexedDB,
     Login Data, Preferences, etc.) from `master` to each worker in <1s while
     skipping heavy caches and Singleton lock files.
  3. Optionally sync updated cookies/storage from a worker back into `master`.
"""

from __future__ import annotations

import shutil
from pathlib import Path

# Lock files and volatile sockets that must NEVER be copied across instances
SKIP_NAMES = {
    "SingletonLock",
    "SingletonCookie",
    "SingletonSocket",
    "LOCK",
    "DevToolsActivePort",
    "Crashpad",
    "BrowserMetrics",
    "GrShaderCache",
    "GraphiteDawnCache",
    "ShaderCache",
    "component_crx_cache",
    "extensions_crx_cache",
    "WidevineCdm",
    "OptimizationGuidePredictionModels",
    "OnDeviceHeadSuggestModel",
}

# Heavy cache directories inside Default/ that are not needed for auth sessions
SKIP_DEFAULT_SUBDIRS = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "Service Worker",
    "DawnWebGPUCache",
    "DawnGraphiteCache",
    "blob_storage",
    "File System",
    "GCM Store",
    "Site Characteristics Database",
}

# Auth/session files & folders to synchronize back from worker -> master
SYNC_BACK_ROOT_FILES = [
    "Local State",
]

SYNC_BACK_DEFAULT_ITEMS = [
    "Cookies",
    "Cookies-journal",
    "Login Data",
    "Login Data-journal",
    "Login Data For Account",
    "Login Data For Account-journal",
    "Web Data",
    "Web Data-journal",
    "Preferences",
    "Secure Preferences",
    "Local Storage",
    "Session Storage",
    "IndexedDB",
    "Network",
]


def _remove_singleton_locks(profile_dir: Path) -> None:
    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort"):
        p = profile_dir / lock_name
        if p.exists() or p.is_symlink():
            try:
                p.unlink()
            except OSError:
                pass


def clone_master_profile(master_dir: Path, target_dir: Path) -> dict[str, int]:
    """Fast-clone logged-in session state from master_dir into target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    copied_files = 0
    copied_dirs = 0

    if not master_dir.exists():
        return {"copied_files": 0, "copied_dirs": 0}

    for entry in master_dir.iterdir():
        if entry.name in SKIP_NAMES:
            continue
        dst = target_dir / entry.name
        if entry.name == "Default" and entry.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            for sub in entry.iterdir():
                if sub.name in SKIP_NAMES or sub.name in SKIP_DEFAULT_SUBDIRS:
                    continue
                sub_dst = dst / sub.name
                try:
                    if sub.is_dir():
                        if sub_dst.exists():
                            shutil.rmtree(sub_dst, ignore_errors=True)
                        shutil.copytree(
                            sub,
                            sub_dst,
                            ignore=shutil.ignore_patterns("LOCK", "*.lock", "Cache*"),
                            dirs_exist_ok=True,
                        )
                        copied_dirs += 1
                    elif sub.is_file():
                        shutil.copy2(sub, sub_dst)
                        copied_files += 1
                except OSError:
                    continue
        else:
            try:
                if entry.is_file():
                    shutil.copy2(entry, dst)
                    copied_files += 1
                elif entry.is_dir() and entry.name in ("System Profile",):
                    shutil.copytree(entry, dst, dirs_exist_ok=True)
                    copied_dirs += 1
            except OSError:
                continue

    _remove_singleton_locks(target_dir)
    return {"copied_files": copied_files, "copied_dirs": copied_dirs}


def sync_profile_to_master(worker_dir: Path, master_dir: Path) -> dict[str, int]:
    """Copy updated cookies, storage, and login state from a worker back into master."""
    if not worker_dir.exists():
        raise FileNotFoundError(f"Worker profile directory does not exist: {worker_dir}")

    master_dir.mkdir(parents=True, exist_ok=True)
    master_default = master_dir / "Default"
    master_default.mkdir(parents=True, exist_ok=True)
    worker_default = worker_dir / "Default"

    synced_items = 0

    for root_file in SYNC_BACK_ROOT_FILES:
        src = worker_dir / root_file
        if src.is_file():
            try:
                shutil.copy2(src, master_dir / root_file)
                synced_items += 1
            except OSError:
                pass

    if worker_default.is_dir():
        for name in SYNC_BACK_DEFAULT_ITEMS:
            src = worker_default / name
            dst = master_default / name
            if not src.exists():
                continue
            try:
                if src.is_dir():
                    if dst.exists():
                        shutil.rmtree(dst, ignore_errors=True)
                    shutil.copytree(
                        src,
                        dst,
                        ignore=shutil.ignore_patterns("LOCK", "*.lock"),
                        dirs_exist_ok=True,
                    )
                    synced_items += 1
                elif src.is_file():
                    shutil.copy2(src, dst)
                    synced_items += 1
            except OSError:
                continue

    _remove_singleton_locks(master_dir)
    return {"synced_items": synced_items}
