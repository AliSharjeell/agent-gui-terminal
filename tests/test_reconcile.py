"""Tests for automatic zombie-session pruning and VNC bridge self-healing."""

from __future__ import annotations

from agent_gui_terminal import display as display_mgr
from agent_gui_terminal.models import GuiSession
from agent_gui_terminal.orchestrator import EventBus, GuiOrchestrator
from agent_gui_terminal.store import GuiNotFoundError, StateStore
import pytest


def _ghost_session(name: str, display_num: int) -> GuiSession:
    return GuiSession(
        name=name,
        display=f":{display_num}",
        display_num=display_num,
        vnc_port=5900 + display_num,
        novnc_port=6080 + (display_num - 100),
        cdp_port=9220 + (display_num - 100),
        profile_dir=f"/tmp/{name}",
        pids={"xvfb": 999999, "x11vnc": 999998, "novnc": 999997},
    )


def test_dead_sessions_are_automatically_pruned(tmp_path, monkeypatch):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_ghost_session("zombie-1", 101))
    store.save(_ghost_session("zombie-2", 102))

    monkeypatch.setattr(display_mgr, "is_display_alive", lambda pids, dnum: False)

    orch = GuiOrchestrator(store=store, events=EventBus(), dry_run=False)
    live = orch.list_sessions()
    assert live == []
    assert not store.exists("zombie-1")
    assert not store.exists("zombie-2")


def test_get_prunes_dead_session_and_raises_not_found(tmp_path, monkeypatch):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_ghost_session("zombie-1", 101))

    monkeypatch.setattr(display_mgr, "is_display_alive", lambda pids, dnum: False)
    orch = GuiOrchestrator(store=store, events=EventBus(), dry_run=False)

    with pytest.raises(GuiNotFoundError):
        orch.get("zombie-1")
    assert not store.exists("zombie-1")


def test_live_session_triggers_vnc_self_heal(tmp_path, monkeypatch):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_ghost_session("alive-1", 101))

    healed_calls: list[str] = []

    def fake_heal(**kwargs):
        healed_calls.append(kwargs["session_name"])
        kwargs["pids"]["novnc"] = 12345
        return True

    monkeypatch.setattr(display_mgr, "is_display_alive", lambda pids, dnum: True)
    monkeypatch.setattr(display_mgr, "ensure_vnc_bridges_alive", fake_heal)

    orch = GuiOrchestrator(store=store, events=EventBus(), dry_run=False)
    live = orch.list_sessions()
    assert len(live) == 1
    assert healed_calls == ["alive-1"]
    assert store.get("alive-1").pids["novnc"] == 12345
