"""The gestures' card (tour.py): every page drawn, a gesture done goes on,
the end is remembered. Run: tests/run-gtk.sh tests/gtk_tour.py"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()

import fakeshell  # noqa: E402
from fakeshell import Gtk, Monitor, Shell, dress, picture, spin  # noqa: E402

from duoshell import look, tour, tourmodel  # noqa: E402

fakeshell.no_layer_shell(tour)
OUT = os.environ.get("OUT", "/tmp")
dress()
app = Gtk.Application(application_id="org.duo2os.TourTest")
app.register(None)
shell = Shell()
shell.look = dict(
    look.DEFAULT, light=os.environ.get("STYLE") == "light", text=os.environ.get("TEXT") or "normal"
)
card = shell.tour = tour.Tour(app, shell, Monitor())
card.present()
spin(300)
assert card.tick is not None, "the picture moves"
Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
for i, page in enumerate(tourmodel.PAGES):
    card.show_page(i)
    spin(150)
    assert card.tick is None, "less motion: it stands"
    picture(card, os.path.join(OUT, "tour-%d.png" % i))
card.show_page(0)
card.swiped("top", "down")
assert card.timer is None, "another gesture"
card.swiped("bottom", "home")
spin(tour.DONE_MS + 300)
assert card.name() == "recent"
for _i in range(5):
    assert tourmodel.wanted()
    card.forward()
assert shell.tour is None and not tourmodel.wanted()
print("ok")
