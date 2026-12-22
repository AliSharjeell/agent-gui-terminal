"""High-level multi-GUI orchestrator with exclusive agent leases, session cloning, and live events."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from . import cua_bridge, display as display_mgr, macos_bridge, resources as res_mgr, window_mgr
from .config import (
    DEFAULT_LEASE_TTL_SECONDS,
    display_to_cdp_port,
    display_to_novnc_port,
    display_to_vnc_port,
    get_master_profile_dir,
    get_profiles_dir,
)
from .models import GuiSession, LeaseInfo, OsPlatform
from .session_sync import (
    SHARED_COOKIES_FILENAME,
    clone_master_profile,
    export_cdp_cookies,
    import_cdp_cookies,
    load_shared_cookies_vault,
    merge_shared_cookies_vault,
    seed_master_from_profiles,
    sync_profile_to_master,
    upload_file_cdp,
)
from .store import GuiNotFoundError, StateStore


class EventBus:
    """Ultra-lightweight in-process pub/sub for SSE real-time UI updates and cursor animations."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"type": event_type, "ts": time.time(), **payload}
        if not self._subscribers:
            return
        if self._loop and self._loop.is_running():
            for q in list(self._subscribers):
                self._loop.call_soon_threadsafe(self._safe_put, q, msg)
        else:
            for q in list(self._subscribers):
                self._safe_put(q, msg)

    @staticmethod
    def _safe_put(q: asyncio.Queue[dict[str, Any]], msg: dict[str, Any]) -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass


def _sanitize_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-").lower()
    if not cleaned:
        cleaned = f"gui-{uuid.uuid4().hex[:6]}"
    return cleaned[:40]


class GuiOrchestrator:
    """Coordinates multiple isolated X11 mini-GUIs with strict exclusive agent leasing."""

    def __init__(
        self,
        store: StateStore | None = None,
        events: EventBus | None = None,
        *,
        dry_run: bool = False,
        resource_provider: Callable[[list[GuiSession]], dict[str, Any]] | None = None,
    ) -> None:
        self.store = store or StateStore()
        self.events = events or EventBus()
        self.dry_run = dry_run
        self._resource_provider = resource_provider
        self._last_spawn_warning: str | None = None

    @staticmethod
    def _is_macos(session: GuiSession) -> bool:
        return session.os_platform in ("macos-native", "macos-wsm")

    def list_platforms(self) -> list[dict[str, Any]]:
        return macos_bridge.detect_available_platforms()

    def get_resources(self, sessions: list[GuiSession] | None = None) -> dict[str, Any]:
        sess_list = sessions if sessions is not None else self.store.list_sessions()
        if self._resource_provider is not None:
            return self._resource_provider(sess_list)
        return res_mgr.get_host_resources(sessions=None if self.dry_run else sess_list)

    def reconcile_sessions(self) -> list[str]:
        """Prune zombie sessions whose display/VM exited and self-heal VNC bridges."""
        if self.dry_run:
            return []
        pruned: list[str] = []
        for session in self.store.list_sessions():
            if self._is_macos(session):
                if not macos_bridge.macos_is_alive(session):
                    self.store.delete(session.name)
                    pruned.append(session.name)
                    self.events.publish("session_stopped", {"name": session.name})
                continue
            if session.os_platform == "windows-wacos":
                continue
            if not display_mgr.is_display_alive(session.pids, session.display_num):
                self.store.delete(session.name)
                pruned.append(session.name)
                self.events.publish("session_stopped", {"name": session.name})
                continue
            # Xvfb is alive — make sure x11vnc & noVNC websockify are still listening
            if display_mgr.ensure_vnc_bridges_alive(
                session_name=session.name,
                display=session.display,
                dbus_address=session.dbus_address,
                vnc_port=session.vnc_port,
                novnc_port=session.novnc_port,
                pids=session.pids,
                lite=session.lite,
            ):
                self.store.save(session)
                self.events.publish("session_updated", {"session": session.to_public_dict()})
        return pruned

    def list_sessions(
        self,
        *,
        active_only: bool = False,
        needs_human_only: bool = False,
    ) -> list[GuiSession]:
        self.reconcile_sessions()
        sessions = self.store.list_sessions(
            active_only=active_only,
            needs_human_only=needs_human_only,
        )
        if not self.dry_run:
            for s in sessions:
                s.rss_mb = res_mgr.measure_pids_rss_mb(s.pids) if s.os_platform == "linux" else None
        return sessions

    def get(self, name: str) -> GuiSession:
        session = self.store.get(name)
        if not self.dry_run:
            if self._is_macos(session):
                if not macos_bridge.macos_is_alive(session):
                    self.store.delete(name)
                    self.events.publish("session_stopped", {"name": name})
                    raise GuiNotFoundError(
                        f"macOS session '{name}' ({session.os_platform}) is no longer reachable."
                    )
                return session
            if session.os_platform == "windows-wacos":
                return session
            if not display_mgr.is_display_alive(session.pids, session.display_num):
                self.store.delete(name)
                self.events.publish("session_stopped", {"name": name})
                raise GuiNotFoundError(
                    f"GUI '{name}' is no longer running (its X11 display exited). Spawn a new one with 'agui spawn'."
                )
            session.rss_mb = res_mgr.measure_pids_rss_mb(session.pids)
        return session

    def spawn(
        self,
        *,
        name: str | None = None,
        agent_id: str | None = None,
        os_platform: OsPlatform = "linux",
        ssh_host: str | None = None,
        ssh_port: int | None = None,
        ssh_user: str | None = None,
        ssh_key: str | None = None,
        width: int = 1280,
        height: int = 800,
        from_master: bool = True,
        launch_browser: bool = True,
        browser: str = "auto",
        lite: bool | None = None,
        force_low_ram: bool = False,
        url: str | None = None,
        app: str | None = None,
        is_master: bool = False,
        ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
    ) -> GuiSession:
        self.reconcile_sessions()
        if is_master:
            session_name = "master"
            if self.store.exists("master"):
                return self.store.get("master")
        else:
            session_name = _sanitize_name(name) if name else f"gui-{uuid.uuid4().hex[:6]}"
            if self.store.exists(session_name):
                raise ValueError(
                    f"GUI '{session_name}' already exists. Choose a different name or run 'agui ls'."
                )

        if os_platform in ("macos-native", "macos-wsm", "windows-wacos"):
            display_num = self.store.allocate_display_num(is_master=False, check_live=False)
            now = time.time()
            lease = (
                LeaseInfo(
                    agent_id=agent_id.strip(),
                    lease_id=uuid.uuid4().hex[:12],
                    claimed_at=now,
                    expires_at=now + ttl_seconds,
                    last_action="spawn",
                    last_activity_at=now,
                )
                if agent_id and agent_id.strip()
                else None
            )
            profile_dir = get_profiles_dir() / session_name
            profile_dir.mkdir(parents=True, exist_ok=True)
            caps = (
                ["macos-apps", "xcode", "ios-simulator", "chrome-openbua", "cua-driver"]
                if os_platform in ("macos-native", "macos-wsm")
                else ["windows-apps", "chrome-openbua", "wacos-shell"]
            )
            session = GuiSession(
                name=session_name,
                display=f"{os_platform}:{display_num}",
                display_num=display_num,
                width=width,
                height=height,
                vnc_port=0,
                novnc_port=0,
                cdp_port=0,
                os_platform=os_platform,
                ssh_host=ssh_host,
                ssh_port=ssh_port,
                ssh_user=ssh_user,
                ssh_key=ssh_key,
                capabilities=caps,
                is_master=False,
                profile_dir=str(profile_dir),
                status="busy" if lease else "free",
                lease=lease,
                active_app=url or app or os_platform,
                lite=bool(lite),
                browser_engine="chrome" if launch_browser else "none",
            )
            if not self.dry_run and os_platform in ("macos-native", "macos-wsm"):
                if not macos_bridge.macos_is_alive(session):
                    if os_platform == "macos-wsm":
                        wsm_info = macos_bridge.detect_wsm()
                        raise RuntimeError(
                            f"WSM macOS runtime is not reachable on SSH ({wsm_info.get('ssh_host') or '127.0.0.1'}:{wsm_info.get('ssh_port') or 2222}). "
                            f"{wsm_info.get('setup_hint') or 'Start WSM before booting a macOS (WSM) bot.'}"
                        )
                    raise RuntimeError(
                        "Native macOS host is not reachable. Run on macOS directly or configure SSH host/user "
                        "(e.g. your Mac's LAN/Tailscale IP) in the bot's desktop settings."
                    )
                if url or app:
                    macos_bridge.macos_open(session, url=url, app=app)
            self.store.save(session)
            self.events.publish("session_spawned", {"session": session.to_public_dict()})
            return session

        existing = self.store.list_sessions()
        snapshot = self.get_resources(existing)

        # Auto-engage lite mode & lightweight browser engine on constrained hosts (<= 2.2 GB RAM)
        use_lite = lite if lite is not None else (snapshot.get("profile") == "low_ram")
        eff_width = 1024 if (use_lite and width == 1280) else width
        eff_height = 640 if (use_lite and height == 800) else height

        wants_browser = bool(launch_browser and not app and browser != "none")
        if not wants_browser:
            resolved_browser = "none"
        elif browser == "auto":
            rec = snapshot.get("recommended_browser", "chrome")
            resolved_browser = rec if rec != "none" else "chrome-lite"
        else:
            resolved_browser = browser

        # Enforce RAM/load guardrails so agents never OOM-crash a 1 GB cloud VM
        allowed, warning, err = res_mgr.check_spawn_budget(
            snapshot,
            active_count=len(existing),
            wants_browser=wants_browser,
            browser_engine=resolved_browser,
            force_low_ram=force_low_ram,
        )
        if not allowed and err is not None:
            raise err
        self._last_spawn_warning = warning

        display_num = self.store.allocate_display_num(is_master=is_master, check_live=not self.dry_run)
        display = f":{display_num}"
        vnc_port = display_to_vnc_port(display_num)
        novnc_port = display_to_novnc_port(display_num)
        cdp_port = display_to_cdp_port(display_num)

        master_dir = get_master_profile_dir()
        if is_master:
            profile_dir = master_dir
        else:
            profile_dir = get_profiles_dir() / session_name
            if from_master:
                if not self.dry_run:
                    self._harvest_live_cookies_to_vault(master_dir)
                seed_master_from_profiles(get_profiles_dir(), master_dir, exclude_name=session_name)
                clone_master_profile(master_dir, profile_dir)
            else:
                profile_dir.mkdir(parents=True, exist_ok=True)

        pids: dict[str, int] = {}
        dbus_address: str | None = None
        active_app: str | None = None

        if not self.dry_run:
            pids, dbus_address = display_mgr.start_virtual_desktop(
                session_name=session_name,
                display_num=display_num,
                width=eff_width,
                height=eff_height,
                vnc_port=vnc_port,
                novnc_port=novnc_port,
                profile_dir=str(profile_dir),
                cdp_port=cdp_port,
                lite=use_lite,
            )
            if app:
                app_pid, app_label = display_mgr.launch_app(
                    session_name=session_name,
                    display=display,
                    dbus_address=dbus_address,
                    app=app,
                )
                pids["app"] = app_pid
                active_app = app_label
            elif wants_browser:
                try:
                    pids["browser"] = display_mgr.launch_browser(
                        session_name=session_name,
                        display=display,
                        dbus_address=dbus_address,
                        profile_dir=str(profile_dir),
                        cdp_port=cdp_port,
                        width=eff_width,
                        height=eff_height,
                        url=url,
                        engine=resolved_browser,
                        lite=use_lite,
                    )
                    active_app = url or resolved_browser
                except Exception:
                    active_app = "desktop"

        now = time.time()
        lease = (
            LeaseInfo(
                agent_id=agent_id.strip(),
                lease_id=uuid.uuid4().hex[:12],
                claimed_at=now,
                expires_at=now + ttl_seconds,
                last_action="spawn",
                last_activity_at=now,
            )
            if agent_id and agent_id.strip()
            else None
        )

        session = GuiSession(
            name=session_name,
            display=display,
            display_num=display_num,
            width=eff_width,
            height=eff_height,
            vnc_port=vnc_port,
            novnc_port=novnc_port,
            cdp_port=cdp_port,
            is_master=is_master,
            profile_dir=str(profile_dir),
            dbus_address=dbus_address,
            pids=pids,
            status="busy" if lease else "free",
            lease=lease,
            active_app=active_app,
            lite=use_lite,
            browser_engine=resolved_browser,
        )
        self.store.save(session)
        self.events.publish("session_spawned", {"session": session.to_public_dict()})
        if not self.dry_run and from_master and wants_browser and session.os_platform == "linux":
            self._schedule_cdp_cookie_seed(session.cdp_url, master_dir / SHARED_COOKIES_FILENAME)
        return session

    def _harvest_live_cookies_to_vault(self, master_dir: Path, *, source_name: str | None = None) -> list[dict[str, Any]]:
        vault = master_dir / SHARED_COOKIES_FILENAME
        collected: list[dict[str, Any]] = []
        for sess in self.store.list_sessions():
            if sess.os_platform != "linux" or not sess.cdp_url:
                continue
            if source_name and sess.name != source_name:
                continue
            try:
                collected.extend(export_cdp_cookies(sess.cdp_url))
            except Exception:
                continue
        if collected:
            return merge_shared_cookies_vault(vault, collected)
        return load_shared_cookies_vault(vault)

    def _broadcast_cookies_to_running(self, cookies: list[dict[str, Any]], *, exclude_name: str | None = None) -> int:
        if not cookies:
            return 0
        pushed_sessions = 0
        for sess in self.store.list_sessions():
            if sess.os_platform != "linux" or not sess.cdp_url:
                continue
            if exclude_name and sess.name == exclude_name:
                continue
            try:
                if import_cdp_cookies(sess.cdp_url, cookies) > 0:
                    pushed_sessions += 1
            except Exception:
                continue
        return pushed_sessions

    def _schedule_cdp_cookie_seed(self, cdp_url: str, vault_path: Path) -> None:
        cookies = load_shared_cookies_vault(vault_path)
        if not cookies or not cdp_url:
            return

        def _worker() -> None:
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if import_cdp_cookies(cdp_url, cookies) > 0:
                    return
                time.sleep(0.25)

        threading.Thread(target=_worker, daemon=True).start()

    def stop(self, name: str, *, agent_id: str | None = None, force: bool = False) -> dict[str, Any]:
        session = self.store.get(name)
        if not force and session.lease is not None and agent_id and session.lease.agent_id != agent_id:
            from .store import LeaseConflictError

            raise LeaseConflictError(name, session.lease.agent_id, agent_id)
        master_dir = get_master_profile_dir()
        if not self.dry_run and session.os_platform == "linux":
            try:
                merged = self._harvest_live_cookies_to_vault(master_dir, source_name=name)
                self._broadcast_cookies_to_running(merged, exclude_name=name)
            except Exception:
                pass
            cua_bridge.close_cua_session(session.display)
            display_mgr.stop_virtual_desktop(session.pids, session.display_num)
            if not session.is_master and session.profile_dir:
                try:
                    sync_profile_to_master(Path(session.profile_dir), master_dir)
                except Exception:
                    pass
        self.store.delete(name)
        self.events.publish("session_stopped", {"name": name})
        return {"stopped": name, "display": session.display}

    def claim(self, name: str, agent_id: str, ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS) -> GuiSession:
        session = self.store.claim(name, agent_id, ttl_seconds=ttl_seconds)
        self.events.publish("session_updated", {"session": session.to_public_dict()})
        return session

    def release(self, name: str, agent_id: str | None = None, *, force: bool = False) -> GuiSession:
        session = self.store.release(name, agent_id=agent_id, force=force)
        self.events.publish("session_updated", {"session": session.to_public_dict()})
        return session

    def need_human(
        self,
        name: str,
        reason: str,
        *,
        agent_id: str | None = None,
        app_or_url: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.set_needs_human(name, reason=reason, agent_id=agent_id, app_or_url=app_or_url)
        self.events.publish(
            "needs_human",
            {
                "name": name,
                "reason": reason,
                "session": session.to_public_dict(),
            },
        )
        return {
            "status": "needs_human",
            "name": session.name,
            "reason": reason,
            "novnc_url": session.novnc_url,
            "dashboard_url": "http://127.0.0.1:7800",
            "terminal_cmd": f"agui attach {session.name}",
            "resume_cmd": f"agui resume {session.name}",
            "message_for_user": (
                f"Action needed in mini-GUI '{session.name}': {reason}\n"
                f"Open in browser: {session.novnc_url} (or dashboard http://127.0.0.1:7800)\n"
                f"Or attach in terminal: agui attach {session.name}\n"
                f"When finished, click 'hand back' in the web view or run: agui resume {session.name}"
            ),
        }

    def resume_human(self, name: str) -> GuiSession:
        session = self.store.resolve_human(name)
        if not self.dry_run and session.os_platform == "linux":
            try:
                self.sync_to_master(name)
            except Exception:
                pass
        self.events.publish("human_resumed", {"name": name, "session": session.to_public_dict()})
        return session

    def sync_to_master(self, name: str) -> dict[str, Any]:
        session = self.store.get(name)
        master_dir = get_master_profile_dir()
        res: dict[str, Any] = {"synced_items": 0, "merged_cookies": 0}
        if not session.is_master and session.profile_dir and Path(session.profile_dir).exists():
            res = sync_profile_to_master(Path(session.profile_dir), master_dir)
        live_pushed = 0
        live_cookies = 0
        if not self.dry_run and session.os_platform == "linux":
            merged = self._harvest_live_cookies_to_vault(master_dir, source_name=name)
            live_cookies = len(merged)
            live_pushed = self._broadcast_cookies_to_running(merged, exclude_name=name)
        self.events.publish("profile_synced", {"from": name, **res, "live_pushed": live_pushed})
        return {
            "from": name,
            "master": str(master_dir),
            "live_cookies": live_cookies,
            "live_pushed_sessions": live_pushed,
            **res,
        }

    # ---- Cursor telemetry & live UI feedback helpers ----

    def _emit_cursor(
        self,
        name: str,
        x: int,
        y: int,
        event: str,
        *,
        label: str | None = None,
        key: str | None = None,
        direction: str | None = None,
        source: str = "cua",
    ) -> None:
        is_click = event in ("click", "right_click", "double_click")
        cursor = self.store.update_cursor(name, x, y, event, increment_click=is_click)
        if cursor:
            payload: dict[str, Any] = {
                "name": name,
                "x": cursor.x,
                "y": cursor.y,
                "event": cursor.last_event,
                "click_seq": cursor.click_seq,
                "source": source,
            }
            if label:
                payload["label"] = label
            if key:
                payload["key"] = key
            if direction:
                payload["direction"] = direction
            self.events.publish("cursor", payload)

    def sleep_idle_sessions(self, idle_seconds: float = 600.0) -> list[str]:
        """Auto-sleep inactive Linux WSL sessions to reclaim RAM after syncing logins to master."""
        if self.dry_run or idle_seconds <= 0:
            return []
        now = time.time()
        slept: list[str] = []
        for sess in self.store.list_sessions():
            if sess.os_platform != "linux" or sess.status == "needs_human":
                continue
            last_active = max(
                sess.created_at,
                sess.last_activity_at,
                sess.cursor.updated_at if sess.cursor else 0.0,
                sess.lease.last_activity_at if sess.lease else 0.0,
            )
            if (now - last_active) < idle_seconds:
                continue
            try:
                self.stop(sess.name, force=True)
                self.events.publish(
                    "session_slept",
                    {"name": sess.name, "idle_seconds": round(now - last_active, 1)},
                )
                slept.append(sess.name)
            except Exception:
                continue
        return slept

    def browser_upload(
        self,
        name: str,
        file_path: str,
        *,
        selector: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Attach a local Linux or Windows host file directly to a page's file input via CDP."""
        session = self.store.assert_and_touch_lease(name, agent_id, f"browser_upload({Path(file_path).name})")
        if self.dry_run:
            return {"ok": True, "name": name, "file": file_path, "selector": selector or "input[type='file']"}
        res = upload_file_cdp(session.cdp_url, file_path, selector=selector)
        if res.get("ok"):
            self._emit_cursor(
                name,
                session.width // 2,
                session.height // 2,
                "upload",
                label=f"Uploaded {Path(str(res['file'])).name}",
                source="openbua",
            )
        return {"name": name, **res}

    @staticmethod
    def _is_browser_window(active: dict[str, Any] | None) -> bool:
        if not active:
            return False
        title = str(active.get("title") or "").lower()
        return "google chrome" in title or "chromium" in title

    def _collect_visual_feedback(self, session: GuiSession) -> dict[str, Any]:
        """Collect concise post-action window state: semantic_v2 DOM for Chrome, AT-SPI tree for native apps."""
        if self.dry_run:
            return {}
        active = cua_bridge.get_active_window(session.display)
        feedback: dict[str, Any] = {}
        if active:
            feedback["active_window"] = active

        if self._is_browser_window(active):
            try:
                snap = cua_bridge.cua_browser_state(
                    session.display,
                    session.dbus_address,
                    session_name=session.name,
                    max_refs=35,
                )
                if snap.get("page"):
                    feedback["page"] = snap["page"]
                if snap.get("summary"):
                    feedback["browser_summary"] = snap["summary"]
            except Exception:
                pass
            return feedback

        ui_tree = cua_bridge.inspect_active_ui(
            session.display,
            session.dbus_address,
            pid=active.get("pid") if active else None,
            max_chars=1800,
        )
        if ui_tree:
            feedback["ui_tree"] = ui_tree
        return feedback

    # ---- Exclusive-locked CUA driver operations ----

    def move(self, name: str, x: int, y: int, *, agent_id: str | None = None, smooth: bool = True) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"move({x},{y})")
        if not self.dry_run:
            cua_bridge.move_mouse(
                session.display,
                x,
                y,
                smooth=smooth,
                on_step=lambda cx, cy, ev: self._emit_cursor(name, cx, cy, ev),
            )
        else:
            self._emit_cursor(name, x, y, "move")
        return {"ok": True, "name": name, "x": x, "y": y}

    def click(
        self,
        name: str,
        x: int | None = None,
        y: int | None = None,
        *,
        button: str = "left",
        clicks: int = 1,
        element_token: str | None = None,
        pid: int | None = None,
        agent_id: str | None = None,
        smooth: bool = True,
    ) -> dict[str, Any]:
        action_desc = f"click({element_token})" if element_token else f"click({x},{y})"
        session = self.store.assert_and_touch_lease(name, agent_id, action_desc)
        ev_name = "right_click" if button == "right" else ("double_click" if clicks >= 2 else "click")

        if element_token:
            if self.dry_run:
                cx, cy = session.width // 2, session.height // 2
                self._emit_cursor(name, cx, cy, ev_name, label=f"Click {element_token}")
                return {
                    "ok": True,
                    "name": name,
                    "element_token": element_token,
                    "button": button,
                    "clicks": clicks,
                    "event": ev_name,
                }
            res = cua_bridge.cua_click_element(
                session.display,
                session.dbus_address,
                element_token,
                pid=pid,
                button=button,
                count=clicks,
                session_name=session.name,
            )
            active = cua_bridge.get_active_window(session.display)
            cx = int(res.get("x") or (active.get("center_x") if active else session.width // 2))
            cy = int(res.get("y") or (active.get("center_y") if active else session.height // 2))
            self._emit_cursor(name, cx, cy, ev_name, label=f"Click {element_token}")
            time.sleep(0.14)
            return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

        if x is None or y is None:
            raise ValueError("Provide either (x, y) coordinates or an element_token.")

        if not self.dry_run:
            if self._is_macos(session):
                self._emit_cursor(name, x, y, ev_name, label=f"Click ({x}, {y})")
                res = macos_bridge.macos_click(session, x, y, button=button, clicks=clicks)
                active = macos_bridge.macos_get_active_window(session)
                return {"ok": bool(res.get("ok")), "name": name, **res, **({"active_window": active} if active else {})}
            res = cua_bridge.click(
                session.display,
                x,
                y,
                button=button,
                clicks=clicks,
                smooth=smooth,
                on_step=lambda cx, cy, ev: self._emit_cursor(
                    name,
                    cx,
                    cy,
                    ev,
                    label=f"Click ({cx}, {cy})" if ev == "click" else None,
                ),
            )
            time.sleep(0.14)
        else:
            self._emit_cursor(name, x, y, ev_name, label=f"Click ({x}, {y})")
            res = {"x": x, "y": y, "button": button, "clicks": clicks, "event": ev_name}
        return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

    def set_value(
        self,
        name: str,
        element_token: str,
        value: str,
        *,
        pid: int | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"set_value({element_token})")
        preview = value.strip().replace("\n", " ")[:24]
        if self.dry_run:
            self._emit_cursor(name, session.width // 2, session.height // 2, "fill", label=f'Fill "{preview}"')
            return {"ok": True, "name": name, "element_token": element_token, "value": value}
        active = cua_bridge.get_active_window(session.display)
        cx = int(active.get("center_x") if active else session.width // 2)
        cy = int(active.get("center_y") if active else session.height // 2)
        self._emit_cursor(name, cx, cy, "fill", label=f'Fill "{preview}"')
        res = cua_bridge.cua_set_value(
            session.display,
            session.dbus_address,
            element_token,
            value,
            pid=pid,
            session_name=session.name,
        )
        time.sleep(0.12)
        return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

    def run_steps(
        self,
        name: str,
        steps: list[dict[str, Any]],
        *,
        observe: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"run_steps({len(steps)})")
        if self.dry_run:
            self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label=f"Run {len(steps)} steps")
            return {"ok": True, "name": name, "steps": len(steps), "dry_run": True}
        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label=f"Run {len(steps)} steps")
        res = cua_bridge.cua_run_steps(
            session.display,
            session.dbus_address,
            steps,
            observe=observe,
            session_name=session.name,
        )
        return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

    def verify_state(
        self,
        name: str,
        expect: list[dict[str, Any]],
        *,
        pid: int | None = None,
        window_id: int | None = None,
    ) -> dict[str, Any]:
        session = self.store.get(name)
        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label="Verifying UI")
        if self.dry_run:
            return {"ok": True, "name": name, "passed": True, "expect": expect, "dry_run": True}
        res = cua_bridge.cua_verify_state(
            session.display,
            session.dbus_address,
            expect,
            pid=pid,
            window_id=window_id,
            session_name=session.name,
        )
        return {"ok": True, "name": name, **res}

    def zoom_region(
        self,
        name: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        pid: int | None = None,
        window_id: int | None = None,
    ) -> bytes:
        session = self.store.get(name)
        cx = int(round((x1 + x2) / 2))
        cy = int(round((y1 + y2) / 2))
        self._emit_cursor(name, cx, cy, "inspect", label="Zooming region")
        return cua_bridge.cua_zoom_bytes(
            session.display,
            session.dbus_address,
            x1,
            y1,
            x2,
            y2,
            pid=pid,
            window_id=window_id,
            session_name=session.name,
        )

    def parse_screen(self, name: str) -> dict[str, Any]:
        session = self.store.get(name)
        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label="Parsing screen")
        if self.dry_run:
            return {"ok": True, "name": name, "capture_id": "c_dry_run", "detail": "dry_run", "dry_run": True}
        res = cua_bridge.cua_parse_visual_regions(
            session.display,
            session.dbus_address,
            session_name=session.name,
        )
        return {"ok": True, "name": name, **res}

    def browser_state(
        self,
        name: str,
        *,
        query: str | None = None,
        max_refs: int = 60,
    ) -> dict[str, Any]:
        session = self.store.get(name)
        self._emit_cursor(name, session.width // 2, 48, "inspect", label="Inspecting browser DOM")
        if self.dry_run:
            return {
                "ok": True,
                "name": name,
                "page": {"title": "Dry Run", "url": "about:blank"},
                "summary": "page: Dry Run | about:blank",
                "refs_count": 0,
                "content_refs_count": 0,
                "dry_run": True,
            }
        res = cua_bridge.cua_browser_state(
            session.display,
            session.dbus_address,
            session_name=session.name,
            query=query,
            max_refs=max_refs,
        )
        return {"ok": True, "name": name, **res}

    def browser_click(
        self,
        name: str,
        ref: str,
        *,
        agent_id: str | None = None,
        input_route: str = "trusted",
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"browser_click({ref})")
        if self.dry_run:
            self._emit_cursor(name, session.width // 2, session.height // 2, "click", label=f"Click {ref}")
            return {"ok": True, "name": name, "ref": ref, "dry_run": True}
        before = cua_bridge.get_mouse_location(session.display) if input_route == "trusted" else None
        res = cua_bridge.cua_browser_click(
            session.display,
            session.dbus_address,
            ref,
            input_route=input_route,
            session_name=session.name,
        )
        # DOM dispatch does not move X11. Never manufacture a center click.
        if res.get("ok") and before is not None:
            point = cua_bridge.get_mouse_location(session.display)
            if point != before and point != (0, 0):
                self._emit_cursor(name, *point, "click", label=f"Browser click {ref}")
        if res.get("ok"):
            time.sleep(0.025)
        try:
            snap = cua_bridge.cua_browser_state(
                session.display,
                session.dbus_address,
                session_name=session.name,
                max_refs=45,
            )
            res["page"] = snap.get("page")
            res["summary"] = snap.get("summary")
        except Exception:
            pass
        return {"ok": True, "name": name, **res}

    def browser_type(
        self,
        name: str,
        ref: str,
        text: str,
        *,
        replace: bool = False,
        enter: bool = False,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"browser_type({ref})")
        preview = text.strip().replace("\n", " ")[:24]
        if self.dry_run:
            self._emit_cursor(name, session.width // 2, session.height // 2, "type", label=f'Type "{preview}"')
            return {"ok": True, "name": name, "ref": ref, "typed_chars": len(text), "enter": enter, "dry_run": True}
        self._emit_cursor(name, session.width // 2, session.height // 2, "type", label=f'Type "{preview}"')
        res = cua_bridge.cua_browser_type(
            session.display,
            session.dbus_address,
            ref,
            text,
            replace=replace,
            enter=enter,
            session_name=session.name,
        )
        if enter:
            self._emit_cursor(name, session.width // 2, session.height // 2, "key", key="Return", label="Return")
        time.sleep(0.04)
        try:
            snap = cua_bridge.cua_browser_state(
                session.display,
                session.dbus_address,
                session_name=session.name,
                max_refs=45,
            )
            res["page"] = snap.get("page")
            res["summary"] = snap.get("summary")
        except Exception:
            pass
        return {"ok": True, "name": name, **res}

    def browser_navigate(
        self,
        name: str,
        url: str,
        *,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"browser_navigate({url[:40]})")
        if self.dry_run:
            self._emit_cursor(name, session.width // 2, 36, "navigate", label=f"Navigate {url[:32]}")
            return {"ok": True, "name": name, "url": url, "dry_run": True}
        self._emit_cursor(name, session.width // 2, 36, "navigate", label=f"Navigate {url[:32]}")
        res = cua_bridge.cua_browser_navigate(
            session.display,
            session.dbus_address,
            url,
            session_name=session.name,
        )
        self.store.update_active_app(name, url)
        self.events.publish("session_updated", {"session": self.store.get(name).to_public_dict()})
        time.sleep(0.15)
        try:
            snap = cua_bridge.cua_browser_state(
                session.display,
                session.dbus_address,
                session_name=session.name,
                max_refs=45,
            )
            res["page"] = snap.get("page")
            res["summary"] = snap.get("summary")
        except Exception:
            pass
        return {"ok": True, "name": name, **res}

    def openbua_command(
        self,
        name: str,
        payload: dict[str, Any],
        *,
        agent_id: str | None = None,
        timeout: float = 47.0,
    ) -> dict[str, Any]:
        """Forward an OpenBUA command directly to the session's local HTTP relay without spawning Node."""
        self.store.assert_and_touch_lease(name, agent_id, f"openbua({payload.get('op', 'tool')})")
        if not re.match(r"^(?:buabot|macos|agui)-[a-z0-9-]+$", name):
            raise ValueError("Invalid desktop session name for OpenBUA.")
        if self.dry_run:
            return {"ok": True, "value": {"dry_run": True, "op": payload.get("op")}}

        cfg_path = Path.home() / ".agent-gui-terminal" / "openbua" / "sessions" / name / "desktop.json"
        deadline = time.monotonic() + 6.5
        problem = (
            "The desktop is running, but its browser was launched without OpenBUA. "
            "Restart the desktop with the updated launcher."
        )
        conn: tuple[int, str] | None = None
        while time.monotonic() < deadline:
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                port = int(raw.get("port") or 0)
                token = str(raw.get("token") or "")
                if raw.get("scope") != name or port <= 0 or not token:
                    raise ValueError("invalid desktop.json")
                problem = "The desktop is running, but the OpenBUA browser has stopped. Restart the mini-desktop."
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/health",
                    headers={"Authorization": f"Bearer {token}"},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=1.0) as resp:
                    if resp.status == 200:
                        health = json.loads(resp.read().decode("utf-8", errors="replace"))
                        if health.get("extensionConnected"):
                            conn = (port, token)
                            break
                        problem = (
                            "Chrome is running, but the pinned OpenBUA tab is disconnected. "
                            "Reopen that tab or restart the mini-desktop."
                        )
            except Exception:
                pass
            time.sleep(0.05)

        if conn is None:
            return {"error": problem}

        port, token = conn
        tool_name = str((payload.get("args") or {}).get("name") or payload.get("op") or "browser")
        tool_params = (payload.get("args") or {}).get("params") if isinstance(payload.get("args"), dict) else {}
        if not isinstance(tool_params, dict):
            tool_params = {}
        hud_label = None
        if tool_name == "click_element":
            target_desc = tool_params.get("text") or tool_params.get("refId") or "element"
            hud_label = f"Click {str(target_desc)[:36]}"
        elif tool_name == "fill_form_fields":
            hud_label = "Fill form field"
        elif tool_name == "scroll_page":
            hud_label = f"Scroll {tool_params.get('direction') or 'down'}"
        elif tool_name in ("navigate_browser_tab", "open_new_tab"):
            hud_label = f"Open {str(tool_params.get('url') or 'tab')[:42]}"
        elif tool_name == "run_steps":
            steps = tool_params.get("steps")
            hud_label = f"Run {len(steps) if isinstance(steps, list) else ''} steps".strip()
        if hud_label:
            self._emit_cursor(name, 0, 0, "inspect", label=hud_label, source="openbua")

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/command",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=max(2.0, min(float(timeout), 55.0))) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(data, dict):
                    return data
                return {"value": data}
        except urllib.error.HTTPError as exc:
            try:
                err_data = json.loads(exc.read().decode("utf-8", errors="replace"))
                if isinstance(err_data, dict) and err_data.get("error"):
                    return err_data
            except Exception:
                pass
            return {"error": f"OpenBUA rejected the browser command (HTTP {exc.code})."}
        except Exception:
            return {"error": "OpenBUA lost the connection. Check the page before repeating the action."}

    def drag(
        self,
        name: str,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        *,
        button: str = "left",
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(
            name, agent_id, f"drag({from_x},{from_y}->{to_x},{to_y})"
        )
        if not self.dry_run:
            res = cua_bridge.drag(
                session.display,
                from_x,
                from_y,
                to_x,
                to_y,
                button=button,
                on_step=lambda cx, cy, ev: self._emit_cursor(name, cx, cy, ev, label="Drag"),
            )
        else:
            self._emit_cursor(name, to_x, to_y, "drag", label="Drag")
            res = {"from": [from_x, from_y], "to": [to_x, to_y], "button": button}
        return {"ok": True, "name": name, **res}

    def scroll(
        self,
        name: str,
        delta_y: int,
        *,
        x: int | None = None,
        y: int | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"scroll({delta_y})")
        direction = "up" if delta_y > 0 else "down"
        if not self.dry_run:
            if self._is_macos(session):
                self._emit_cursor(
                    name,
                    x or session.width // 2,
                    y or session.height // 2,
                    f"scroll_{direction}",
                    direction=direction,
                    label=f"Scroll {direction}",
                )
                res = macos_bridge.macos_scroll(session, delta_y, x=x, y=y)
                active = macos_bridge.macos_get_active_window(session)
                return {"ok": bool(res.get("ok")), "name": name, **res, **({"active_window": active} if active else {})}
            res = cua_bridge.scroll(
                session.display,
                delta_y,
                x=x,
                y=y,
                on_step=lambda cx, cy, _ev: self._emit_cursor(
                    name,
                    cx,
                    cy,
                    f"scroll_{direction}",
                    direction=direction,
                    label=f"Scroll {direction}",
                ),
            )
            time.sleep(0.045)
        else:
            self._emit_cursor(
                name,
                x or session.width // 2,
                y or session.height // 2,
                f"scroll_{direction}",
                direction=direction,
                label=f"Scroll {direction}",
            )
            res = {"x": x or 0, "y": y or 0, "delta_y": delta_y}
        return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

    def type_text(
        self,
        name: str,
        text: str,
        *,
        delay_ms: int = 28,
        enter: bool = False,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"type({len(text)} chars)")
        preview = text.strip().replace("\n", " ")[:24]
        if not self.dry_run:
            if self._is_macos(session):
                self._emit_cursor(name, session.width // 2, session.height // 2, "type", label=f'Type "{preview}"')
                res = macos_bridge.macos_type(session, text, enter=enter)
                if enter:
                    self._emit_cursor(name, session.width // 2, session.height // 2, "key", key="Return", label="Return")
                active = macos_bridge.macos_get_active_window(session)
                return {"ok": bool(res.get("ok")), "name": name, **res, **({"active_window": active} if active else {})}
            active = cua_bridge.get_active_window(session.display)
            if active and active.get("window_id"):
                cua_bridge.focus_window(session.display, str(active["window_id"]))
                cx = int(active.get("center_x") or session.width // 2)
                cy = int(active.get("center_y") or session.height // 2)
            else:
                cx, cy = cua_bridge.get_mouse_location(session.display)
            self._emit_cursor(name, cx, cy, "type", label=f'Type "{preview}"')
            win_title = (active.get("title") or "").lower() if active else ""
            # galculator flashes each GTK toggle button for ~200ms and ignores same-key presses during the flash.
            min_repeat_ms = 240 if "galculator" in win_title else 0
            res = cua_bridge.type_text(
                session.display,
                text,
                delay_ms=max(18, delay_ms),
                enter=enter,
                min_repeat_ms=min_repeat_ms,
            )
            if enter:
                self._emit_cursor(name, cx, cy, "key", key="Return", label="Return")
            time.sleep(0.18)
        else:
            self._emit_cursor(name, session.width // 2, session.height // 2, "type", label=f'Type "{preview}"')
            res = {"typed_chars": len(text), "enter": enter}
        return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

    def press_key(self, name: str, keys: str, *, agent_id: str | None = None) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"key({keys})")
        if not self.dry_run:
            if self._is_macos(session):
                self._emit_cursor(name, session.width // 2, session.height // 2, "key", key=keys, label=keys)
                res = macos_bridge.macos_press_key(session, keys)
                active = macos_bridge.macos_get_active_window(session)
                return {"ok": bool(res.get("ok")), "name": name, **res, **({"active_window": active} if active else {})}
            active = cua_bridge.get_active_window(session.display)
            if active and active.get("window_id"):
                cx = int(active.get("center_x") or session.width // 2)
                cy = int(active.get("center_y") or session.height // 2)
            else:
                cx, cy = cua_bridge.get_mouse_location(session.display)
            self._emit_cursor(name, cx, cy, "key", key=keys, label=keys)
            res = cua_bridge.press_key(session.display, keys)
            time.sleep(0.15)
        else:
            self._emit_cursor(name, session.width // 2, session.height // 2, "key", key=keys, label=keys)
            res = {"keys": keys}
        return {"ok": True, "name": name, **res, **self._collect_visual_feedback(session)}

    def open_in_gui(
        self,
        name: str,
        *,
        url: str | None = None,
        browser: str | None = None,
        app: str | None = None,
        command: str | None = None,
        cwd: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        label = url or app or command or "open"
        session = self.store.assert_and_touch_lease(name, agent_id, f"open({label})")
        if self.dry_run:
            self.store.update_active_app(name, label)
            return {"ok": True, "name": name, "opened": label}

        if self._is_macos(session):
            self._emit_cursor(name, session.width // 2, 36 if url else session.height // 2, "navigate" if url else "inspect", label=f"Open {label[:28]}")
            res = macos_bridge.macos_open(session, url=url, app=app, command=command)
            self.store.update_active_app(name, label)
            self.events.publish("session_updated", {"session": self.store.get(name).to_public_dict()})
            active = macos_bridge.macos_get_active_window(session)
            return {"ok": bool(res.get("ok")), "name": name, **res, **({"active_window": active} if active else {})}

        before_ids = {w["window_id"] for w in cua_bridge.list_windows(session.display)}

        if url:
            self._emit_cursor(name, session.width // 2, 36, "navigate", label=f"Open {url[:32]}")
            engine = browser or session.browser_engine or ("chrome-lite" if session.lite else "chrome")
            if engine in ("auto", "none"):
                engine = "chrome-lite" if session.lite else "chrome"

            if engine in ("chrome", "chrome-lite") and display_mgr._port_open("127.0.0.1", session.cdp_port):
                try:
                    cua_bridge.cua_browser_navigate(
                        session.display,
                        session.dbus_address,
                        url,
                        session_name=session.name,
                    )
                    for w in reversed(cua_bridge.list_windows(session.display)):
                        if self._is_browser_window(w):
                            cua_bridge.focus_window(session.display, str(w["window_id"]))
                            break
                    self.store.update_active_app(name, url)
                    self.events.publish("session_updated", {"session": self.store.get(name).to_public_dict()})
                    time.sleep(0.35)
                    return {
                        "ok": True,
                        "name": name,
                        "opened": url,
                        "browser": engine,
                        "reused_browser": True,
                        **self._collect_visual_feedback(session),
                    }
                except Exception:
                    pass

            pid = display_mgr.launch_browser(
                session_name=session.name,
                display=session.display,
                dbus_address=session.dbus_address,
                profile_dir=session.profile_dir,
                cdp_port=session.cdp_port,
                width=session.width,
                height=session.height,
                url=url,
                engine=engine,
                lite=session.lite,
            )
            self.store.update_active_app(name, url)
            win = cua_bridge.wait_for_new_window(session.display, before_ids, timeout_s=3.0)
            if engine in ("chrome", "chrome-lite"):
                display_mgr._wait_for_port("127.0.0.1", session.cdp_port, timeout=2.5)
            if win:
                cua_bridge.move_mouse(
                    session.display,
                    int(win["center_x"]),
                    int(win["center_y"]),
                    smooth=True,
                    on_step=lambda cx, cy, ev: self._emit_cursor(name, cx, cy, ev, label=f"Focused {win['title'][:24]}"),
                )
            self.events.publish("session_updated", {"session": self.store.get(name).to_public_dict()})
            return {
                "ok": True,
                "name": name,
                "opened": url,
                "browser": engine,
                "pid": pid,
                **self._collect_visual_feedback(session),
            }

        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label=f"Opening {app or command}")
        pid, app_label = display_mgr.launch_app(
            session_name=session.name,
            display=session.display,
            dbus_address=session.dbus_address,
            app=app,
            command=command,
            cwd=cwd,
        )
        session.pids[f"app_{app_label}_{pid}"] = pid
        session.active_app = app_label
        self.store.save(session)
        win = cua_bridge.wait_for_new_window(session.display, before_ids, timeout_s=3.5)
        if win:
            cua_bridge.move_mouse(
                session.display,
                int(win["center_x"]),
                int(win["center_y"]),
                smooth=True,
                on_step=lambda cx, cy, ev: self._emit_cursor(
                    name,
                    cx,
                    cy,
                    ev,
                    label=f"Opened {win['title'][:24]}",
                ),
            )
        self.events.publish("session_updated", {"session": session.to_public_dict()})
        return {
            "ok": True,
            "name": name,
            "opened": app_label,
            "pid": pid,
            **self._collect_visual_feedback(session),
        }

    def exec_command(
        self,
        name: str,
        command: str,
        *,
        cwd: str | None = None,
        background: bool = False,
        timeout: float = 60.0,
        env: dict[str, str] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        preview = command.strip().replace("\n", " ")[:40]
        session = self.store.assert_and_touch_lease(name, agent_id, f"exec({preview})")
        if self.dry_run:
            if background:
                return {
                    "ok": True,
                    "name": name,
                    "background": True,
                    "pid": 99999,
                    "alive": True,
                    "display": session.display,
                    "cwd": cwd or "/tmp",
                    "log_name": "exec_dry_run",
                    "log_path": "/tmp/exec_dry_run.log",
                    "initial_output": "",
                    "dry_run": True,
                }
            return {
                "ok": True,
                "name": name,
                "background": False,
                "exit_code": 0,
                "timed_out": False,
                "duration_ms": 1,
                "display": session.display,
                "cwd": cwd or "/tmp",
                "stdout": f"dry_run: {command}\n",
                "stderr": "",
                "truncated": False,
                "dry_run": True,
            }

        if self._is_macos(session):
            res = macos_bridge.macos_exec(session, command, timeout=timeout)
            return {"name": name, "background": False, "display": session.display, **res}

        res = display_mgr.exec_in_display(
            session_name=session.name,
            display=session.display,
            dbus_address=session.dbus_address,
            command=command,
            cwd=cwd,
            background=background,
            timeout=timeout,
            env_extra=env,
        )
        if background and res.get("pid"):
            session.pids[f"exec_{res['pid']}"] = int(res["pid"])
            session.active_app = preview
            self.store.save(session)
            self.events.publish("session_updated", {"session": session.to_public_dict()})
        return {"name": name, **res}

    def get_logs(self, name: str, *, proc: str | None = None, lines: int = 80) -> dict[str, Any]:
        session = self.store.get(name)
        if self.dry_run:
            return {"session": session.name, "proc": proc, "available": [], "content": "", "dry_run": True}
        return display_mgr.read_session_logs(session.name, proc=proc, lines=lines)

    def screenshot(
        self,
        name: str,
        *,
        fmt: str = "png",
        max_width: int | None = None,
        quality: int = 75,
    ) -> bytes:
        session = self.store.get(name)
        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label="Screenshot")
        if self._is_macos(session):
            return macos_bridge.macos_screenshot_bytes(
                session,
                fmt=fmt,
                max_width=max_width,
                quality=quality,
            )
        return cua_bridge.screenshot_bytes(
            session.display,
            fmt=fmt,
            max_width=max_width,
            quality=quality,
        )

    def inspect_state(self, name: str) -> dict[str, Any]:
        session = self.store.get(name)
        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label="Inspecting UI")
        if self._is_macos(session):
            active = macos_bridge.macos_get_active_window(session)
            return {"session": session.to_public_dict(), "active_window": active, "os_platform": session.os_platform}
        state = cua_bridge.cua_driver_state(session.display, session.dbus_address)
        return {"session": session.to_public_dict(), **state}

    def list_simulators(self, name: str) -> dict[str, Any]:
        session = self.store.get(name)
        if self.dry_run:
            return {"ok": True, "name": name, "devices": [], "count": 0, "dry_run": True}
        if not self._is_macos(session):
            return {
                "ok": False,
                "name": name,
                "devices": [],
                "error": f"iOS Simulator requires a macOS session (current OS: {session.os_platform}).",
            }
        return {"name": name, **macos_bridge.macos_list_simulators(session)}

    def boot_simulator(self, name: str, device: str, *, open_app: bool = True) -> dict[str, Any]:
        session = self.store.get(name)
        if self.dry_run:
            return {"ok": True, "name": name, "device": device, "udid": device, "dry_run": True}
        if not self._is_macos(session):
            raise RuntimeError(f"iOS Simulator requires a macOS session (current OS: {session.os_platform}).")
        self._emit_cursor(name, session.width // 2, session.height // 2, "inspect", label=f"Boot iOS {device[:20]}")
        return {"name": name, **macos_bridge.macos_boot_simulator(session, device, open_app=open_app)}

    def cua_doctor(self, name: str) -> dict[str, Any]:
        session = self.store.get(name)
        return cua_bridge.cua_driver_doctor(session.display, session.dbus_address)

    def cua_tool(
        self,
        name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"cua:{tool_name}")
        return cua_bridge.call_cua_driver_tool(
            session.display,
            session.dbus_address,
            tool_name,
            arguments=arguments,
        )

    def window_action(
        self,
        name: str,
        action: window_mgr.WindowAction,
        *,
        window_id: str | None = None,
        title: str | None = None,
        gap: int = 10,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.store.assert_and_touch_lease(name, agent_id, f"window:{action}")
        if self.dry_run:
            return {"ok": True, "name": name, "action": action, "dry_run": True}
        res = window_mgr.manage_window(
            session.display,
            action,
            width=session.width,
            height=session.height,
            window_id=window_id,
            title_contains=title,
            gap=gap,
        )
        self.events.publish("session_updated", {"session": self.store.get(name).to_public_dict()})
        return {"name": name, **res}
