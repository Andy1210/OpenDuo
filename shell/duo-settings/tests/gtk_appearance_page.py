"""The Appearance page under GTK 4 + libadwaita (tests/run-gtk.sh
tests/gtk_appearance_page.py): laid out at one panel's size, its text
checked, the look's choices written to look.conf, a broken file shown as the
defaults, the style sent to duo-appearance (a stand-in: nothing is applied),
the two times shown only for Automatic. Pictures to $OUT, the list of pages
too, in the palette of $PALETTE."""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gio, Gtk  # noqa: E402
from gtk_battery_page import render, spin, texts  # noqa: E402

OUT = os.environ.get("OUT", "/tmp")


def main():
    os.environ["HOME"] = tempfile.mkdtemp()
    from duosettings import appearancepage, look, theme
    from duosettings import main as dmain

    calls = []
    appearancepage.run_async = lambda argv, done=None: calls.append(argv)
    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    failures, st = [], {}

    def activate(a):
        colours, rules = dmain.dress({"palette": "green"}, light=False)
        a.resize_text = lambda: rules.load_from_string(look.scaled(dmain.CSS, look.load()["text"]))
        a.recolour = lambda: (
            colours.load_from_string(theme.colours_css(look.load()["palette"])),
            st["win"].look_changed(),
        )
        # No client draws broadway's frames: a transition would never end. The
        # phone's font.
        Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
        Gtk.Settings.get_default().set_property("gtk-font-name", "Cantarell 11")
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        win = dmain.Window(a)
        win.set_default_size(538, 757)
        win.present()
        st["win"] = win

    app.connect("activate", activate)
    app.register(None)
    app.activate()
    spin(800)
    win = st["win"]
    if not win.open_tag("appearance"):
        failures.append("duo-settings appearance does not open the page")
    page = win.current
    spin(600)
    t = texts(win)
    for want in ("Appearance", "Style", "Dark", "the lock screen", "Android apps"):
        if not any(want in (s or "") for s in t):
            failures.append("missing: " + want)
    strips = {"palette": page.palette, "icons": page.icons, "dock": page.docks}
    for key, strip in strips.items():
        if tuple(strip.buttons) != look.CHOICES[key]:
            failures.append("%s offers %s" % (key, list(strip.buttons)))
        if strip.value() != look.DEFAULT[key]:
            failures.append("%s shows %s without a file" % (key, strip.value()))
        for value in (*look.CHOICES[key], look.DEFAULT[key]):
            strip.buttons[value].set_active(True)
            if look.load() != dict(look.DEFAULT, **{key: value}):
                failures.append("%s %s saved as %r" % (key, value, look.load()))
    with open(look.config_path(), "w") as f:
        f.write("icons = triangle\n\x00palette")
    page.shown()
    if any(strip.value() != look.DEFAULT[key] for key, strip in strips.items()):
        failures.append("a broken file is not the defaults")
    palette = os.environ.get("PALETTE", "green")
    page.palette.buttons[palette].set_active(True)
    page.icons.buttons[os.environ.get("ICONS", "circle")].set_active(True)
    spin(1500)
    render(win, os.path.join(OUT, "appearance-%s.png" % palette))
    win.split.set_show_content(False)
    spin(1500)
    render(win, os.path.join(OUT, "settings-%s.png" % palette))
    win.open_tag("appearance")
    spin(600)
    if page.light.get_visible() or page.dark.get_visible():
        failures.append("the times show for Dark")
    page.style.set_selected(2)
    spin(300)
    if not (page.light.get_visible() and page.dark.get_visible()):
        failures.append("the times do not show for Automatic")
    if not calls or calls[-1] != [
        "duo-appearance",
        "set",
        "auto",
        "--light-from",
        "07:00",
        "--dark-from",
        "19:00",
    ]:
        failures.append("Automatic sent %r" % (calls[-1:],))
    page.dark.set_selected(4)  # 20:00
    spin(200)
    if calls[-1][-1] != "20:00":
        failures.append("Dark from sent %r" % calls[-1])
    page.style.set_selected(1)
    spin(200)
    if calls[-1][2] != "light" or page.light.get_visible():
        failures.append("Light: %r, times visible %s" % (calls[-1], page.light.get_visible()))
    page.text.set_selected(2)
    spin(200)
    page.motion.set_active(True)
    spin(200)
    now = look.load()
    if (now["text"], now["motion"]) != ("larger", "less") or calls[-2:] != [["duo-appearance"]] * 2:
        failures.append("text and motion: %r, sent %r" % (now, calls[-2:]))
    Gtk.Settings.get_default().set_property("gtk-xft-dpi", int(96 * 1.3 * 1024))
    spin(1200)
    render(win, os.path.join(OUT, "appearance-larger.png"))
    page.tour.emit("activated")
    if not os.path.exists(os.path.join(os.path.dirname(look.config_path()), "show-tour")):
        failures.append("the gestures were not asked for")
    for f in failures:
        print("FAIL", f)
    print("appearance page: %s" % ("ok" if not failures else "%d failures" % len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
