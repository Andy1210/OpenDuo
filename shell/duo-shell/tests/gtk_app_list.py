"""The app list's letters: each one shown puts its own section at the top,
wherever across the index the finger lands. Run: tests/run-gtk.sh
tests/gtk_app_list.py
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fakeshell  # noqa: E402
from fakeshell import Gtk, Monitor, Shell, dress, spin  # noqa: E402

from duoshell import launcher  # noqa: E402

fakeshell.no_layer_shell(launcher)
NAMES = ["Amberol", "Angelfish", "Calculator", "Calendar", "Calls", "Clocks", "Files", "Maps"]
NAMES += ["Papers", "Settings", "Software", "Text Editor", "Voicemail", "Weather"]
launcher.applist.installed_apps = lambda: [
    types.SimpleNamespace(name=n, short=n, icon=None, app_id=n + ".desktop", fields=[n.lower()])
    for n in NAMES
]


def run(app):
    grid = launcher.AppGrid(app, Shell(), Monitor())
    grid.set_default_size(538, 757)
    grid.populate()
    grid.set_view("list")
    grid.present()
    spin(1500)
    adj = grid.list_scroll.get_vadjustment()
    shown = [k for k, label in grid.index_labels.items() if label.get_visible()]
    assert shown == sorted({n[0] for n in NAMES}), shown
    _ok, strip = grid.index.compute_bounds(grid)
    assert strip.get_x() + strip.get_width() >= grid.get_width() - 1, "a gap at the edge"
    for letter in [*shown, *reversed(shown)]:
        _ok, at = grid.index_labels[letter].compute_bounds(grid.index)
        grid._scrub_to(at.get_y() + at.get_height() / 2)
        spin(200)
        # The scroll position against the header's place: under broadway with
        # no viewer no frame comes to move the rows themselves.
        _ok, head = grid.list_headers[letter].compute_bounds(grid.listbox)
        off = adj.get_value() - head.get_y()
        assert abs(off) < 1.5, "%s is %.0f px off the top" % (letter, off)
        assert grid.bubble.get_label() == letter
    print("ok")
    grid.destroy()


Gtk.init()
dress()
app = Gtk.Application(application_id="org.duo2os.TestAppList")
app.register(None)
run(app)
