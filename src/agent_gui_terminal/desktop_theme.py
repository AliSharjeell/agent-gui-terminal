"""macOS-inspired lightweight desktop theme generator for Openbox + tint2 + GTK3 + Papirus.

Creates:
  - AguiDark Openbox theme (dark zinc titlebars + left-aligned macOS traffic-light circles)
  - GTK3/GTK2 Adwaita-dark + Papirus-Dark icon configuration
  - xfce4-terminal dark zinc configuration
  - Per-GUI .desktop launchers wired to the session's shared Chromium profile & CDP port
  - macOS-style 26px top menu bar (tint2) with session badge, window switcher, and clock
  - macOS-style floating rounded bottom app dock (tint2) with Browser, Files, Terminal, Notes, Calc
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

DEFAULT_WALLPAPER = Path(__file__).parent / "assets" / "wallpaper.jpg"
ICONS_DIR = Path(__file__).parent / "assets" / "icons"

# Crisp 12x12 filled circle + macOS hover glyphs (x / - / +) XBM bitmaps for Openbox traffic lights
CIRCLE_XBM = """#define circle_width 12
#define circle_height 12
static unsigned char circle_bits[] = {
   0xf0, 0x00, 0xfc, 0x03, 0xfe, 0x07, 0xfe, 0x07,
   0xff, 0x0f, 0xff, 0x0f, 0xff, 0x0f, 0xff, 0x0f,
   0xfe, 0x07, 0xfe, 0x07, 0xfc, 0x03, 0xf0, 0x00
};
"""

CIRCLE_CLOSE_HOVER_XBM = """#define close_hover_width 12
#define close_hover_height 12
static unsigned char close_hover_bits[] = {
   0xf0, 0x00, 0xfc, 0x03, 0xfe, 0x07, 0xf6, 0x06,
   0x6f, 0x0f, 0x9f, 0x0f, 0x9f, 0x0f, 0x6f, 0x0f,
   0xf6, 0x06, 0xfe, 0x07, 0xfc, 0x03, 0xf0, 0x00
};
"""

CIRCLE_ICONIFY_HOVER_XBM = """#define iconify_hover_width 12
#define iconify_hover_height 12
static unsigned char iconify_hover_bits[] = {
   0xf0, 0x00, 0xfc, 0x03, 0xfe, 0x07, 0xfe, 0x07,
   0xff, 0x0f, 0x07, 0x0e, 0x07, 0x0e, 0xff, 0x0f,
   0xfe, 0x07, 0xfe, 0x07, 0xfc, 0x03, 0xf0, 0x00
};
"""

CIRCLE_MAX_HOVER_XBM = """#define max_hover_width 12
#define max_hover_height 12
static unsigned char max_hover_bits[] = {
   0xf0, 0x00, 0xfc, 0x03, 0xfe, 0x07, 0x9e, 0x07,
   0x9f, 0x0f, 0x07, 0x0e, 0x07, 0x0e, 0x9f, 0x0f,
   0x9e, 0x07, 0xfe, 0x07, 0xfc, 0x03, 0xf0, 0x00
};
"""

OPENBOX_THEMERC = """# AguiDark — Minimal Dark Zinc + macOS Traffic-Light Openbox Theme
border.width: 1
border.color: #27272a
padding.width: 10
padding.height: 6
window.handle.width: 0
window.client.padding.width: 0
window.client.padding.height: 0
window.active.border.color: #3f3f46
window.inactive.border.color: #27272a

window.active.title.bg: flat solid
window.active.title.bg.color: #18181b
window.active.label.bg: parentrelative
window.active.label.text.color: #d4d4d8
window.label.text.justify: center

window.inactive.title.bg: flat solid
window.inactive.title.bg.color: #111114
window.inactive.label.bg: parentrelative
window.inactive.label.text.color: #71717a

window.active.button.unpressed.bg: parentrelative
window.active.button.pressed.bg: parentrelative
window.active.button.hover.bg: parentrelative
window.active.button.toggled.unpressed.bg: parentrelative
window.active.button.toggled.pressed.bg: parentrelative
window.active.button.toggled.hover.bg: parentrelative
window.active.button.disabled.bg: parentrelative

window.active.button.close.unpressed.image.color: #ff5f56
window.active.button.close.hover.image.color: #ff7a72
window.active.button.close.pressed.image.color: #e0443e

window.active.button.iconify.unpressed.image.color: #ffbd2e
window.active.button.iconify.hover.image.color: #ffd060
window.active.button.iconify.pressed.image.color: #dfa020

window.active.button.max.unpressed.image.color: #27c93f
window.active.button.max.hover.image.color: #4ade80
window.active.button.max.pressed.image.color: #1ea832
window.active.button.max.toggled.unpressed.image.color: #27c93f
window.active.button.max.toggled.hover.image.color: #4ade80

window.inactive.button.unpressed.bg: parentrelative
window.inactive.button.hover.bg: parentrelative
window.inactive.button.pressed.bg: parentrelative
window.inactive.button.unpressed.image.color: #3f3f46
window.inactive.button.hover.image.color: #71717a
window.inactive.button.toggled.unpressed.bg: parentrelative
window.inactive.button.toggled.unpressed.image.color: #3f3f46

menu.border.width: 1
menu.border.color: #27272a
menu.items.bg: flat solid
menu.items.bg.color: #111114
menu.items.text.color: #d4d4d8
menu.items.active.bg: flat solid
menu.items.active.bg.color: #27272a
menu.items.active.text.color: #fafafa
menu.title.bg: flat solid
menu.title.bg.color: #09090b
menu.title.text.color: #a1a1aa
menu.separator.color: #27272a
"""


def get_wallpaper_path() -> Path:
    custom = os.environ.get("AGUI_WALLPAPER")
    if custom and Path(custom).exists():
        return Path(custom)
    return DEFAULT_WALLPAPER


def get_icon_path(icon_name: str, fallback: str) -> str:
    """Return bundled macOS-style squircle PNG icon path, falling back to system icon name."""
    candidate = ICONS_DIR / f"{icon_name}.png"
    if candidate.exists():
        return str(candidate)
    return fallback


def ensure_aguidark_openbox_theme() -> Path:
    """Install the AguiDark macOS-inspired Openbox theme into ~/.themes/AguiDark."""
    theme_dir = Path.home() / ".themes" / "AguiDark" / "openbox-3"
    theme_dir.mkdir(parents=True, exist_ok=True)
    (theme_dir / "themerc").write_text(OPENBOX_THEMERC, encoding="utf-8")
    button_bitmaps = {
        "close.xbm": CIRCLE_XBM,
        "iconify.xbm": CIRCLE_XBM,
        "max.xbm": CIRCLE_XBM,
        "max_toggled.xbm": CIRCLE_XBM,
        "close_hover.xbm": CIRCLE_CLOSE_HOVER_XBM,
        "close_pressed.xbm": CIRCLE_CLOSE_HOVER_XBM,
        "iconify_hover.xbm": CIRCLE_ICONIFY_HOVER_XBM,
        "iconify_pressed.xbm": CIRCLE_ICONIFY_HOVER_XBM,
        "max_hover.xbm": CIRCLE_MAX_HOVER_XBM,
        "max_pressed.xbm": CIRCLE_MAX_HOVER_XBM,
        "max_toggled_hover.xbm": CIRCLE_MAX_HOVER_XBM,
    }
    for btn_file, xbm_data in button_bitmaps.items():
        (theme_dir / btn_file).write_text(xbm_data, encoding="utf-8")
    return theme_dir


def ensure_gtk_dark_theme() -> None:
    """Configure GTK3, GTK2, and xfce4-terminal for dark zinc + Papirus-Dark icons."""
    gtk3 = Path.home() / ".config" / "gtk-3.0"
    gtk3.mkdir(parents=True, exist_ok=True)
    (gtk3 / "settings.ini").write_text(
        "[Settings]\n"
        "gtk-theme-name=Adwaita-dark\n"
        "gtk-icon-theme-name=Papirus-Dark\n"
        "gtk-font-name=DejaVu Sans 10\n"
        "gtk-application-prefer-dark-theme=1\n"
        "gtk-cursor-theme-name=Adwaita\n"
        "gtk-enable-animations=0\n",
        encoding="utf-8",
    )

    (Path.home() / ".gtkrc-2.0").write_text(
        'gtk-theme-name="Adwaita-dark"\n'
        'gtk-icon-theme-name="Papirus-Dark"\n'
        'gtk-font-name="DejaVu Sans 10"\n',
        encoding="utf-8",
    )

    xfce_term = Path.home() / ".config" / "xfce4" / "terminal"
    xfce_term.mkdir(parents=True, exist_ok=True)
    (xfce_term / "terminalrc").write_text(
        "[Configuration]\n"
        "ColorForeground=#e4e4e7\n"
        "ColorBackground=#09090b\n"
        "ColorCursor=#a1a1aa\n"
        "FontName=DejaVu Sans Mono 10\n"
        "MiscMenubarDefault=FALSE\n"
        "MiscBordersDefault=TRUE\n"
        "MiscDefaultGeometry=96x28\n",
        encoding="utf-8",
    )

    # Configure galculator in Formula Entry mode (2) so full PEMDAS expressions evaluate accurately.
    galc_dir = Path.home() / ".config" / "galculator"
    galc_dir.mkdir(parents=True, exist_ok=True)
    galc_conf = galc_dir / "galculator.conf"
    if galc_conf.exists():
        content = galc_conf.read_text(encoding="utf-8", errors="ignore")
        if "default_notation_mode=" in content:
            updated = re.sub(r"default_notation_mode=\d+", "default_notation_mode=2", content)
        else:
            updated = content.rstrip() + "\ndefault_notation_mode=2\n"
        if updated != content:
            galc_conf.write_text(updated, encoding="utf-8")
    else:
        galc_conf.write_text(
            "[general]\nmode=0\ndefault_notation_mode=2\nshow_menu_bar=true\n",
            encoding="utf-8",
        )


def ensure_openbox_rc() -> Path:
    """Write CUA + OS-friendly Openbox rc.xml with AguiDark theme and top/bottom bar margins."""
    ensure_aguidark_openbox_theme()
    rc_dir = Path.home() / ".agent-gui-terminal" / "openbox"
    rc_dir.mkdir(parents=True, exist_ok=True)
    rc_file = rc_dir / "rc.xml"
    rc_file.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <resistance><strength>0</strength><screen_edge_strength>0</screen_edge_strength></resistance>
  <focus><focusNew>yes</focusNew><followMouse>no</followMouse></focus>
  <placement><policy>Smart</policy><center>yes</center></placement>
  <margins>
    <top>26</top>
    <bottom>68</bottom>
    <left>8</left>
    <right>8</right>
  </margins>
  <theme>
    <name>AguiDark</name>
    <titleLayout>CIML</titleLayout>
    <keepBorder>yes</keepBorder>
    <animateIconify>no</animateIconify>
    <font place="ActiveWindow">
      <name>DejaVu Sans</name><size>9</size><weight>Bold</weight><slant>Normal</slant>
    </font>
    <font place="InactiveWindow">
      <name>DejaVu Sans</name><size>9</size><weight>Normal</weight><slant>Normal</slant>
    </font>
  </theme>
  <desktops><number>1</number><firstdesk>1</firstdesk></desktops>
  <applications>
    <application class="Google-chrome">
      <maximized>yes</maximized>
      <decor>yes</decor>
    </application>
    <application class="Chromium*">
      <maximized>yes</maximized>
      <decor>yes</decor>
    </application>
  </applications>
</openbox_config>
""",
        encoding="utf-8",
    )
    return rc_file


def _find_browser() -> str:
    for cand in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(cand)
        if found:
            return found
    return "google-chrome"


def write_session_dock_and_bar(
    *,
    session_name: str,
    display: str,
    profile_dir: str,
    cdp_port: int,
    width: int,
    height: int,
) -> tuple[Path, Path]:
    """Generate per-session .desktop launchers plus macOS-style topbar & bottom dock tint2 configs."""
    base = Path.home() / ".agent-gui-terminal" / "desktop" / session_name
    launchers = base / "launchers"
    launchers.mkdir(parents=True, exist_ok=True)

    browser_bin = _find_browser()
    sandbox_flag = " --no-sandbox" if (hasattr(os, "geteuid") and os.geteuid() == 0) else ""
    chrome_exec = (
        f"{browser_bin} --user-data-dir={profile_dir} --password-store=basic "
        f"--no-first-run --no-default-browser-check --disable-notifications "
        f"--remote-debugging-port={cdp_port} --remote-debugging-address=127.0.0.1"
        f"{sandbox_flag}"
    )

    terminal_exec = "xfce4-terminal --hide-menubar" if shutil.which("xfce4-terminal") else "xterm"

    desktop_entries = [
        (
            "01-browser.desktop",
            "Browser",
            chrome_exec,
            "google-chrome",
        ),
        (
            "02-files.desktop",
            "Files",
            "pcmanfm",
            "system-file-manager",
        ),
        (
            "03-terminal.desktop",
            "Terminal",
            terminal_exec,
            "utilities-terminal",
        ),
        (
            "04-notes.desktop",
            "Notes",
            "mousepad",
            "accessories-text-editor",
        ),
        (
            "05-calculator.desktop",
            "Calculator",
            "galculator",
            "accessories-calculator",
        ),
        (
            "apps.desktop",
            "Applications",
            f'/usr/bin/python3 "{Path(__file__).with_name("app_drawer.py")}" "{launchers}"',
            "view-app-grid-symbolic",
        ),
    ]

    launcher_lines: list[str] = []
    for filename, name, exec_cmd, icon in desktop_entries:
        p = launchers / filename
        p.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={name}\n"
            f"Exec={exec_cmd}\n"
            f"Icon={icon}\n"
            "Terminal=false\n",
            encoding="utf-8",
        )
        launcher_lines.append(f"launcher_item_app = {p}")

    # 1. macOS-style Top Menu Bar (26px dark zinc bar)
    topbar_rc = base / "topbar.tint2rc"
    topbar_rc.write_text(
        f"""# agui macOS-style Top Menu Bar
rounded = 0
border_width = 1
border_sides = B
background_color = #111114 96
border_color = #27272a 100

rounded = 4
border_width = 0
background_color = #27272a 90
border_color = #3f3f46 100

panel_items = ETC
panel_size = 100% 26
panel_margin = 0 0
panel_padding = 10 0 10
panel_background_id = 1
wm_menu = 1
panel_dock = 0
panel_position = top center horizontal
panel_layer = top
panel_monitor = all
strut_policy = follow_size
panel_window_name = agui_topbar
autohide = 0

# Left OS pill (agui + session + display)
execp = new
execp_command = printf "●  agui   %s  %s" "{session_name}" "{display}"
execp_interval = 0
execp_has_icon = 0
execp_cache_icon = 0
execp_continuous = 0
execp_markup = 0
execp_font = DejaVu Sans Bold 9
execp_font_color = #e4e4e7 90
execp_padding = 4 0
execp_background_id = 0

# Center active window bar
taskbar_mode = single_desktop
taskbar_padding = 8 2 6
taskbar_background_id = 0
taskbar_active_background_id = 0
task_icon = 1
task_text = 1
task_centered = 0
task_maximum_size = 200 22
task_padding = 8 2 6
task_font = DejaVu Sans 8.5
task_font_color = #a1a1aa 90
task_active_font_color = #f4f4f5 100
task_background_id = 0
task_active_background_id = 2
mouse_left = toggle_iconify
mouse_middle = close

# Right macOS-style clock
time1_format = %a %b %d   %H:%M
time1_font = DejaVu Sans 9
clock_font_color = #d4d4d8 90
clock_padding = 6 0
clock_background_id = 0
""",
        encoding="utf-8",
    )

    # 2. macOS-style Floating Centered Bottom App Dock (squircle icons + glass pill)
    dock_rc = base / "dock.tint2rc"
    dock_rc.write_text(
        f"""# agui macOS-style Floating App Dock
gradient = vertical
start_color = #ffffff 30
color_stop = 18 #ffffff 10
end_color = #ffffff 4

rounded = 20
border_width = 1
border_sides = TBLR
background_color = #141a23 52
border_color = #ffffff 40
gradient_id = 1

panel_items = L
panel_size = 390 58
panel_shrink = 1
panel_margin = 0 6
panel_padding = 12 6 10
panel_background_id = 1
wm_menu = 0
panel_dock = 0
panel_position = bottom center horizontal
panel_layer = top
panel_monitor = all
strut_policy = none
panel_window_name = agui_dock
autohide = 0

launcher_padding = 8 3 14
launcher_background_id = 0
launcher_icon_background_id = 0
launcher_icon_size = 42
launcher_icon_asb = 100 0 0
launcher_icon_theme = Papirus-Dark
launcher_icon_theme_override = 0
startup_notifications = 0
launcher_tooltip = 1
{chr(10).join(launcher_lines)}
""",
        encoding="utf-8",
    )

    return topbar_rc, dock_rc
