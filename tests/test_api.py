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
    p = client.get("/api/ping")
    assert p.status_code == 200
    assert p.json()["ok"] is True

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


def test_exec_and_logs_enforce_leasing(tmp_path):
    client = _make_client(tmp_path)
    client.post("/api/guis", json={"name": "app-vm", "agent_id": "codex-dev"})

    # Another agent cannot exec inside app-vm -> 409 Conflict
    r_conflict = client.post(
        "/api/guis/app-vm/exec",
        json={"command": "pytest -q", "agent_id": "other-agent"},
    )
    assert r_conflict.status_code == 409

    # Owner can run sync tests
    r_sync = client.post(
        "/api/guis/app-vm/exec",
        json={"command": "pytest -q", "cwd": "/tmp", "agent_id": "codex-dev"},
    )
    assert r_sync.status_code == 200
    body = r_sync.json()
    assert body["ok"] is True
    assert body["background"] is False
    assert body["exit_code"] == 0
    assert "pytest -q" in body["stdout"]

    # Owner can start background app / dev server
    r_bg = client.post(
        "/api/guis/app-vm/exec",
        json={"command": "npm run dev", "background": True, "agent_id": "codex-dev"},
    )
    assert r_bg.status_code == 200
    assert r_bg.json()["background"] is True
    assert r_bg.json()["alive"] is True

    # Logs endpoint returns cleanly
    r_logs = client.get("/api/guis/app-vm/logs")
    assert r_logs.status_code == 200
    assert r_logs.json()["session"] == "app-vm"


def test_realtime_cursor_events_for_click_scroll_type_and_key(tmp_path):
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    bus = EventBus()
    queue = bus.subscribe()
    orch = GuiOrchestrator(store=store, events=bus, dry_run=True)
    client = TestClient(create_app(orchestrator=orch))

    client.post("/api/guis", json={"name": "live-gui", "agent_id": "bot-1"})
    assert client.post("/api/guis/live-gui/click", json={"x": 300, "y": 240, "agent_id": "bot-1"}).status_code == 200
    assert client.post("/api/guis/live-gui/scroll", json={"delta_y": -4, "agent_id": "bot-1"}).status_code == 200
    assert client.post("/api/guis/live-gui/type", json={"text": "2+5*10", "enter": True, "agent_id": "bot-1"}).status_code == 200
    assert client.post("/api/guis/live-gui/key", json={"keys": "Return", "agent_id": "bot-1"}).status_code == 200

    cursor_events = []
    while not queue.empty():
        ev = queue.get_nowait()
        if ev.get("type") == "cursor":
            cursor_events.append(ev)

    kinds = [ev["event"] for ev in cursor_events]
    assert "click" in kinds
    assert "scroll_down" in kinds
    assert "type" in kinds
    assert "key" in kinds
    key_ev = next(ev for ev in cursor_events if ev["event"] == "key")
    assert key_ev["key"] == "Return"
    scroll_ev = next(ev for ev in cursor_events if ev["event"] == "scroll_down")
    assert scroll_ev["direction"] == "down"


def test_grounded_trycua_element_and_browser_endpoints(tmp_path):
    client = _make_client(tmp_path)
    assert client.post("/api/guis", json={"name": "cua-gui", "agent_id": "bot-1"}).status_code == 200

    r_el = client.post(
        "/api/guis/cua-gui/click",
        json={"element_token": "s00000001:14", "agent_id": "bot-1"},
    )
    assert r_el.status_code == 200
    assert r_el.json()["element_token"] == "s00000001:14"

    r_val = client.post(
        "/api/guis/cua-gui/set-value",
        json={"element_token": "s00000001:11", "value": "2+5*10", "agent_id": "bot-1"},
    )
    assert r_val.status_code == 200
    assert r_val.json()["value"] == "2+5*10"

    r_steps = client.post(
        "/api/guis/cua-gui/steps",
        json={"steps": [{"tool": "click", "arguments": {"element_token": "s00000001:14"}}], "agent_id": "bot-1"},
    )
    assert r_steps.status_code == 200
    assert r_steps.json()["steps"] == 1

    r_ver = client.post(
        "/api/guis/cua-gui/verify",
        json={"expect": [{"element": {"exists": True, "selector": {"label_contains": "52"}}}]},
    )
    assert r_ver.status_code == 200
    assert r_ver.json()["passed"] is True

    r_parse = client.get("/api/guis/cua-gui/parse")
    assert r_parse.status_code == 200
    assert r_parse.json()["ok"] is True

    r_bs = client.get("/api/guis/cua-gui/browser/state")
    assert r_bs.status_code == 200
    assert "page:" in r_bs.json()["summary"]

    r_bc = client.post("/api/guis/cua-gui/browser/click", json={"ref": "p1:14", "agent_id": "bot-1"})
    assert r_bc.status_code == 200
    assert r_bc.json()["ref"] == "p1:14"

    r_bt = client.post(
        "/api/guis/cua-gui/browser/type",
        json={"ref": "p1:14", "text": "hello", "enter": True, "agent_id": "bot-1"},
    )
    assert r_bt.status_code == 200
    assert r_bt.json()["typed_chars"] == 5

    r_bn = client.post(
        "/api/guis/cua-gui/browser/navigate",
        json={"url": "https://example.com", "agent_id": "bot-1"},
    )
    assert r_bn.status_code == 200
    assert r_bn.json()["url"] == "https://example.com"
