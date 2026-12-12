from agent_gui_terminal import display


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
