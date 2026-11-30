"""Unit tests for StateStore strict exclusive agent leasing and human-handoff locking."""

from __future__ import annotations

import time
import pytest

from agent_gui_terminal.models import GuiSession
from agent_gui_terminal.store import (
    GuiNotFoundError,
    HumanInterventionRequiredError,
    LeaseConflictError,
    StateStore,
)


def _make_session(name: str = "w1", display_num: int = 101) -> GuiSession:
    return GuiSession(
        name=name,
        display=f":{display_num}",
        display_num=display_num,
        vnc_port=5900 + display_num,
        novnc_port=6080 + (display_num - 100),
        cdp_port=9220 + (display_num - 100),
        profile_dir=f"/tmp/{name}",
    )


def test_exclusive_lease_blocks_second_agent(tmp_path):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_make_session("w1", 101))

    s = store.claim("w1", "codex-1")
    assert s.status == "busy"
    assert s.lease is not None
    assert s.lease.agent_id == "codex-1"

    # A second agent MUST be rejected
    with pytest.raises(LeaseConflictError) as exc_info:
        store.claim("w1", "agy-2")
    assert "codex-1" in str(exc_info.value)

    # A second agent MUST also be rejected on actions
    with pytest.raises(LeaseConflictError):
        store.assert_and_touch_lease("w1", "agy-2", "click(10,10)")

    # Anonymous action on a leased GUI MUST also be rejected
    with pytest.raises(LeaseConflictError):
        store.assert_and_touch_lease("w1", None, "click(10,10)")

    # Owner succeeds and updates last_action
    touched = store.assert_and_touch_lease("w1", "codex-1", "click(10,10)")
    assert touched.lease is not None
    assert touched.lease.last_action == "click(10,10)"


def test_release_and_reclaim_by_another_agent(tmp_path):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_make_session("w1", 101))
    store.claim("w1", "agent-a")

    # Non-owner cannot release without force
    with pytest.raises(LeaseConflictError):
        store.release("w1", "agent-b")

    freed = store.release("w1", "agent-a")
    assert freed.status == "free"
    assert freed.lease is None

    reclaimed = store.claim("w1", "agent-b")
    assert reclaimed.lease is not None
    assert reclaimed.lease.agent_id == "agent-b"


def test_expired_lease_is_automatically_reaped(tmp_path):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_make_session("w1", 101))
    store.claim("w1", "agent-old", ttl_seconds=1)

    # Backdate expiration directly
    s = store.get("w1")
    assert s.lease is not None
    s.lease.expires_at = time.time() - 5
    store.save(s)

    new_s = store.claim("w1", "agent-new")
    assert new_s.lease is not None
    assert new_s.lease.agent_id == "agent-new"


def test_human_intervention_pauses_agent_until_resumed(tmp_path):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    store.save(_make_session("w1", 101))
    store.claim("w1", "codex-1")

    paused = store.set_needs_human("w1", reason="Please log into GitHub", agent_id="codex-1")
    assert paused.status == "needs_human"
    assert paused.human_request is not None
    assert paused.human_request.reason == "Please log into GitHub"

    with pytest.raises(HumanInterventionRequiredError) as exc_info:
        store.assert_and_touch_lease("w1", "codex-1", "click(50,50)")
    assert "GitHub" in str(exc_info.value)

    resumed = store.resolve_human("w1")
    assert resumed.status == "busy"
    assert resumed.human_request is not None
    assert resumed.human_request.resolved is True

    ok = store.assert_and_touch_lease("w1", "codex-1", "click(50,50)")
    assert ok.lease is not None
    assert ok.lease.last_action == "click(50,50)"


def test_active_only_filter_and_display_allocation(tmp_path):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    d_master = store.allocate_display_num(is_master=True)
    assert d_master == 100
    store.save(_make_session("master", 100))

    d1 = store.allocate_display_num()
    assert d1 == 101
    store.save(_make_session("w1", 101))
    store.claim("w1", "agy-1")

    d2 = store.allocate_display_num()
    assert d2 == 102
    store.save(_make_session("w2", 102))

    assert len(store.list_sessions()) == 3
    active = store.list_sessions(active_only=True)
    assert [s.name for s in active] == ["w1"]

    with pytest.raises(GuiNotFoundError):
        store.get("nonexistent")
