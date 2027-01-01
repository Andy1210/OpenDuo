"""Pictures of the shell's surfaces, from the real code (tests/run-gtk.sh):
what a change of the look did, to be compared by eye. Not a test.

    tests/run-gtk.sh tests/gtk_pictures.py OUT_DIR   (PALETTE=blue ICONS=squircle)
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fakeshell  # noqa: E402
from fakeshell import APPS, GLib, Gtk, Info, Monitor, Shell, dress, picture, spin  # noqa: E402

from duoshell import (  # noqa: E402
    appmenu,
    bar,
    confirm,
    dock,
    home,
    homemodel,
    look,
    notifications,
    quickmenu,
    simpin,
    system,
    volumeosd,
)

fakeshell.no_layer_shell(
    appmenu, bar, dock, home, notifications, quickmenu, confirm, simpin, volumeosd
)
OUT = os.environ.get("OUT", "/tmp")
PALETTE = os.environ.get("PALETTE", "green")
ICONS = os.environ.get("ICONS", "circle")


def quick(app):
    shell = Shell()
    add = shell.notifications.add
    add("The parcel is on its way", "Expected between 14:00 and 16:00", "Mail",
        "mail-unread-symbolic", ago=3 * 3600)  # fmt: skip
    add("Backup finished", "1.2 GB in 4 minutes", "Files", "system-file-manager", ago=26 * 60)
    add("Emma Wilson", "Are you coming on Saturday?", "Chats", "user-available",
        actions=["reply", "Reply", "read", "Mark as read"])  # fmt: skip
    system.has_backlight = lambda: True
    system.read_brightness = lambda: 62
    system.rfkill_blocked = lambda _kind: False
    menu = quickmenu.QuickMenu(app, shell, Monitor())
    menu.set_default_size(538, 757)
    menu.open_menu()
    spin(1800)
    menu.brightness.set_value(62)
    menu.vibration.show(False, "Vibration only", "audio-volume-muted-symbolic")
    menu.torch.set_sensitive(True)
    spin(300)
    picture(menu.sheet, os.path.join(OUT, "quick-%s.png" % PALETTE))
    menu.show_more(True)
    menu.toggle_power()
    spin(500)
    picture(menu.sheet, os.path.join(OUT, "quick-more-%s.png" % PALETTE))
    menu.destroy()


def panels(app):
    """Both panels' home screens with bar and dock, side by side."""
    mode = os.environ.get("DOCK", "same")
    wallpaper = os.environ.get("GROUND")
    names = ["DSI-1", "DSI-2"]
    infos = {i + ".desktop": Info(n, i) for n, i in APPS}
    ids = list(infos)
    shell = Shell()
    shell.app_index = lambda: ({}, infos)
    shell.home_layout = {"DSI-1": homemodel.normalize([ids[4:12]]), "DSI-2": [ids[8:]]}
    shell.pinned_on = lambda _o: ids[:8] if mode == "shared" else ids[:4]
    shell.weather = type(
        "W", (), {"place_set": True, "lines": ("21\u00b0", "Partly cloudy"),
                  "icon": "weather-few-clouds-symbolic"},
    )()  # fmt: skip
    noon = GLib.DateTime.new_now_local().add_days(1)
    start = GLib.DateTime.new_local(*noon.get_ymd(), 10, 30, 0).to_unix()
    event = {"title": "Dentist", "start": start, "end": start + 1800, "all_day": False}
    shell.agenda = type("A", (), {"event": event})()
    wants = {n: "home" for n in names}
    layout = {"DSI-1": (0, 0, 538, 757), "DSI-2": (564, 0, 538, 757)}
    sides = dock.dockmodel.place(mode, wants, layout, "DSI-1")
    row = Gtk.Box(spacing=26)
    keep = []
    for name in names:
        monitor = Monitor(name)
        page = home.HomeScreen(app, shell, monitor)
        strip = bar.StatusBar(app, shell, monitor)
        strip.update(shell.state)
        strip.set_home(True)
        pill = dock.Dock(app, shell, monitor)
        pill.show_dock("home", sides[name])
        pill.set_visible(False)
        ground = page.base
        page.set_child(None)
        stack = Gtk.Overlay()
        stack.set_size_request(538, 757)
        for window, css in ((page, "duo-home"), (strip, "duo-bar"), (pill, "duo-dock")):
            content = ground if window is page else window.get_child()
            if window is not page:
                window.set_child(None)
            # each surface's own classes, in one window
            host = Gtk.Box(css_name="window")
            for cls in window.get_css_classes():
                host.add_css_class(cls)
            content.set_hexpand(True)
            host.append(content)
            if window is page:
                stack.set_child(host)
            else:
                stack.add_overlay(host)
            if window is strip:
                host.set_valign(Gtk.Align.START)
            if window is pill:
                side = sides[name]
                host.set_valign(Gtk.Align.END)
                host.set_margin_bottom(14)
                host.set_margin_start(0 if side == "right" else 16)
                host.set_margin_end(0 if side == "left" else 16)
        row.append(stack)
        keep.append((page, strip, pill))
    if wallpaper:
        css = Gtk.CssProvider()
        css.load_from_string(".duo-home { background: %s; }" % wallpaper)
        Gtk.StyleContext.add_provider_for_display(row.get_display(), css, 900)
    window = Gtk.Window()
    window.set_child(row)
    window.present()
    spin(1500)
    tag = "%s%s" % (PALETTE, "-shared" if mode == "shared" else "")
    picture(row, os.path.join(OUT, "home-%s.png" % tag), ground=look.colours(PALETTE)["bg"])


def dialogs(app):
    """The windows that come up by themselves, one picture each."""
    shell = Shell()
    ask = confirm.ConfirmSheet(app, Monitor())
    level = volumeosd.VolumeOsd(app, Monitor())
    pin = simpin.SimPinDialog(app, shell, Monitor())
    for name, window, show in (
        ("confirm", ask, lambda: ask.ask_question(
            "Clear all notifications?", "They are gone for good.", "Clear", print,
            destructive=True)),
        ("volume", level, lambda: level.show_level(0.62, False)),
        ("simpin", pin, lambda: pin.show_request({"kind": "pin", "left": 3})),
    ):  # fmt: skip
        show()
        spin(700)
        file = "dialog-%s-%s.png" % (name, PALETTE)
        picture(window.get_child(), os.path.join(OUT, file), ground=look.colours(PALETTE)["bg"])
        window.destroy()


def app_menu(app):
    """The menu of a held app over the home screen's dock."""
    infos = {i + ".desktop": Info(n, i) for n, i in APPS}
    ids = list(infos)
    shell = Shell()
    shell.app_index = lambda: ({d: (None, None) for d in ids}, infos)
    shell.pinned_on = lambda _o: ids[:4]
    shell.wc_state = {
        "lit": ["DSI-1", "DSI-2"],
        "pose": "dual",
        "windows": [
            {"id": i, "app_id": "firefox-esr", "title": title, "placement": {"output": "DSI-1"}}
            for i, title in enumerate(("Surface Duo - Wikipedia", "Weather in the mountains"))
        ],
    }
    pill = dock.Dock(app, shell, Monitor())
    pill.show_dock("home")
    pill.set_visible(False)
    menu = appmenu.AppMenu(app, shell, Monitor())
    facts = appmenu.facts_of
    appmenu.facts_of = lambda *a: appmenu.model.Facts(
        ids[2], "Browser",
        [("new-window", "New Window"), ("private", "New Private Window")],
    )  # fmt: skip
    # No frame comes without a viewer: the card would stand at the motion's start.
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
    menu.open_menu(ids[2], infos[ids[2]], None, (223, -100, 62, 86), from_bottom=True)
    appmenu.facts_of = facts
    menu.set_visible(False)
    stack = Gtk.Overlay()
    stack.set_size_request(538, 709)
    for window in (pill, menu):
        content = window.get_child()
        window.set_child(None)
        host = Gtk.Box(css_name="window")
        for cls in window.get_css_classes():
            host.add_css_class(cls)
        content.set_hexpand(True)
        content.set_vexpand(window is menu)
        host.append(content)
        stack.add_overlay(host)
        if window is pill:
            host.set_valign(Gtk.Align.END)
            host.set_margin_bottom(14)
            host.set_margin_start(16)
            host.set_margin_end(16)
    window = Gtk.Window()
    window.set_child(stack)
    window.present()
    spin(1200)
    picture(
        stack, os.path.join(OUT, "appmenu-%s.png" % PALETTE), ground=look.colours(PALETTE)["bg"]
    )


def main():
    Gtk.init()
    dress({"palette": PALETTE, "icons": ICONS})
    app = Gtk.Application(application_id="org.duo2os.ShellPictures")
    app.register(None)
    quick(app)
    panels(app)
    app_menu(app)
    if os.environ.get("DIALOGS"):
        dialogs(app)


if __name__ == "__main__":
    main()
