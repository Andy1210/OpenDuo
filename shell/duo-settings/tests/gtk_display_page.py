"""The External display page under GTK 4 + libadwaita (tests/run-gtk.sh
tests/gtk_display_page.py), at one panel's size (538 x 757) from made-up
duo-wc states: a connected TV, none, and an older duo-wc without the
picture's settings. Checked: the rows follow the state without asking for
anything, a choice asks the helper for that one setting. Pictures to $OUT.
The helper is a stand-in: nothing runs."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)  # gtk_battery_page's helpers (python3 -I adds no script directory)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gio, Gtk  # noqa: E402
from gtk_battery_page import render, spin, texts  # noqa: E402

OUT = os.environ.get("OUT", "/tmp")
TV = {
    "output": "DP-1",
    "name": "Living room TV",
    "use": "desk",
    "scale": 1.5,
    "mode": "1920x1080@60",
    "modes": ["3840x2160@30", "1920x1080@60", "1280x720@60"],
    "margin": [38, 22],
}
STATE = {
    "on_connect": "ask",
    "mirror": "active",
    "scale": 1.5,
    "mode": "1920x1080@60",
    "margin": 3,
    "side": "above",
    "input": True,
    "connected": [TV],
}


def scroller(widget):
    if isinstance(widget, Gtk.ScrolledWindow) and widget.get_mapped():
        v = widget.get_vadjustment()
        if v.get_upper() > v.get_page_size() + 1:
            return widget
    child = widget.get_first_child()
    while child is not None:
        found = scroller(child)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def main():
    from duosettings import displayspage, system
    from duosettings import main as dmain

    calls = []
    now = {"displays": dict(STATE)}
    displayspage.run_async = lambda argv, done=None: calls.append(argv[4:])
    system.wc_state = lambda: now

    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    failures = []
    st = {}

    def check(what, ok):
        print(("ok   " if ok else "FAIL ") + what, flush=True)
        if not ok:
            failures.append(what)

    def activate(a):
        dmain.dress({"palette": "green"}, light=False)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        st["win"] = win = dmain.Window(a)
        win.set_default_size(538, 757)
        win.present()

    app.connect("activate", activate)
    app.register(None)
    app.activate()
    spin(800)
    win = st["win"]
    check("the page opens", win.open_tag("externaldisplay"))
    page = win.current
    spin(900)
    render(win, os.path.join(OUT, "display-page.png"))
    shown = texts(win)
    for want in ("150 %", "1920 × 1080, 60 Hz", "3 %", "Living room TV: desktop"):
        check("shows " + want, any(want in (s or "") for s in shown))
    check("stands above", page.side["above"].get_active())
    check("the phone is its keyboard", page.phone.get_active())
    check("the state asks for nothing: %s" % calls, not calls)
    scrolled = scroller(win)
    if scrolled is not None:
        v = scrolled.get_vadjustment()
        v.set_value(v.get_upper())
        spin(300)
        render(win, os.path.join(OUT, "display-page-2.png"))

    page.scale.set_selected(0)
    page.mode.set_selected(1)
    page.margin.set_selected(3)
    page.side["left"].set_active(True)
    page.phone.set_active(False)
    check(
        "each choice is one request: %s" % calls,
        calls
        == [
            ["scale", "auto"],
            ["mode", "3840x2160@30"],
            ["margin", "5"],
            ["side", "left"],
            ["input", "off"],
        ],
    )
    calls.clear()
    # Unplugged: the mode wanted stays in the list.
    now["displays"] = dict(STATE, connected=[], scale=None)
    page.refresh()
    check("automatic size", page.scale.get_selected() == 0)
    check("the wanted mode stays", page.modes == ["auto", "1920x1080@60"])
    # An older duo-wc.
    now["displays"] = {"on_connect": "desk", "mirror": "both", "connected": []}
    page.refresh()
    check("an older duo-wc: rows off", not page.scale.get_sensitive())
    check("nothing asked: %s" % calls, not calls)
    return 1 if failures else 0


sys.exit(main())
