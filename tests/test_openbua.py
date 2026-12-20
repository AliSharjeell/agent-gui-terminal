from fastapi.testclient import TestClient

from agent_gui_terminal import display
from agent_gui_terminal.orchestrator import GuiOrchestrator
from agent_gui_terminal.server import create_app
from agent_gui_terminal.store import StateStore


def test_openbua_only_wraps_bot_chrome_when_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(display, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(display, "find_browser_binary", lambda: "/chrome")
    monkeypatch.setattr(display.shutil, "which", lambda _: "/node")
    monkeypatch.setattr(display, "_spawn_bg", lambda cmd, *args, **kwargs: cmd)

    def launch(name):
        return display.launch_browser(
            session_name=name, display=":104", dbus_address=None,
            profile_dir="/test", cdp_port=9340, width=1200, height=700, lite=True,
        )

    assert launch("buabot-atlas")[0] == "/chrome"
    for filename in ("desktop.mjs", "dist/bot.html", "chrome-linux64/chrome"):
        path = tmp_path / "openbua" / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.touch()
    cmd = launch("buabot-atlas")
    assert cmd[:3] == ["node", str(tmp_path / "openbua" / "desktop.mjs"), "buabot-atlas"]
    assert "--disable-extensions" not in cmd
    assert "--remote-debugging-port=9340" in cmd
    assert launch("master")[0] == "/chrome"
    assert launch("buabot-../other")[0] == "/chrome"


def test_openbua_direct_http_endpoint_dry_run(tmp_path):
    store = StateStore(tmp_path / "state.db")
    orch = GuiOrchestrator(store=store, dry_run=True)
    app = create_app(orch)
    client = TestClient(app)

    spawn = client.post("/api/guis", json={"name": "buabot-fast", "agent_id": "bot-1"})
    assert spawn.status_code == 200
    res = client.post(
        "/api/guis/buabot-fast/openbua",
        json={"op": "tool", "args": {"name": "run_steps", "params": {"steps": []}}, "agent_id": "bot-1"},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert res.json()["value"]["op"] == "tool"
