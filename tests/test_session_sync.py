"""Unit tests for shared Chromium master profile cloning and sync-back."""

from __future__ import annotations

from agent_gui_terminal.session_sync import clone_master_profile, sync_profile_to_master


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
