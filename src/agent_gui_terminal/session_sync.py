"""Shared browser session cloning, SQLite cookie merging, and live CDP cookie sync.

Chrome/Chromium places SingletonLock on a user-data-dir so two processes cannot
open the same profile simultaneously. We solve shared logged-in sessions cleanly:
  1. Launch Chrome with `--password-store=basic` so cookies decrypt identically
     across cloned profiles on Linux without keyring lockouts.
  2. Merge SQLite `Cookies` tables across workers and `master` (never clobbering
     another bot's logins — LinkedIn in Bot A + GitHub in Bot B both persist).
  3. Automatically sync cookies/storage back to `master` on human resume, stop,
     and before spawning another bot, plus push live cookies over CDP to already
     running bot browsers so sessions transfer everywhere without re-logging in.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import struct
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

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
    "Web Data",
    "Web Data-journal",
    "Preferences",
    "Secure Preferences",
    "Local Storage",
    "Session Storage",
    "IndexedDB",
    "Network",
]

SHARED_COOKIES_FILENAME = "shared-cookies.json"


def _remove_singleton_locks(profile_dir: Path) -> None:
    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort"):
        p = profile_dir / lock_name
        if p.exists() or p.is_symlink():
            try:
                p.unlink()
            except OSError:
                pass


def _find_cookies_db(profile_dir: Path) -> Path | None:
    """Locate Chromium's Cookies SQLite DB (Default/Cookies or Default/Network/Cookies)."""
    for rel in (Path("Default/Cookies"), Path("Default/Network/Cookies")):
        cand = profile_dir / rel
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def _snapshot_sqlite_to(src_db: Path, dst_db: Path) -> bool:
    """Safely snapshot a potentially-open SQLite DB (including WAL) using sqlite3.backup."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True, timeout=2.0)
        dst_conn = sqlite3.connect(str(dst_db), timeout=2.0)
        src_conn.backup(dst_conn)
        dst_conn.commit()
        return True
    except sqlite3.Error:
        try:
            shutil.copy2(src_db, dst_db)
            return True
        except OSError:
            return False
    finally:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except sqlite3.Error:
                pass
        if src_conn is not None:
            try:
                src_conn.close()
            except sqlite3.Error:
                pass


def merge_cookies_sqlite(src_db: Path, dst_db: Path) -> int:
    """Merge Chromium cookie rows from src_db into dst_db, keeping newer rows per cookie key.

    Returns the number of cookie rows inserted or updated in dst_db.
    """
    if not src_db.is_file() or src_db.stat().st_size == 0:
        return 0
    if not dst_db.is_file() or dst_db.stat().st_size == 0:
        if not _snapshot_sqlite_to(src_db, dst_db):
            return 0
        try:
            with sqlite3.connect(str(dst_db), timeout=2.0) as conn:
                row = conn.execute("SELECT COUNT(*) FROM cookies").fetchone()
                return int(row[0]) if row else 0
        except sqlite3.Error:
            return 0

    tmp_dir = Path(tempfile.mkdtemp(prefix="agui-cookie-merge-"))
    tmp_src = tmp_dir / "src.db"
    merged = 0
    try:
        if not _snapshot_sqlite_to(src_db, tmp_src):
            return 0
        with sqlite3.connect(str(tmp_src), timeout=2.0) as sconn, sqlite3.connect(str(dst_db), timeout=2.0) as dconn:
            src_cols = [r[1] for r in sconn.execute("PRAGMA table_info(cookies)").fetchall()]
            dst_cols = [r[1] for r in dconn.execute("PRAGMA table_info(cookies)").fetchall()]
            common = [c for c in src_cols if c in dst_cols]
            if not {"host_key", "name", "path"}.issubset(common):
                return 0

            col_list = ", ".join(f'"{c}"' for c in common)
            placeholders = ", ".join("?" for _ in common)
            idx_host = common.index("host_key")
            idx_name = common.index("name")
            idx_path = common.index("path")
            idx_last = common.index("last_access_utc") if "last_access_utc" in common else -1
            idx_created = common.index("creation_utc") if "creation_utc" in common else -1

            # Index existing dst rows by (host_key, name, path) -> freshness timestamp
            existing: dict[tuple[str, str, str], int] = {}
            ts_expr = (
                "MAX(COALESCE(last_access_utc, 0), COALESCE(creation_utc, 0))"
                if idx_last >= 0 and idx_created >= 0
                else ("COALESCE(last_access_utc, 0)" if idx_last >= 0 else "0")
            )
            for h, n, p, ts in dconn.execute(f"SELECT host_key, name, path, {ts_expr} FROM cookies"):
                existing[(str(h), str(n), str(p))] = int(ts or 0)

            rows = sconn.execute(f"SELECT {col_list} FROM cookies").fetchall()
            to_upsert: list[tuple[Any, ...]] = []
            for row in rows:
                key = (str(row[idx_host]), str(row[idx_name]), str(row[idx_path]))
                src_ts = max(
                    int(row[idx_last] or 0) if idx_last >= 0 else 0,
                    int(row[idx_created] or 0) if idx_created >= 0 else 0,
                )
                prev_ts = existing.get(key)
                if prev_ts is None or src_ts >= prev_ts:
                    to_upsert.append(row)

            if to_upsert:
                # Delete matching (host_key, name, path) first to satisfy unique index regardless of creation_utc PK
                dconn.executemany(
                    "DELETE FROM cookies WHERE host_key = ? AND name = ? AND path = ?",
                    [(r[idx_host], r[idx_name], r[idx_path]) for r in to_upsert],
                )
                dconn.executemany(
                    f"INSERT OR REPLACE INTO cookies ({col_list}) VALUES ({placeholders})",
                    to_upsert,
                )
                dconn.commit()
                merged = len(to_upsert)
    except sqlite3.Error:
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return merged


def merge_logins_sqlite(src_db: Path, dst_db: Path) -> int:
    """Merge Chromium saved passwords from src_db into dst_db without losing either side's logins."""
    if not src_db.is_file() or src_db.stat().st_size == 0:
        return 0
    if not dst_db.is_file() or dst_db.stat().st_size == 0:
        if not _snapshot_sqlite_to(src_db, dst_db):
            return 0
        try:
            with sqlite3.connect(str(dst_db), timeout=2.0) as conn:
                row = conn.execute("SELECT COUNT(*) FROM logins").fetchone()
                return int(row[0]) if row else 0
        except sqlite3.Error:
            return 0

    tmp_dir = Path(tempfile.mkdtemp(prefix="agui-login-merge-"))
    tmp_src = tmp_dir / "src.db"
    merged = 0
    try:
        if not _snapshot_sqlite_to(src_db, tmp_src):
            return 0
        with sqlite3.connect(str(tmp_src), timeout=2.0) as sconn, sqlite3.connect(str(dst_db), timeout=2.0) as dconn:
            src_cols = [r[1] for r in sconn.execute("PRAGMA table_info(logins)").fetchall()]
            dst_cols = [r[1] for r in dconn.execute("PRAGMA table_info(logins)").fetchall()]
            common = [c for c in src_cols if c in dst_cols and c != "id"]
            if not {"origin_url", "username_value", "password_value", "signon_realm"}.issubset(common):
                return 0

            col_list = ", ".join(f'"{c}"' for c in common)
            placeholders = ", ".join("?" for _ in common)
            idx_realm = common.index("signon_realm")
            idx_user = common.index("username_value")
            idx_mod = common.index("date_password_modified") if "date_password_modified" in common else -1
            idx_created = common.index("date_created") if "date_created" in common else -1

            existing: dict[tuple[str, str], int] = {}
            ts_expr = (
                "MAX(COALESCE(date_password_modified, 0), COALESCE(date_created, 0))"
                if idx_mod >= 0 and idx_created >= 0
                else ("COALESCE(date_created, 0)" if idx_created >= 0 else "0")
            )
            for realm, user, ts in dconn.execute(f"SELECT signon_realm, username_value, {ts_expr} FROM logins"):
                existing[(str(realm), str(user))] = int(ts or 0)

            rows = sconn.execute(f"SELECT {col_list} FROM logins").fetchall()
            to_upsert: list[tuple[Any, ...]] = []
            for row in rows:
                key = (str(row[idx_realm]), str(row[idx_user]))
                src_ts = max(
                    int(row[idx_mod] or 0) if idx_mod >= 0 else 0,
                    int(row[idx_created] or 0) if idx_created >= 0 else 0,
                )
                prev_ts = existing.get(key)
                if prev_ts is None or src_ts >= prev_ts:
                    to_upsert.append(row)

            if to_upsert:
                dconn.executemany(
                    "DELETE FROM logins WHERE signon_realm = ? AND username_value = ?",
                    [(r[idx_realm], r[idx_user]) for r in to_upsert],
                )
                dconn.executemany(
                    f"INSERT OR REPLACE INTO logins ({col_list}) VALUES ({placeholders})",
                    to_upsert,
                )
                dconn.commit()
                merged = len(to_upsert)
    except sqlite3.Error:
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return merged


def _copy_local_state_if_missing(src_dir: Path, dst_dir: Path) -> bool:
    src = src_dir / "Local State"
    dst = dst_dir / "Local State"
    if src.is_file() and not dst.is_file():
        try:
            shutil.copy2(src, dst)
            return True
        except OSError:
            return False
    return False


def clone_master_profile(master_dir: Path, target_dir: Path) -> dict[str, int]:
    """Fast-clone and merge logged-in session state from master_dir into target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    copied_files = 0
    copied_dirs = 0
    merged_cookies = 0

    if not master_dir.exists():
        return {"copied_files": 0, "copied_dirs": 0, "merged_cookies": 0}

    master_cookies = _find_cookies_db(master_dir)
    if master_cookies is not None:
        rel = master_cookies.relative_to(master_dir)
        dst_cookies = target_dir / rel
        had_dst = dst_cookies.is_file() and dst_cookies.stat().st_size > 0
        merged_cookies = merge_cookies_sqlite(master_cookies, dst_cookies)
        if merged_cookies or (not had_dst and dst_cookies.is_file()):
            copied_files += 1

    for login_rel in (Path("Default/Login Data"), Path("Default/Login Data For Account")):
        master_logins = master_dir / login_rel
        if master_logins.is_file() and master_logins.stat().st_size > 0:
            if merge_logins_sqlite(master_logins, target_dir / login_rel) > 0:
                copied_files += 1

    for entry in master_dir.iterdir():
        if entry.name in SKIP_NAMES or entry.name == SHARED_COOKIES_FILENAME:
            continue
        dst = target_dir / entry.name
        if entry.name == "Default" and entry.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            for sub in entry.iterdir():
                if sub.name in SKIP_NAMES or sub.name in SKIP_DEFAULT_SUBDIRS:
                    continue
                if sub.name in (
                    "Cookies",
                    "Cookies-journal",
                    "Cookies-wal",
                    "Cookies-shm",
                    "Login Data",
                    "Login Data-journal",
                    "Login Data-wal",
                    "Login Data-shm",
                    "Login Data For Account",
                    "Login Data For Account-journal",
                ):
                    continue
                sub_dst = dst / sub.name
                try:
                    if sub.is_dir():
                        if sub.name == "Network":
                            sub_dst.mkdir(parents=True, exist_ok=True)
                            for net_item in sub.iterdir():
                                if net_item.name in ("Cookies", "Cookies-journal", "Cookies-wal", "Cookies-shm"):
                                    continue
                                if net_item.is_file():
                                    shutil.copy2(net_item, sub_dst / net_item.name)
                                    copied_files += 1
                            copied_dirs += 1
                            continue
                        if sub_dst.exists():
                            try:
                                if sub_dst.stat().st_mtime > sub.stat().st_mtime:
                                    continue
                            except OSError:
                                pass
                            shutil.rmtree(sub_dst, ignore_errors=True)
                        shutil.copytree(
                            sub,
                            sub_dst,
                            ignore=shutil.ignore_patterns("LOCK", "*.lock", "Cache*"),
                            dirs_exist_ok=True,
                        )
                        copied_dirs += 1
                    elif sub.is_file():
                        if sub_dst.is_file():
                            try:
                                if sub_dst.stat().st_mtime > sub.stat().st_mtime:
                                    continue
                            except OSError:
                                pass
                        shutil.copy2(sub, sub_dst)
                        copied_files += 1
                except OSError:
                    continue
        else:
            try:
                if entry.is_file():
                    if dst.is_file():
                        try:
                            if dst.stat().st_mtime > entry.stat().st_mtime:
                                continue
                        except OSError:
                            pass
                    shutil.copy2(entry, dst)
                    copied_files += 1
                elif entry.is_dir() and entry.name in ("System Profile",):
                    shutil.copytree(entry, dst, dirs_exist_ok=True)
                    copied_dirs += 1
            except OSError:
                continue

    _remove_singleton_locks(target_dir)
    return {
        "copied_files": copied_files,
        "copied_dirs": copied_dirs,
        "merged_cookies": merged_cookies,
    }


def sync_profile_to_master(worker_dir: Path, master_dir: Path) -> dict[str, int]:
    """Merge updated cookies, storage, and login state from a worker back into master."""
    if not worker_dir.exists():
        raise FileNotFoundError(f"Worker profile directory does not exist: {worker_dir}")

    master_dir.mkdir(parents=True, exist_ok=True)
    master_default = master_dir / "Default"
    master_default.mkdir(parents=True, exist_ok=True)
    worker_default = worker_dir / "Default"

    synced_items = 0
    merged_cookies = 0

    worker_cookies = _find_cookies_db(worker_dir)
    if worker_cookies is not None:
        rel = worker_cookies.relative_to(worker_dir)
        dst_cookies = master_dir / rel
        had_dst = dst_cookies.is_file() and dst_cookies.stat().st_size > 0
        merged_cookies = merge_cookies_sqlite(worker_cookies, dst_cookies)
        if merged_cookies or (not had_dst and dst_cookies.is_file()):
            synced_items += 1

    # Merge saved logins so closing an empty worker never wipes master's imported passwords.
    for login_rel in (Path("Default/Login Data"), Path("Default/Login Data For Account")):
        worker_logins = worker_dir / login_rel
        if worker_logins.is_file() and worker_logins.stat().st_size > 0:
            if merge_logins_sqlite(worker_logins, master_dir / login_rel) > 0:
                synced_items += 1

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
                    if name == "Network":
                        dst.mkdir(parents=True, exist_ok=True)
                        for net_item in src.iterdir():
                            if net_item.name in ("Cookies", "Cookies-journal", "Cookies-wal", "Cookies-shm"):
                                continue
                            if net_item.is_file():
                                shutil.copy2(net_item, dst / net_item.name)
                        synced_items += 1
                        continue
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
    return {"synced_items": synced_items, "merged_cookies": merged_cookies}


def seed_master_from_profiles(profiles_dir: Path, master_dir: Path, *, exclude_name: str | None = None) -> dict[str, int]:
    """Merge cookies from existing bot profiles into master so no login is ever stranded in one bot."""
    if not profiles_dir.is_dir():
        return {"profiles_scanned": 0, "merged_cookies": 0}
    master_dir.mkdir(parents=True, exist_ok=True)
    candidates: list[tuple[float, Path, Path]] = []
    for child in profiles_dir.iterdir():
        if not child.is_dir() or child.resolve() == master_dir.resolve():
            continue
        if exclude_name and child.name == exclude_name:
            continue
        cookies = _find_cookies_db(child)
        if cookies is None:
            continue
        try:
            mtime = cookies.stat().st_mtime
        except OSError:
            continue
        candidates.append((mtime, child, cookies))

    # Merge oldest -> newest so the freshest login always wins for conflicting keys
    candidates.sort(key=lambda item: item[0])
    total_merged = 0
    for _mtime, prof_dir, cookies_db in candidates:
        rel = cookies_db.relative_to(prof_dir)
        total_merged += merge_cookies_sqlite(cookies_db, master_dir / rel)
        for login_rel in (Path("Default/Login Data"), Path("Default/Login Data For Account")):
            prof_logins = prof_dir / login_rel
            if prof_logins.is_file() and prof_logins.stat().st_size > 0:
                merge_logins_sqlite(prof_logins, master_dir / login_rel)
        _copy_local_state_if_missing(prof_dir, master_dir)
    return {"profiles_scanned": len(candidates), "merged_cookies": total_merged}


# ---- Zero-dependency live CDP cookie export & injection (RFC-6455 over stdlib socket) ----

def _cdp_ws_send_recv(ws_url: str, payload: dict[str, Any], timeout: float = 3.0) -> dict[str, Any] | None:
    parsed = urllib.parse.urlparse(ws_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                return None
            buf += chunk
        header_end = buf.index(b"\r\n\r\n") + 4
        headers = buf[:header_end].decode("latin1", errors="ignore")
        if "101" not in headers.splitlines()[0]:
            return None
        leftover = buf[header_end:]

        # Send masked text frame (RFC 6455 client-to-server)
        body = json.dumps(payload).encode("utf-8")
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
        length = len(body)
        if length < 126:
            frame_hdr = struct.pack("!BB", 0x81, 0x80 | length)
        elif length < 65536:
            frame_hdr = struct.pack("!BBH", 0x81, 0x80 | 126, length)
        else:
            frame_hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, length)
        sock.sendall(frame_hdr + mask + masked)

        def _read_exact(n: int) -> bytes:
            nonlocal leftover
            while len(leftover) < n:
                chunk = sock.recv(max(4096, n - len(leftover)))
                if not chunk:
                    raise EOFError("ws closed")
                leftover += chunk
            out, leftover = leftover[:n], leftover[n:]
            return out

        target_id = payload.get("id")
        assembled = b""
        for _ in range(32):
            b1, b2 = _read_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            is_masked = bool(b2 & 0x80)
            plen = b2 & 0x7F
            if plen == 126:
                plen = struct.unpack("!H", _read_exact(2))[0]
            elif plen == 127:
                plen = struct.unpack("!Q", _read_exact(8))[0]
            rmask = _read_exact(4) if is_masked else None
            data = _read_exact(plen)
            if rmask:
                data = bytes(b ^ rmask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                return None
            if opcode == 0x9:
                continue
            assembled += data
            if not fin:
                continue
            text = assembled.decode("utf-8", errors="replace")
            assembled = b""
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == target_id:
                return msg
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return None


def _browser_ws_url(cdp_url: str, timeout: float = 1.5) -> str | None:
    if not cdp_url:
        return None
    base = cdp_url.rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/json/version", timeout=timeout) as resp:
            info = json.loads(resp.read().decode("utf-8", errors="replace"))
            ws = info.get("webSocketDebuggerUrl")
            return str(ws) if ws else None
    except Exception:
        return None


def export_cdp_cookies(cdp_url: str) -> list[dict[str, Any]]:
    """Read all live cookies from a running Chromium instance via CDP Storage.getCookies."""
    ws = _browser_ws_url(cdp_url)
    if not ws:
        return []
    reply = _cdp_ws_send_recv(ws, {"id": 1, "method": "Storage.getCookies", "params": {}})
    if not reply or "result" not in reply:
        return []
    cookies = reply["result"].get("cookies")
    return cookies if isinstance(cookies, list) else []


def _sanitize_cdp_cookie(c: dict[str, Any]) -> dict[str, Any] | None:
    name = c.get("name")
    value = c.get("value")
    domain = c.get("domain")
    if not isinstance(name, str) or not isinstance(value, str) or not isinstance(domain, str):
        return None
    out: dict[str, Any] = {
        "name": name,
        "value": value,
        "domain": domain,
        "path": str(c.get("path") or "/"),
        "secure": bool(c.get("secure", False)),
        "httpOnly": bool(c.get("httpOnly", False)),
    }
    same_site = c.get("sameSite")
    if same_site in ("Strict", "Lax") or (same_site == "None" and out["secure"]):
        out["sameSite"] = same_site
    expires = c.get("expires")
    if isinstance(expires, (int, float)) and expires > 0:
        out["expires"] = float(expires)
    return out


def import_cdp_cookies(cdp_url: str, cookies: list[dict[str, Any]]) -> int:
    """Inject cookies live into a running Chromium instance via CDP Storage.setCookies."""
    if not cookies:
        return 0
    ws = _browser_ws_url(cdp_url)
    if not ws:
        return 0
    cleaned = [item for item in (_sanitize_cdp_cookie(c) for c in cookies) if item is not None]
    if not cleaned:
        return 0
    reply = _cdp_ws_send_recv(ws, {"id": 2, "method": "Storage.setCookies", "params": {"cookies": cleaned}})
    if reply and "error" not in reply:
        return len(cleaned)
    # Fallback: if a single malformed cookie failed the batch, inject individually so valid auth cookies still land
    injected = 0
    for idx, cookie in enumerate(cleaned, start=3):
        res = _cdp_ws_send_recv(ws, {"id": idx, "method": "Storage.setCookies", "params": {"cookies": [cookie]}})
        if res and "error" not in res:
            injected += 1
    return injected


def merge_shared_cookies_vault(vault_path: Path, incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge incoming CDP cookies into a mode-0600 shared JSON vault without clobbering other domains."""
    existing: list[dict[str, Any]] = []
    if vault_path.is_file():
        try:
            raw = json.loads(vault_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                existing = raw
        except Exception:
            existing = []

    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in existing:
        cleaned = _sanitize_cdp_cookie(item) if isinstance(item, dict) else None
        if cleaned:
            by_key[(cleaned["domain"], cleaned["path"], cleaned["name"])] = cleaned
    for item in incoming:
        cleaned = _sanitize_cdp_cookie(item) if isinstance(item, dict) else None
        if cleaned:
            by_key[(cleaned["domain"], cleaned["path"], cleaned["name"])] = cleaned

    merged = list(by_key.values())
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = vault_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(vault_path)
    return merged


def load_shared_cookies_vault(vault_path: Path) -> list[dict[str, Any]]:
    if not vault_path.is_file():
        return []
    try:
        raw = json.loads(vault_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except Exception:
        return []


def translate_host_path_to_wsl(raw_path: str) -> Path:
    """Translate a Windows path like C:\\Users\\name\\Downloads\\vid.mp4 to /mnt/c/... on WSL."""
    cleaned = raw_path.strip().strip('"').strip("'")
    if len(cleaned) >= 3 and cleaned[1] == ":" and cleaned[2] in ("\\", "/") and Path("/mnt").is_dir():
        drive = cleaned[0].lower()
        rest = cleaned[3:].replace("\\", "/")
        return Path(f"/mnt/{drive}/{rest}")
    return Path(os.path.expanduser(cleaned))


def _active_page_ws_url(cdp_url: str, timeout: float = 1.5) -> str | None:
    if not cdp_url:
        return None
    base = cdp_url.rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/json/list", timeout=timeout) as resp:
            targets = json.loads(resp.read().decode("utf-8", errors="replace"))
        if not isinstance(targets, list):
            return None
        for t in targets:
            if not isinstance(t, dict) or t.get("type") != "page":
                continue
            url = str(t.get("url") or "")
            if url.startswith(("chrome-extension://", "devtools://")):
                continue
            ws = t.get("webSocketDebuggerUrl")
            if ws:
                return str(ws)
    except Exception:
        return None
    return None


def upload_file_cdp(cdp_url: str, raw_path: str, selector: str | None = None) -> dict[str, Any]:
    """Attach a local or Windows host file directly to a page's <input type='file'> via CDP."""
    resolved = translate_host_path_to_wsl(raw_path)
    if not resolved.is_file():
        return {"ok": False, "error": f"File not found: {resolved}"}
    ws = _active_page_ws_url(cdp_url)
    if not ws:
        return {"ok": False, "error": "No active browser tab found on CDP."}
    doc = _cdp_ws_send_recv(ws, {"id": 10, "method": "DOM.getDocument", "params": {"depth": 1, "pierce": True}})
    root_id = (doc or {}).get("result", {}).get("root", {}).get("nodeId")
    if not root_id:
        return {"ok": False, "error": "Could not inspect page DOM via CDP."}
    css = (selector or "input[type='file']").strip() or "input[type='file']"
    q = _cdp_ws_send_recv(
        ws,
        {"id": 11, "method": "DOM.querySelector", "params": {"nodeId": root_id, "selector": css}},
    )
    node_id = (q or {}).get("result", {}).get("nodeId")
    if not node_id:
        return {"ok": False, "error": f"No file input matched selector '{css}' on the active tab."}
    res = _cdp_ws_send_recv(
        ws,
        {
            "id": 12,
            "method": "DOM.setFileInputFiles",
            "params": {"nodeId": node_id, "files": [str(resolved)]},
        },
    )
    if not res or "error" in res:
        err = (res or {}).get("error", {}).get("message", "DOM.setFileInputFiles failed")
        return {"ok": False, "error": str(err)}
    return {"ok": True, "file": str(resolved), "selector": css, "size_bytes": resolved.stat().st_size}
