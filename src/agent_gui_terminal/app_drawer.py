"""Launch desktop applications from the current AGUI display."""

import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango


def main() -> None:
    launchers = Path(sys.argv[1])
    pinned = [
        app
        for path in sorted(launchers.glob("[0-9]*.desktop"))
        if (app := Gio.DesktopAppInfo.new_from_filename(str(path))) is not None
    ]
    pinned_executables = {Path(app.get_executable()).name for app in pinned}
    applications = pinned + sorted(
        (
            app
            for app in Gio.AppInfo.get_all()
            if app.should_show() and Path(app.get_executable()).name not in pinned_executables
        ),
        key=lambda app: app.get_display_name().casefold(),
    )

    window = Gtk.Window(title="Applications")
    window.set_default_size(560, 420)
    window.set_position(Gtk.WindowPosition.CENTER)
    window.connect("destroy", Gtk.main_quit)
    window.connect("key-press-event", lambda _, event: close_on_escape(event, window))

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=16)
    window.add(content)
    search = Gtk.SearchEntry(placeholder_text="Search applications")
    content.pack_start(search, False, False, 0)
    status = Gtk.Label(xalign=0)
    content.pack_end(status, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    content.pack_start(scroll, True, True, 0)
    grid = Gtk.FlowBox(
        selection_mode=Gtk.SelectionMode.NONE,
        min_children_per_line=3,
        max_children_per_line=4,
        homogeneous=True,
        row_spacing=8,
        column_spacing=8,
        valign=Gtk.Align.START,
    )
    scroll.add(grid)

    def launch(_, app):
        try:
            context = window.get_display().get_app_launch_context()
            context.set_timestamp(Gtk.get_current_event_time())
            app.launch([], context)
        except GLib.Error as error:
            status.set_text(str(error))
        else:
            window.destroy()

    names = {}
    for app in applications:
        name = app.get_display_name()
        button = Gtk.Button()
        button.set_tooltip_text(name)
        tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=6)
        icon = app.get_icon() or Gio.ThemedIcon.new("application-x-executable")
        image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DIALOG)
        tile.pack_start(image, False, False, 0)
        label = Gtk.Label(label=name, max_width_chars=14)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        tile.pack_start(label, False, False, 0)
        button.add(tile)
        button.connect("clicked", launch, app)
        grid.add(button)
        names[button.get_parent()] = name.casefold()

    grid.set_filter_func(lambda child: search.get_text().casefold().strip() in names[child])
    search.connect("search-changed", lambda _: grid.invalidate_filter())
    window.show_all()
    search.grab_focus()
    Gtk.main()


def close_on_escape(event, window) -> bool:
    if event.keyval == Gdk.KEY_Escape:
        window.destroy()
        return True
    return False


if __name__ == "__main__":
    main()
