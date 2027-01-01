"""Settings' start under GTK 4 + libadwaita (tests/run-gtk.sh): the window
builds only the page it shows, every other one at its first opening, once,
and closing does not build the rest. Prints how long the start took and how
long building every page takes (this machine's numbers, for comparison)."""

import os
import sys
import time

os.environ["DUO_SETTINGS_FAKE_ABOUT"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402
from gtk_battery_page import spin  # noqa: E402


def main():
    from duosettings import main as dmain
    from duosettings import pages  # noqa: F401  (its import is not the start's)

    failures = []

    def check(what, ok):
        if not ok:
            failures.append(what)

    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    state = {}

    def activate(a):
        t = time.monotonic()
        state["win"] = dmain.Window(a)
        state["start"] = time.monotonic() - t
        state["win"].present()

    app.connect("activate", activate)
    app.register(None)
    app.activate()
    spin(300)
    win = state["win"]
    check("one page at the start, not %d" % len(win.built), len(win.built) == 1)
    n = len(win.page_classes)
    check("more than one page is listed", n > 1)
    check("a row each", win.list.get_row_at_index(n - 1) is not None)
    check("and no more", win.list.get_row_at_index(n) is None)

    check("a tag opens its page", win.open_tag("rotation"))
    check("the tag's page is current", win.current.get_tag() == "RotationPage")
    check("only that one was built", len(win.built) == 2)
    first = win.current
    check("the full tag too, any case", win.open_tag("ROTATIONPAGE"))
    check("the page is kept", win.current is first and len(win.built) == 2)
    check("an unknown tag opens nothing", not win.open_tag("nosuch"))

    # A tapped row opens its own page.
    row = win.list.get_row_at_index(n - 1)
    win.list.emit("row-activated", row)
    check("a row opens its page", win.current.get_tag() == win.page_classes[-1].__name__)

    # The search leaves the pages it finds, each group rounded anew.
    win.search.set_text("tether")
    spin(400)
    left = [r for r in win._rows() if r.get_mapped() and r.get_child_visible()]
    check("one row for tether: %d" % len(left), len(left) == 1)
    check("both ends of it", left and left[0].has_css_class("first"))
    check("and its last", left and left[0].has_css_class("last"))
    win.search.emit("activate")
    check("Enter opens the first", win.current.get_tag() == "HotspotPage")
    win.search.emit("stop-search")
    spin(400)
    check("Escape shows them all", len([r for r in win._rows() if win._found(r)]) == n)
    check("nothing asks for the keyboard", not win.search.get_focusable())

    built = len(win.built)
    win._closing(win)
    check("closing builds nothing", len(win.built) == built)
    t = time.monotonic()
    check("every page builds", len(win.pages) == n)
    print(
        "start %.0f ms; the other %d pages %.0f ms"
        % (state["start"] * 1000, n - built, (time.monotonic() - t) * 1000)
    )
    for f in failures:
        print("FAIL", f)
    print("ok" if not failures else "%d failed" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
