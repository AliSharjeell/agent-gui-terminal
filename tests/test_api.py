"""Integration tests for FastAPI daemon endpoints, exclusive leasing, and dark zinc UI."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agent_gui_terminal.orchestrator import EventBus, GuiOrchestrator
from agent_gui_terminal.server import create_app
from agent_gui_terminal.store import StateStore


def _make_client(tmp_path) -> TestClient:
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    orch = GuiOrchestrator(store=store, events=EventBus(), dry_run=True)
    app = create_app(orchestrator=orch)
    return TestClient(app)


def test_health_and_dark_zinc_dashboard(tmp_path):
    client = _make_client(tmp_path)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True

    html = client.get("/")
    assert html.status_code == 200
    assert "#09090b" in html.text
    assert "agent-cursor" in html.text


def test_multi_agent_exclusive_isolation_flow(tmp_path):
    client = _make_client(tmp_path)

    # Agent A spawns its own GUI
    r1 = client.post("/api/guis", json={"name": "work-a", "agent_id": "codex-a"})
    assert r1.status_code == 200
    gui_a = r1.json()["gui"]
    assert gui_a["display"] == ":101"
    assert gui_a["lease"]["agent_id"] == "codex-a"
    assert gui_a["cdp_url"] == "http://127.0.0.1:9221"

    # Agent B tries to click inside Agent A's GUI -> MUST get 409 Conflict
    r_conflict = client.post(
        "/api/guis/work-a/click",
        json={"x": 400, "y": 300, "agent_id": "agy-b"},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["detail"]["error"] == "lease_conflict"
    assert r_conflict.json()["detail"]["owner"] == "codex-a"

    # Agent B spawns its own separate GUI -> succeeds cleanly on :102
    r2 = client.post("/api/guis", json={"name": "work-b", "agent_id": "agy-b"})
    assert r2.status_code == 200
    assert r2.json()["gui"]["display"] == ":102"

    # Active-only listing shows both active GUIs
    active = client.get("/api/guis", params={"active_only": True}).json()["guis"]
    assert {g["name"] for g in active} == {"work-a", "work-b"}

    # Agent A clicks inside its own GUI -> succeeds and updates cursor telemetry
    r_ok = client.post(
        "/api/guis/work-a/click",
        json={"x": 512, "y": 256, "agent_id": "codex-a"},
    )
    assert r_ok.status_code == 200
    updated = client.get("/api/guis/work-a").json()["gui"]
    assert updated["cursor"]["x"] == 512
    assert updated["cursor"]["y"] == 256
    assert updated["cursor"]["click_seq"] == 1


def test_human_handoff_and_resume_flow(tmp_path):
    client = _make_client(tmp_path)
    client.post("/api/guis", json={"name": "login-gui", "agent_id": "codex-1"})

    r_need = client.post(
        "/api/guis/login-gui/need-human",
        json={"agent_id": "codex-1", "reason": "Please log into Gmail"},
    )
    assert r_need.status_code == 200
    body = r_need.json()
    assert body["status"] == "needs_human"
    assert "http://127.0.0.1:6081" in body["novnc_url"]

    # Agent cannot click while waiting for human -> 423 Locked
    r_locked = client.post(
        "/api/guis/login-gui/click",
        json={"x": 100, "y": 100, "agent_id": "codex-1"},
    )
    assert r_locked.status_code == 423

    # Human clicks 'hand back' / resumes
    r_res = client.post("/api/guis/login-gui/resume", json={})
    assert r_res.status_code == 200
    assert r_res.json()["gui"]["status"] == "busy"

    # Now agent can click again
    r_click = client.post(
        "/api/guis/login-gui/click",
        json={"x": 100, "y": 100, "agent_id": "codex-1"},
    )
    assert r_click.status_code == 200
