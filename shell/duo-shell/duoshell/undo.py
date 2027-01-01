"""A last step taken back: after a notification is closed, an icon leaves the
home screen or the dock, a small pill at the bottom of that panel says so for
a few seconds, with an Undo button. One at a time on the whole phone: the next
one, the pill's time or a dark screen settles the one before.
"""

from gi.repository import GLib, Gtk, Pango
from gi.repository import Gtk4LayerShell as LayerShell

from .i18n import _

SHOW_MS = 5000
OVER_MENU = 44  # px from the panel's bottom edge: over the quick menu's handle
OVER_DOCK = 112


class Pill(Gtk.Window):
    def __init__(self, app, monitor, text, margin, on_undo):
        super().__init__(application=app)
        self.add_css_class("duo-undo")
        self.set_decorated(False)
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-undo")
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        LayerShell.set_monitor(self, monitor)
        LayerShell.set_anchor(self, LayerShell.Edge.BOTTOM, True)
        LayerShell.set_margin(self, LayerShell.Edge.BOTTOM, margin)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        LayerShell.set_exclusive_zone(self, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.add_css_class("undo-pill")
        label = Gtk.Label(label=text, xalign=0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(34)
        label.set_hexpand(True)
        self.button = Gtk.Button(label=_("Undo"))
        self.button.set_can_focus(False)
        self.button.connect("clicked", lambda _b: on_undo())
        box.append(label)
        box.append(self.button)
        self.set_child(box)


class Undo:
    def __init__(self, app, monitor_named):
        self.app = app
        self.monitor_named = monitor_named
        self.pill = None
        self.timer = None
        self.back = self.settled = None

    def offer(self, output, text, back, settled=None, margin=OVER_DOCK):
        """`back()` if the user wants it back, else `settled()`, one of them
        once."""
        self.settle()
        self.back, self.settled = back, settled
        monitor = self.monitor_named(output)
        if monitor is None:
            self.settle()
            return
        # A new surface each time: above what opened since the last one.
        self.pill = Pill(self.app, monitor, text, margin, self.undo)
        self.pill.present()
        self.timer = GLib.timeout_add(SHOW_MS, self.settle)

    def _close(self):
        back, settled = self.back, self.settled
        self.back = self.settled = None
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.pill is not None:
            self.pill.destroy()
            self.pill = None
        return back, settled

    def undo(self):
        back, _settled = self._close()
        if back is not None:
            back()

    def settle(self):
        """It stays as it is now."""
        _back, settled = self._close()
        if settled is not None:
            settled()
        return False
