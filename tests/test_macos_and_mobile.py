"""Tests for macOS (WSM & native), WacOS, Android Emulator/UIAutomator, and USB iPhone support."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from agent_gui_terminal import cli, macos_bridge, mobile_bridge
from agent_gui_terminal.orchestrator import GuiOrchestrator
from agent_gui_terminal.server import create_app
from agent_gui_terminal.store import StateStore


def test_detect_available_platforms_returns_all_four_backends() -> None:
    platforms = macos_bridge.detect_available_platforms()
    ids = [p["id"] for p in platforms]
    assert ids == ["linux", "macos-wsm", "macos-native", "windows-wacos"]
    wsm = next(p for p in platforms if p["id"] == "macos-wsm")
    assert "ios-simulator" in wsm["capabilities"]
    assert "xcode" in wsm["capabilities"]
    assert wsm["download_url"] == macos_bridge.WSM_RELEASES_URL
    wacos = next(p for p in platforms if p["id"] == "windows-wacos")
    assert wacos["download_url"] == macos_bridge.WACOS_RELEASES_URL
    assert "ios-simulator" not in wacos["capabilities"]


def test_ssh_command_enables_controlmaster_multiplexing() -> None:
    cmd = macos_bridge.build_ssh_command(
        host="127.0.0.1",
        port=2222,
        user="wsm",
        key_path="/tmp/wsm_ed25519",
        remote_cmd="xcrun simctl list",
    )
    assert "ControlMaster=auto" in cmd
    assert "ControlPersist=600" in cmd
    assert "-p" in cmd and cmd[cmd.index("-p") + 1] == "2222"
    assert "-i" in cmd and cmd[cmd.index("-i") + 1] == "/tmp/wsm_ed25519"
    assert "wsm@127.0.0.1" in cmd


def test_parse_android_ui_xml_extracts_grounded_refs_and_centers() -> None:
    sample_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node text="" class="android.widget.FrameLayout" clickable="false" bounds="[0,0][720,1280]">
        <node text="Sign in" resource-id="com.app:id/btn_signin" class="android.widget.Button" clickable="true" bounds="[100,200][500,300]" />
        <node text="" content-desc="Search" class="android.widget.EditText" clickable="true" focusable="true" bounds="[20,40][620,120]" />
        <node text="Settings" class="android.widget.TextView" clickable="true" bounds="[0,1000][720,1100]" />
      </node>
    </hierarchy>"""
    controls, summary = mobile_bridge.parse_android_ui_xml(sample_xml)
    assert len(controls) == 3
    assert controls[0]["ref"] == "a1"
    assert controls[0]["label"] == "Sign in"
    assert (controls[0]["x"], controls[0]["y"]) == (300, 250)
    assert "[a1]" in summary

    filtered, _ = mobile_bridge.parse_android_ui_xml(sample_xml, query="search")
    assert len(filtered) == 1
    assert filtered[0]["label"] == "Search"


def test_api_platforms_macos_spawn_and_simulators(tmp_path: Path) -> None:
    store = StateStore(state_file=tmp_path / "state.json", lock_file=tmp_path / "state.lock")
    orch = GuiOrchestrator(store=store, dry_run=True)
    app = create_app(orchestrator=orch)
    client = TestClient(app)

    r_plat = client.get("/api/platforms")
    assert r_plat.status_code == 200
    assert len(r_plat.json()["platforms"]) == 4

    r_spawn = client.post(
        "/api/guis",
        json={
            "name": "mac-qa",
            "os_platform": "macos-wsm",
            "ssh_host": "127.0.0.1",
            "ssh_port": 2222,
            "ssh_user": "wsm",
        },
    )
    assert r_spawn.status_code == 200
    gui = r_spawn.json()["gui"]
    assert gui["os_platform"] == "macos-wsm"
    assert "ios-simulator" in gui["capabilities"]
    assert gui["novnc_url"] == ""

    r_sims = client.get("/api/guis/mac-qa/simulators")
    assert r_sims.status_code == 200
    assert r_sims.json()["ok"] is True

    r_boot = client.post("/api/guis/mac-qa/simulators/boot", json={"device": "iPhone 16 Pro"})
    assert r_boot.status_code == 200
    assert r_boot.json()["device"] == "iPhone 16 Pro"


def test_cli_spawn_os_and_devices(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_api(method: str, path: str, *, json_body=None, params=None, **_kwargs):
        calls.append({"method": method, "path": path, "body": json_body, "params": params})
        if path == "/api/guis":
            return {
                "gui": {
                    "name": "ios-bot",
                    "display": "macos-wsm:101",
                    "width": 1280,
                    "height": 800,
                    "os_platform": "macos-wsm",
                    "cdp_url": "",
                    "novnc_url": "",
                }
            }
        return {"ok": True, "devices": [{"id": "avd:buabot_lite_android", "platform": "android", "name": "buabot lite android", "state": "Shutdown", "online": False, "harness": "adb-uiautomator"}]}

    monkeypatch.setattr(cli, "_api", fake_api)
    runner = CliRunner()

    r1 = runner.invoke(cli.app, ["spawn", "ios-bot", "--os", "macos-wsm", "--ssh-port", "2222"])
    assert r1.exit_code == 0, r1.output
    assert calls[-1]["body"]["os_platform"] == "macos-wsm"
    assert calls[-1]["body"]["ssh_port"] == 2222

    r2 = runner.invoke(cli.app, ["devices", "--json"])
    assert r2.exit_code == 0, r2.output
    assert "buabot_lite_android" in r2.output


def test_wsl2_nat_uses_windows_ssh_exe(monkeypatch) -> None:
    monkeypatch.setattr(macos_bridge, "_is_wsl", lambda: True)
    monkeypatch.setattr(macos_bridge, "_port_open", lambda *_a, **_k: False)
    monkeypatch.setattr(macos_bridge, "_wsl_windows_port_open", lambda port: port == 2222)
    monkeypatch.setattr(macos_bridge, "_wsl_windows_ssh_exe", lambda: "/mnt/c/Windows/System32/OpenSSH/ssh.exe")

    cmd = macos_bridge.build_ssh_command(
        host="127.0.0.1",
        port=2222,
        user="wsm",
        key_path="/mnt/c/Users/test/AppData/Local/WSM/wsm_ed25519",
        remote_cmd="uname -a",
    )
    assert cmd[0] == "/mnt/c/Windows/System32/OpenSSH/ssh.exe"
    assert "C:\\Users\\test\\AppData\\Local\\WSM\\wsm_ed25519" in cmd
    assert "wsm@127.0.0.1" in cmd
    assert "ControlMaster=auto" not in cmd
