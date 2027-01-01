"""The quick menu's thick sliders: the whole bar is the handle, the icon is
inside its filled part. A tap or a sideways drag sets it; a finger that goes up
or down over it is the sheet's or the list's, and changes nothing (GtkScale
itself takes the touch as it comes down)."""

from gi.repository import Gtk

from . import slidemodel
from .widgets import set_icon

ICON_ROOM = 48  # px of fill under the icon; with less it is on the empty part


class ThickSlider(Gtk.Overlay):
    """`on_change(value)` for a finger's changes, never for set_value()."""

    def __init__(self, icon, label, on_change, lower=0, upper=100):
        super().__init__()
        self.add_css_class("thick")
        self.set_hexpand(True)
        self.on_change = on_change
        self._quiet = False
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lower, upper, 1)
        self.scale.set_draw_value(False)
        self.scale.set_can_focus(False)
        self.scale.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self.scale.set_tooltip_text(label)
        self.scale.connect("value-changed", self._changed)
        self.icon = Gtk.Image.new_from_icon_name(icon)
        self.icon.set_pixel_size(22)
        self.icon.set_halign(Gtk.Align.START)
        self.icon.set_valign(Gtk.Align.CENTER)
        self.icon.set_can_target(False)
        self.scale.set_can_target(False)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda *_a: setattr(self, "dragged", False))
        drag.connect("drag-update", self._drag)
        drag.connect("drag-end", self._let_go)
        drag.connect("cancel", lambda *_a: setattr(self, "dragged", None))
        self.dragged = None  # None: no finger on it, or one that is not its
        self.add_controller(drag)
        self.set_child(self.scale)
        self.add_overlay(self.icon)
        self._dress()

    def _drag(self, gesture, dx, dy):
        if self.dragged is None:
            return
        if not self.dragged:
            if max(abs(dx), abs(dy)) <= slidemodel.PUSH_STARTS:
                return
            if abs(dy) > abs(dx):
                self.dragged = None
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            self.dragged = True
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._set_at(gesture.get_start_point()[1] + dx)

    def _let_go(self, gesture, dx, _dy):
        dragged, self.dragged = self.dragged, None
        if dragged is False:
            self._set_at(gesture.get_start_point()[1] + dx)  # a tap

    def _set_at(self, x):
        adj = self.scale.get_adjustment()
        part = min(1.0, max(0.0, x / (self.get_width() or 1)))
        self.scale.set_value(round(adj.get_lower() + part * (adj.get_upper() - adj.get_lower())))

    def _changed(self, _scale):
        self._dress()
        if not self._quiet:
            self.on_change(self.scale.get_value())

    def _dress(self):
        """The icon's colour by what is under it, and round ends for a full
        bar (its fill has tighter corners on the open side)."""
        adj = self.scale.get_adjustment()
        part = (adj.get_value() - adj.get_lower()) / ((adj.get_upper() - adj.get_lower()) or 1)
        width = self.scale.get_width() or 480
        for css, on in (("low", part * width < ICON_ROOM), ("full", part > 0.97)):
            if on != self.has_css_class(css):
                (self.add_css_class if on else self.remove_css_class)(css)

    def set_value(self, value):
        self._quiet = True
        self.scale.set_value(value)
        self._quiet = False

    def get_value(self):
        return self.scale.get_value()

    def set_icon(self, name):
        set_icon(self.icon, name)
