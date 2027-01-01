"""The home screen and the dock under GTK 4 (tests/run-gtk.sh): a full page
with two-line names fits both a portrait and a landscape panel; every app of
the dock has its button, whole and as the two halves of the shared one, the
icons clear of the hinge; the second card is the next event, else the
battery. Exit code 0 when everything holds."""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fakeshell  # noqa: E402
from fakeshell import APPS, Gtk, Info, Monitor, Shell, dress, spin  # noqa: E402

from duoshell import dock, home  # noqa: E402

fakeshell.no_layer_shell(dock, home)
failures = []


def check(what, ok):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def buttons(pill):
    out, child = [], pill.row.get_first_child()
    while child is not None:
        out.append(child)
        child = child.get_next_sibling()
    if pill.grid_button is not None and pill.grid_button not in out:
        out.append(pill.grid_button)  # too many apps: it stands beside them
    return out


def main():
    Gtk.init()
    dress()
    app = Gtk.Application(application_id="org.duo2os.ShellTest")
    app.register(None)
    infos = {"%s.desktop" % i: Info("Network Diagnostics %s" % n, i) for n, i in APPS}
    ids = list(infos)[:12]
    shell = Shell()
    shell.app_index = lambda: ({}, infos)
    shell.home_layout = {"DSI-1": [ids], "DSI-2": [ids]}
    shell.weather = None
    shell.agenda = type("A", (), {"event": None})()

    # Names that need two lines in a narrow cell and one in a wide cell: the
    # page's least height must not depend on its width (GTK warned "Trying to
    # measure ... for height of 676, but it needs at least 697").
    edge = {"%d.desktop" % i: Info("Firefox ESR", "x") for i in range(12)}
    shell.app_index = lambda: ({}, edge)
    shell.home_layout = {"DSI-1": [list(edge)]}
    page = home.HomeScreen(app, shell, Monitor())
    page.set_default_size(538, 757)
    page.present()
    spin(500)
    heights = {page.base.measure(Gtk.Orientation.VERTICAL, w)[:2] for w in (-1, 400, 538)}
    check("one height at every width: %s" % heights, len(heights) == 1)
    page.destroy()
    shell.app_index = lambda: ({}, infos)
    shell.home_layout = {"DSI-1": [ids], "DSI-2": [ids]}

    for name, w, h in (("portrait", 538, 757), ("landscape", 757, 538)):
        page = home.HomeScreen(app, shell, Monitor("DSI-1", w, h))
        page.set_default_size(w, h)
        page.present()
        spin(500)
        least = page.base.measure(Gtk.Orientation.VERTICAL, w)[0]
        wide = page.base.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        check("%s: %d x %d px fit %d x %d" % (name, wide, least, w, h), least <= h and wide <= w)
        check("%s: the battery" % name, page.second == "battery")
        check("its card", page.second_card.main.get_label() == "82%")
        now = time.time()
        shell.agenda.event = {
            "title": "Dentist", "start": now + 60, "end": now + 660, "all_day": False,
        }  # fmt: skip
        page.update_widgets()
        check("then the event", page.second_card.main.get_label() == "Dentist")
        shell.agenda.event = None
        page.destroy()

    pinned = ids[:9]
    shell.pinned_on = lambda _output: pinned
    seen = []
    for side in ("whole", "left", "right"):
        pill = dock.Dock(app, shell, Monitor())
        pill.set_default_size(538, -1)
        pill.show_dock("home", side)
        spin(500)
        names = [b.get_tooltip_text() for b in buttons(pill)]
        if side == "whole":
            check("whole: %d apps and Apps" % len(pinned), len(names) == 10)
            ok, at = pill.grid_button.compute_bounds(pill.pill)
            inside = ok and at.get_x() + at.get_width() <= pill.pill.get_width()
            check("whole: Apps stays in reach", inside)
        else:
            seen += names
        width = 522 if side != "whole" else 506
        ok, inside = pill.scroll.compute_bounds(pill.pill)
        gap = (
            inside.get_x()
            if side == "right"
            else pill.pill.get_width() - (inside.get_x() + inside.get_width())
        )
        if side != "whole":
            check("%s: %d px clear of the hinge" % (side, gap), ok and gap >= 20)
        check("%s: %d px high" % (side, pill.pill.get_height()), pill.pill.get_height() == 86)
        check("%s: scrolls, never wider" % side, pill.pill.measure(0, -1)[0] <= width)
        pill.show_dock("peek", side)
        spin(300)
        tall = pill.pill.measure(1, -1)[0]
        check("%s: %d px within duo-wc's 84" % (side, tall), tall + dock.MARGIN[1] <= 84)
        pill.destroy()
    check("the halves have them all", len(seen) == 10 and len(set(seen)) == 10)
    print("ok" if not failures else "%d failed" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
