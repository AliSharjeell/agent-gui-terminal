"""Unit tests for shared Chromium master profile cloning, SQLite cookie merging, and vault sync."""

from __future__ import annotations

import sqlite3
import stat
from pathlib import Path

from agent_gui_terminal.session_sync import (
    clone_master_profile,
    load_shared_cookies_vault,
    merge_cookies_sqlite,
    merge_shared_cookies_vault,
    seed_master_from_profiles,
    sync_profile_to_master,
)


def _create_cookie_db(db_path: Path, rows: list[tuple[str, str, str, bytes, int, int]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE cookies (
                creation_utc INTEGER NOT NULL,
                host_key TEXT NOT NULL,
                name TEXT NOT NULL,
                value TEXT NOT NULL DEFAULT '',
                path TEXT NOT NULL,
                encrypted_value BLOB NOT NULL DEFAULT X'',
                last_access_utc INTEGER NOT NULL,
                UNIQUE(host_key, name, path)
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO cookies (creation_utc, host_key, name, path, encrypted_value, last_access_utc)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [(c, h, n, p, ev, la) for h, n, p, ev, c, la in rows],
        )
        conn.commit()


def _read_cookie_map(db_path: Path) -> dict[tuple[str, str, str], tuple[bytes, int]]:
    with sqlite3.connect(str(db_path)) as conn:
        return {
            (h, n, p): (ev, la)
            for h, n, p, ev, la in conn.execute(
                "SELECT host_key, name, path, encrypted_value, last_access_utc FROM cookies"
            ).fetchall()
        }


def test_clone_master_copies_auth_and_skips_caches_and_locks(tmp_path):
    master = tmp_path / "master"
    worker = tmp_path / "worker-1"
    (master / "Default" / "Cache").mkdir(parents=True)
    (master / "Default" / "Local Storage").mkdir(parents=True)

    (master / "Local State").write_text('{"os_crypt":{}}', encoding="utf-8")
    (master / "SingletonLock").write_text("stale-lock", encoding="utf-8")
    (master / "Default" / "Cookies").write_bytes(b"SQLite cookie db")
    (master / "Default" / "Local Storage" / "leveldb.ldb").write_bytes(b"session-token")
    (master / "Default" / "Cache" / "huge_blob.bin").write_bytes(b"X" * 1024)

    stats = clone_master_profile(master, worker)
    assert stats["copied_files"] >= 2
    assert (worker / "Local State").exists()
    assert (worker / "Default" / "Cookies").read_bytes() == b"SQLite cookie db"
    assert (worker / "Default" / "Local Storage" / "leveldb.ldb").read_bytes() == b"session-token"
    assert not (worker / "SingletonLock").exists()
    assert not (worker / "Default" / "Cache").exists()


def test_sync_profile_back_to_master(tmp_path):
    master = tmp_path / "master"
    worker = tmp_path / "worker-1"
    (worker / "Default" / "Local Storage").mkdir(parents=True)
    (worker / "Default" / "Cookies").write_bytes(b"fresh-cookies-after-2fa")
    (worker / "Default" / "Local Storage" / "auth.ldb").write_bytes(b"new-jwt")
    (worker / "Local State").write_text('{"updated":true}', encoding="utf-8")

    stats = sync_profile_to_master(worker, master)
    assert stats["synced_items"] >= 3
    assert (master / "Default" / "Cookies").read_bytes() == b"fresh-cookies-after-2fa"
    assert (master / "Default" / "Local Storage" / "auth.ldb").read_bytes() == b"new-jwt"
    assert not (master / "SingletonLock").exists()


def test_merge_cookies_sqlite_preserves_distinct_sites_and_picks_newest(tmp_path):
    bot_a = tmp_path / "alex" / "Default" / "Cookies"
    bot_b = tmp_path / "ana" / "Default" / "Cookies"
    master = tmp_path / "master" / "Default" / "Cookies"

    _create_cookie_db(
        bot_a,
        [
            (".linkedin.com", "li_at", "/", b"alex-linkedin-v1", 100, 200),
            (".github.com", "user_session", "/", b"old-github", 100, 150),
        ],
    )
    _create_cookie_db(
        bot_b,
        [
            (".github.com", "user_session", "/", b"fresh-github", 100, 500),
            (".x.com", "auth_token", "/", b"ana-x-token", 300, 400),
        ],
    )

    assert merge_cookies_sqlite(bot_a, master) == 2
    assert merge_cookies_sqlite(bot_b, master) == 2

    merged = _read_cookie_map(master)
    assert merged[(".linkedin.com", "li_at", "/")] == (b"alex-linkedin-v1", 200)
    assert merged[(".github.com", "user_session", "/")] == (b"fresh-github", 500)
    assert merged[(".x.com", "auth_token", "/")] == (b"ana-x-token", 400)


def test_seed_master_from_profiles_transfers_alex_login_to_new_bot_ana(tmp_path):
    profiles = tmp_path / "profiles"
    master = profiles / "master"
    alex = profiles / "buabot-alex"
    ana = profiles / "buabot-ana"

    _create_cookie_db(
        alex / "Default" / "Cookies",
        [(".linkedin.com", "li_at", "/", b"alex-live-session", 100, 999)],
    )
    (alex / "Local State").write_text('{"os_crypt":{"key":"basic"}}', encoding="utf-8")

    seeded = seed_master_from_profiles(profiles, master, exclude_name="buabot-ana")
    assert seeded["profiles_scanned"] == 1
    assert seeded["merged_cookies"] == 1

    cloned = clone_master_profile(master, ana)
    assert cloned["merged_cookies"] == 1
    ana_cookies = _read_cookie_map(ana / "Default" / "Cookies")
    assert ana_cookies[(".linkedin.com", "li_at", "/")] == (b"alex-live-session", 999)


def test_shared_cookies_vault_merges_without_clobbering(tmp_path):
    vault = tmp_path / "master" / "shared-cookies.json"

    first = merge_shared_cookies_vault(
        vault,
        [{"domain": ".linkedin.com", "name": "li_at", "value": "token-1", "path": "/", "secure": True, "httpOnly": True}],
    )
    assert len(first) == 1

    second = merge_shared_cookies_vault(
        vault,
        [
            {"domain": ".github.com", "name": "user_session", "value": "gh-1", "path": "/", "secure": True},
            {"domain": ".linkedin.com", "name": "li_at", "value": "token-2", "path": "/", "secure": True},
        ],
    )
    assert len(second) == 2
    by_name = {(c["domain"], c["name"]): c["value"] for c in load_shared_cookies_vault(vault)}
    assert by_name[(".linkedin.com", "li_at")] == "token-2"
    assert by_name[(".github.com", "user_session")] == "gh-1"
    # Mode 0600 on POSIX
    mode = stat.S_IMODE(vault.stat().st_mode)
    assert (mode & 0o077) == 0 or mode == 0o666
