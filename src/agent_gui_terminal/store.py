"""Thread-safe and process-safe JSON state store with strict exclusive agent leasing."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import (
    DEFAULT_LEASE_TTL_SECONDS,
    FIRST_WORKER_DISPLAY,
    MASTER_DISPLAY,
    MAX_DISPLAY,
    get_lock_file,
    get_state_file,
)
from .models import CursorState, GuiSession, HumanRequest, LeaseInfo

try:
    import fcntl  # type: ignore[attr-defined]
except ImportError:
    fcntl = None  # Windows fallback (unit tests on Windows)


class GuiNotFoundError(KeyError):
    """Raised when a requested mini-GUI session does not exist."""


class LeaseConflictError(RuntimeError):
    """Raised when an agent attempts to claim or control a GUI leased by another agent."""

    def __init__(self, gui_name: str, owner: str, requester: str | None) -> None:
        self.gui_name = gui_name
        self.owner = owner
        self.requester = requester
        super().__init__(
            f"GUI '{gui_name}' is exclusively leased by agent '{owner}'. "
            f"No two agents may share a GUI. "
            f"Run 'agui ls' to see available GUIs or 'agui spawn --agent {requester or 'your-agent-id'}' "
            f"to create your own isolated mini-GUI."
        )


class HumanInterventionRequiredError(RuntimeError):
    """Raised when an agent attempts to act on a GUI waiting for human input."""

    def __init__(self, gui_name: str, reason: str, novnc_url: str) -> None:
        self.gui_name = gui_name
        self.reason = reason
        self.novnc_url = novnc_url
        super().__init__(
            f"GUI '{gui_name}' is waiting for human action: {reason}. "
            f"Ask the user to open {novnc_url} (or run 'agui attach {gui_name}') "
            f"and then resume via 'agui resume {gui_name}' or the web UI."
        )


class StateStore:
    """Atomic file-backed store managing GUI sessions and exclusive agent leases."""

    def __init__(
        self,
        state_file: Path | None = None,
        lock_file: Path | None = None,
    ) -> None:
        self.state_file = state_file or get_state_file()
        self.lock_file = lock_file or get_lock_file()
        self._thread_lock = threading.RLock()
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        with self._thread_lock:
            fh = open(self.lock_file, "a+", encoding="utf-8")
            try:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                fh.close()

    def _read_raw(self) -> dict[str, GuiSession]:
        if not self.state_file.exists():
            return {}
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        sessions: dict[str, GuiSession] = {}
        for name, item in raw.get("sessions", {}).items():
            try:
                sessions[name] = GuiSession.model_validate(item)
            except Exception:
                continue
        return sessions

    def _write_raw(self, sessions: dict[str, GuiSession]) -> None:
        payload = {
            "version": 1,
            "updated_at": time.time(),
            "sessions": {k: v.model_dump() for k, v in sessions.items()},
        }
        tmp = self.state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def _reap_expired_leases(self, sessions: dict[str, GuiSession]) -> bool:
        now = time.time()
        changed = False
        for session in sessions.values():
            if session.lease and session.lease.is_expired(now):
                session.lease = None
                if session.status == "busy":
                    session.status = "free"
                changed = True
        return changed

    def list_sessions(
        self,
        *,
        active_only: bool = False,
        needs_human_only: bool = False,
    ) -> list[GuiSession]:
        with self._locked():
            sessions = self._read_raw()
            if self._reap_expired_leases(sessions):
                self._write_raw(sessions)
            result = list(sessions.values())
            if active_only:
                result = [s for s in result if s.lease is not None or s.status in ("busy", "needs_human")]
            if needs_human_only:
                result = [s for s in result if s.status == "needs_human"]
            result.sort(key=lambda s: (0 if s.is_master else 1, s.display_num))
            return result

    def get(self, name: str) -> GuiSession:
        with self._locked():
            sessions = self._read_raw()
            if self._reap_expired_leases(sessions):
                self._write_raw(sessions)
            if name not in sessions:
                raise GuiNotFoundError(f"GUI '{name}' not found")
            return sessions[name]

    def exists(self, name: str) -> bool:
        with self._locked():
            return name in self._read_raw()

    def allocate_display_num(self, *, is_master: bool = False, check_live: bool = True) -> int:
        from . import display as display_mgr

        with self._locked():
            sessions = self._read_raw()
            used = {s.display_num for s in sessions.values()}
            if is_master:
                if MASTER_DISPLAY in used or (check_live and display_mgr.is_display_or_ports_busy(MASTER_DISPLAY)):
                    raise RuntimeError("Master GUI display (:100) is already running")
                return MASTER_DISPLAY
            for d in range(FIRST_WORKER_DISPLAY, MAX_DISPLAY + 1):
                if d not in used and (not check_live or not display_mgr.is_display_or_ports_busy(d)):
                    return d
            raise RuntimeError("No free X11 displays remaining (101-199 full)")

    def save(self, session: GuiSession) -> GuiSession:
        with self._locked():
            sessions = self._read_raw()
            sessions[session.name] = session
            self._write_raw(sessions)
            return session

    def delete(self, name: str) -> GuiSession | None:
        with self._locked():
            sessions = self._read_raw()
            removed = sessions.pop(name, None)
            self._write_raw(sessions)
            return removed

    def claim(
        self,
        name: str,
        agent_id: str,
        ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
    ) -> GuiSession:
        if not agent_id or not agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        agent_id = agent_id.strip()
        with self._locked():
            sessions = self._read_raw()
            self._reap_expired_leases(sessions)
            if name not in sessions:
                raise GuiNotFoundError(f"GUI '{name}' not found")
            session = sessions[name]
            now = time.time()
            if session.lease is not None and session.lease.agent_id != agent_id:
                raise LeaseConflictError(name, session.lease.agent_id, agent_id)
            if session.lease is not None and session.lease.agent_id == agent_id:
                session.lease.expires_at = now + ttl_seconds
                session.lease.last_activity_at = now
            else:
                session.lease = LeaseInfo(
                    agent_id=agent_id,
                    lease_id=uuid.uuid4().hex[:12],
                    claimed_at=now,
                    expires_at=now + ttl_seconds,
                    last_activity_at=now,
                )
            if session.status != "needs_human":
                session.status = "busy"
            self._write_raw(sessions)
            return session

    def release(
        self,
        name: str,
        agent_id: str | None = None,
        *,
        force: bool = False,
    ) -> GuiSession:
        with self._locked():
            sessions = self._read_raw()
            self._reap_expired_leases(sessions)
            if name not in sessions:
                raise GuiNotFoundError(f"GUI '{name}' not found")
            session = sessions[name]
            if (
                not force
                and session.lease is not None
                and agent_id is not None
                and session.lease.agent_id != agent_id
            ):
                raise LeaseConflictError(name, session.lease.agent_id, agent_id)
            session.lease = None
            if session.status == "busy":
                session.status = "free"
            self._write_raw(sessions)
            return session

    def assert_and_touch_lease(
        self,
        name: str,
        agent_id: str | None,
        action: str,
        *,
        allow_during_human: bool = False,
        ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
    ) -> GuiSession:
        """Enforce exclusive agent access before any mutating GUI operation."""
        with self._locked():
            sessions = self._read_raw()
            self._reap_expired_leases(sessions)
            if name not in sessions:
                raise GuiNotFoundError(f"GUI '{name}' not found")
            session = sessions[name]
            now = time.time()

            if session.status == "needs_human" and not allow_during_human:
                reason = session.human_request.reason if session.human_request else "Human intervention required"
                raise HumanInterventionRequiredError(name, reason, session.novnc_url)

            session.last_activity_at = now
            if session.lease is not None:
                # Strict exclusive check: if leased, caller MUST present matching agent_id
                if not agent_id or session.lease.agent_id != agent_id:
                    raise LeaseConflictError(name, session.lease.agent_id, agent_id)
                session.lease.last_action = action
                session.lease.last_activity_at = now
                session.lease.expires_at = now + ttl_seconds
            elif agent_id:
                # Auto-claim free GUI for an identified agent so no second agent can intrude
                session.lease = LeaseInfo(
                    agent_id=agent_id,
                    lease_id=uuid.uuid4().hex[:12],
                    claimed_at=now,
                    expires_at=now + ttl_seconds,
                    last_action=action,
                    last_activity_at=now,
                )
                if session.status != "needs_human":
                    session.status = "busy"

            self._write_raw(sessions)
            return session

    def update_cursor(
        self,
        name: str,
        x: int,
        y: int,
        event: str,
        *,
        increment_click: bool = False,
    ) -> CursorState | None:
        with self._locked():
            sessions = self._read_raw()
            if name not in sessions:
                return None
            session = sessions[name]
            session.cursor.x = x
            session.cursor.y = y
            session.cursor.last_event = event
            if increment_click:
                session.cursor.click_seq += 1
            now = time.time()
            session.cursor.updated_at = now
            session.last_activity_at = now
            self._write_raw(sessions)
            return session.cursor

    def set_needs_human(
        self,
        name: str,
        reason: str,
        agent_id: str | None = None,
        app_or_url: str | None = None,
    ) -> GuiSession:
        with self._locked():
            sessions = self._read_raw()
            self._reap_expired_leases(sessions)
            if name not in sessions:
                raise GuiNotFoundError(f"GUI '{name}' not found")
            session = sessions[name]
            if session.lease is not None and agent_id and session.lease.agent_id != agent_id:
                raise LeaseConflictError(name, session.lease.agent_id, agent_id)
            session.status = "needs_human"
            session.last_activity_at = time.time()
            session.human_request = HumanRequest(
                reason=reason,
                requested_by=agent_id or (session.lease.agent_id if session.lease else "agent"),
                app_or_url=app_or_url,
            )
            self._write_raw(sessions)
            return session

    def resolve_human(self, name: str) -> GuiSession:
        with self._locked():
            sessions = self._read_raw()
            self._reap_expired_leases(sessions)
            if name not in sessions:
                raise GuiNotFoundError(f"GUI '{name}' not found")
            session = sessions[name]
            if session.human_request:
                session.human_request.resolved = True
                session.human_request.resolved_at = time.time()
            session.status = "busy" if session.lease is not None else "free"
            session.last_activity_at = time.time()
            self._write_raw(sessions)
            return session

    def update_active_app(self, name: str, app_label: str) -> None:
        with self._locked():
            sessions = self._read_raw()
            if name in sessions:
                sessions[name].active_app = app_label
                sessions[name].last_activity_at = time.time()
                self._write_raw(sessions)

    def touch_activity(self, name: str) -> None:
        with self._locked():
            sessions = self._read_raw()
            if name in sessions:
                sessions[name].last_activity_at = time.time()
                self._write_raw(sessions)
