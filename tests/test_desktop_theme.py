"""Unit tests for AguiDark Openbox theme, wallpaper bundling, and macOS-style bar/dock configs."""

from __future__ import annotations

from agent_gui_terminal import desktop_theme


def test_default_wallpaper_asset_exists():
    wp = desktop_theme.get_wallpaper_path()
    assert wp.exists()
    assert wp.stat().st_size > 50_000


def test_macos_squircle_icons_bundled():
    for icon_name in ("browser", "files", "terminal", "notes", "calculator"):
        icon_path = desktop_theme.ICONS_DIR / f"{icon_name}.png"
        assert icon_path.exists(), f"Missing bundled macOS icon: {icon_path}"
        assert icon_path.stat().st_size > 500
        assert desktop_theme.get_icon_path(icon_name, "fallback") == str(icon_path)


def test_openbox_theme_and_tint2_configs_generated(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    rc = desktop_theme.ensure_openbox_rc()
    assert rc.exists()
    rc_text = rc.read_text(encoding="utf-8")
    assert "<name>AguiDark</name>" in rc_text
    assert "<titleLayout>CIML</titleLayout>" in rc_text

    themerc = tmp_path / ".themes" / "AguiDark" / "openbox-3" / "themerc"
    assert themerc.exists()
    assert "#ff5f56" in themerc.read_text(encoding="utf-8")
    assert (tmp_path / ".themes" / "AguiDark" / "openbox-3" / "close_hover.xbm").exists()
    assert (tmp_path / ".themes" / "AguiDark" / "openbox-3" / "max_hover.xbm").exists()

    desktop_theme.ensure_gtk_dark_theme()
    gtk_ini = tmp_path / ".config" / "gtk-3.0" / "settings.ini"
    assert "Papirus-Dark" in gtk_ini.read_text(encoding="utf-8")

    topbar, dock = desktop_theme.write_session_dock_and_bar(
        session_name="worker-1",
        display=":101",
        profile_dir=str(tmp_path / "profile"),
        cdp_port=9221,
        width=1280,
        height=800,
    )
    assert topbar.exists()
    assert dock.exists()
    assert "worker-1" in topbar.read_text(encoding="utf-8")
    dock_text = dock.read_text(encoding="utf-8")
    assert "01-browser.desktop" in dock_text
    assert "05-calculator.desktop" in dock_text
    browser_desktop = (tmp_path / ".agent-gui-terminal" / "desktop" / "worker-1" / "launchers" / "01-browser.desktop").read_text(encoding="utf-8")
    assert "Icon=google-chrome" in browser_desktop
    assert "apps.desktop" in dock_text
    assert "gradient_id = 1" in dock_text
    drawer = tmp_path / ".agent-gui-terminal" / "desktop" / "worker-1" / "launchers" / "apps.desktop"
    assert "app_drawer.py" in drawer.read_text(encoding="utf-8")
