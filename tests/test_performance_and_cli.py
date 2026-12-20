"""Tests for desktop performance tuning, Chrome visual feedback routing, and scroll CLI parsing."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from agent_gui_terminal import cli, display
from agent_gui_terminal.orchestrator import GuiOrchestrator
from agent_gui_terminal.store import StateStore


def test_x11vnc_uses_damage_tracking_and_adaptive_idle_wait() -> None:
    cmd = display._build_x11vnc_cmd(":101", 6001, lite=False)
    assert "-noxdamage" not in cmd
    assert "-wait" in cmd and cmd[cmd.index("-wait") + 1] == "16"
    assert "-defer" in cmd and cmd[cmd.index("-defer") + 1] == "5"

    lite_cmd = display._build_x11vnc_cmd(":101", 6001, lite=True)
    assert "-noxdamage" not in lite_cmd
    assert "-nap" in lite_cmd and "-wait_ui" in cmd
    assert "-wait" in lite_cmd and lite_cmd[lite_cmd.index("-wait") + 1] == "30"
    assert "-defer" in lite_cmd and lite_cmd[lite_cmd.index("-defer") + 1] == "10"


def test_chrome_cmd_uses_gpu_compositing_and_shm_on_desktop() -> None:
    desktop_cmd = display._build_chrome_cmd(
        "/opt/google/chrome/chrome",
        profile_dir="/tmp/prof",
        cdp_port=9221,
        width=1280,
        height=800,
        target_url="https://example.com",
        use_chrome_lite=False,
        has_sufficient_shm=True,
    )
    assert "--disable-gpu" not in desktop_cmd
    assert "--disable-software-rasterizer" not in desktop_cmd
    assert "--disable-dev-shm-usage" not in desktop_cmd
    assert "--force-renderer-accessibility" not in desktop_cmd
    assert "--disable-background-timer-throttling" not in desktop_cmd
    assert "--remote-debugging-port=9221" in desktop_cmd

    small_shm_cmd = display._build_chrome_cmd(
        "/opt/google/chrome/chrome",
        profile_dir="/tmp/prof",
        cdp_port=9221,
        width=1280,
        height=800,
        target_url="https://example.com",
        use_chrome_lite=False,
        has_sufficient_shm=False,
    )
    assert "--disable-dev-shm-usage" in small_shm_cmd

    lite_cmd = display._build_chrome_cmd(
        "/opt/google/chrome/chrome",
        profile_dir="/tmp/prof",
        cdp_port=9221,
        width=1280,
        height=800,
        target_url="https://example.com",
        use_chrome_lite=True,
        has_sufficient_shm=True,
    )
    assert "--disable-gpu" in lite_cmd
    assert "--disable-software-rasterizer" in lite_cmd
    assert "--disable-dev-shm-usage" not in lite_cmd
    assert "--renderer-process-limit=1" in lite_cmd


def test_visual_feedback_routes_chrome_to_semantic_v2(monkeypatch, tmp_path: Path) -> None:
    store = StateStore(state_file=tmp_path / "state.json", lock_file=tmp_path / "state.lock")
    orch = GuiOrchestrator(store=store, dry_run=True)
    session = orch.spawn(name="perf-gui", launch_browser=False)
    orch.dry_run = False

    atspi_called = {"count": 0}
    browser_called = {"count": 0}

    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.get_active_window",
        lambda _display: {"window_id": "0x1", "pid": 42, "title": "MrBeast - YouTube - Google Chrome"},
    )
    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.inspect_active_ui",
        lambda *_a, **_kw: (atspi_called.__setitem__("count", atspi_called["count"] + 1) or "should-not-run"),
    )
    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.cua_browser_state",
        lambda *_a, **_kw: (
            browser_called.__setitem__("count", browser_called["count"] + 1)
            or {
                "page": {"title": "MrBeast - YouTube", "url": "https://www.youtube.com/@MrBeast/videos"},
                "summary": "page: MrBeast - YouTube\n[p1:0] link 'Video 1 - 97M views'",
            }
        ),
    )

    feedback = orch._collect_visual_feedback(session)
    assert browser_called["count"] == 1
    assert atspi_called["count"] == 0
    assert "MrBeast - YouTube" in feedback["browser_summary"]
    assert "ui_tree" not in feedback

    # Native Linux app still uses AT-SPI
    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.get_active_window",
        lambda _display: {"window_id": "0x2", "pid": 43, "title": "galculator"},
    )
    native_fb = orch._collect_visual_feedback(session)
    assert atspi_called["count"] == 1
    assert native_fb["ui_tree"] == "should-not-run"


def test_open_url_reuses_live_chrome_cdp_session(monkeypatch, tmp_path: Path) -> None:
    store = StateStore(state_file=tmp_path / "state.json", lock_file=tmp_path / "state.lock")
    orch = GuiOrchestrator(store=store, dry_run=True)
    orch.spawn(name="reuse-gui", launch_browser=False)
    orch.dry_run = False

    launched = {"count": 0}
    navigated = {"urls": []}

    monkeypatch.setattr("agent_gui_terminal.cua_bridge.list_windows", lambda _d: [{"window_id": "0x9", "title": "New Tab - Google Chrome"}])
    monkeypatch.setattr("agent_gui_terminal.cua_bridge.focus_window", lambda _d, _wid: True)
    monkeypatch.setattr("agent_gui_terminal.display._port_open", lambda _h, _p: True)
    monkeypatch.setattr(
        "agent_gui_terminal.display.launch_browser",
        lambda **_kw: launched.__setitem__("count", launched["count"] + 1) or 999,
    )
    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.cua_browser_navigate",
        lambda _d, _db, url, **_kw: navigated["urls"].append(url) or {"ok": True, "url": url},
    )
    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.get_active_window",
        lambda _d: {"window_id": "0x9", "pid": 55, "title": "YouTube - Google Chrome"},
    )
    monkeypatch.setattr(
        "agent_gui_terminal.cua_bridge.cua_browser_state",
        lambda *_a, **_kw: {"page": {"title": "YouTube", "url": "https://youtube.com"}, "summary": "page: YouTube"},
    )

    res = orch.open_in_gui("reuse-gui", url="https://youtube.com")
    assert res["ok"] is True
    assert res["reused_browser"] is True
    assert launched["count"] == 0
    assert navigated["urls"] == ["https://youtube.com"]
    assert res["browser_summary"] == "page: YouTube"


def test_cli_scroll_accepts_negative_delta_and_flags(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_api(method: str, path: str, *, json_body=None, **_kwargs):
        calls.append({"method": method, "path": path, "body": json_body})
        return {"ok": True, "delta_y": json_body["delta_y"], "browser_summary": "page: MrBeast"}

    monkeypatch.setattr(cli, "_api", fake_api)
    runner = CliRunner()

    r1 = runner.invoke(cli.app, ["scroll", "buabot-atlas", "-5"])
    assert r1.exit_code == 0, r1.output
    assert calls[-1]["body"]["delta_y"] == -5
    assert "--- browser ui ---" in r1.output

    r2 = runner.invoke(cli.app, ["scroll", "buabot-atlas", "-7", "--x", "640", "--y", "400"])
    assert r2.exit_code == 0, r2.output
    assert calls[-1]["body"]["delta_y"] == -7
    assert calls[-1]["body"]["x"] == 640
    assert calls[-1]["body"]["y"] == 400

    r3 = runner.invoke(cli.app, ["scroll", "buabot-atlas", "--down", "6"])
    assert r3.exit_code == 0, r3.output
    assert calls[-1]["body"]["delta_y"] == -6

    r4 = runner.invoke(cli.app, ["scroll", "buabot-atlas", "--up", "4"])
    assert r4.exit_code == 0, r4.output
    assert calls[-1]["body"]["delta_y"] == 4


def test_browser_click_recovers_missing_feedback_from_running_daemon(monkeypatch):
    calls = []
    def api(method, path, **kwargs):
        calls.append(method)
        if method == "POST":
            return {"ok": True, "detail": "dispatched"}
        rows = [f'  [p3:{i}] statictext "Text {i}" [click]' for i in range(90)]
        rows.append('  [p3:103] menuitem "Invite profile owner" [click]')
        return {"summary": "page: Profile\ninteractive refs (91/91):\n" + "\n".join(rows), "refs_count": 91}

    monkeypatch.setattr(cli, "_api", api)
    result = CliRunner().invoke(cli.app, ["browser-click", "demo", "p2:21"])
    assert result.exit_code == 0, result.output
    assert calls == ["POST", "GET"]
    assert '[p3:103] menuitem "Invite profile owner"' in result.output
    assert "Text 89" not in result.output


def test_browser_click_route_and_refusal(monkeypatch):
    calls = []

    def fake_api(method, path, *, json_body=None, **kwargs):
        calls.append(json_body)
        return {"ok": False, "detail": "refused (browser_input_trust_unavailable): covered", "summary": "new refs"}

    monkeypatch.setattr(cli, "_api", fake_api)
    runner = CliRunner()
    result = runner.invoke(cli.app, ["browser-click", "demo", "p5:20", "--input-route", "dom_event", "--agent", "qa"])
    assert calls == [{"ref": "p5:20", "input_route": "dom_event", "agent_id": "qa"}], result.output
    assert result.exit_code == 1
    assert "new refs" in result.output
    result = runner.invoke(cli.app, ["browser-click", "demo", "p6:44", "--json"])
    assert calls[-1]["input_route"] == "trusted"
    assert result.exit_code == 1
    runner.invoke(cli.app, ["browser-click", "demo", "p6:44", "--input-route", "invalid"])
    assert len(calls) == 2


def test_browser_click_forwards_route_and_preserves_refusal(monkeypatch):
    from agent_gui_terminal import cua_bridge

    class Driver:
        def call_tool(self, name, args, **kwargs):
            assert name == "browser_click"
            assert args["ref"] == "p5:20"
            assert args["input_route"] == "dom_event"
            assert args["target_id"] == "window" and args["tab_id"] == "tab"
            return {"result": {"content": [{"type": "text", "text": "refused (covered): no click"}]}}

    monkeypatch.setattr(cua_bridge._cua_pool, "get", lambda *_: Driver())
    monkeypatch.setattr(cua_bridge, "cua_browser_bind", lambda *a, **kw: {"target_id": "window", "tab_id": "tab", "session": "demo"})
    result = cua_bridge.cua_browser_click(":101", None, "p5:20", input_route="dom_event")
    assert result["ok"] is False
    assert "refused" in result["detail"]
