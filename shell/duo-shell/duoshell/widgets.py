"""Small GTK pieces the shell's surfaces share."""

from gi.repository import Gdk, Gio, Graphene, Gtk

from . import look, plate
from . import swipe as swipelogic

_plates = None


def plates():
    """The shell's one keeper of app icons on their plates (plate.py)."""
    global _plates
    if _plates is None:
        _plates = plate.Plates(look.now())
    return _plates


def app_plate(info, size):
    """The icon of an app (its Gio.AppInfo, or None) in the user's shape."""
    return plates().app(info.get_icon() if info is not None else None, size)


class Swipeable(Gtk.Box):
    """A box that follows a finger sideways (and, if `up`, upwards) and is
    dismissed when let go far enough (`on_dismiss()`); a touch that hardly
    moved is a tap (`on_tap()`). The picture moves (a snapshot translation),
    the layout does not. A vertical drag that is not a dismissal is given up,
    so a scrolled list around it still scrolls."""

    def __init__(self, on_dismiss, on_tap=None, up=False, **kwargs):
        super().__init__(**kwargs)
        self.on_dismiss = on_dismiss
        self.on_tap = on_tap
        self.up = up
        self.dx = 0.0
        self.dy = 0.0
        self.axis = None
        drag = Gtk.GestureDrag()
        drag.set_touch_only(False)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)

    def _update(self, gesture, dx, dy):
        if self.axis is None:
            self.axis = swipelogic.decide(dx, dy, self.up)
            if self.axis == "deny":
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            if self.axis is not None:
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        if self.axis == "x":
            self.dx, self.dy = dx, 0.0
        elif self.axis == "y":
            self.dx, self.dy = 0.0, min(0.0, dy)
        else:
            return
        self.set_opacity(swipelogic.opacity(self.dx, self.dy, self.get_width() or 300))
        self.queue_draw()

    def _end(self, _gesture, dx, dy):
        axis, self.axis = self.axis, None
        verdict = swipelogic.release(axis, dx, dy, self.get_width() or 300, self.get_height() or 80)
        self.dx = self.dy = 0.0
        self.set_opacity(1.0)
        self.queue_draw()
        if verdict == "dismiss":
            self.on_dismiss()
        elif verdict == "tap" and self.on_tap is not None:
            self.on_tap()

    def do_snapshot(self, snapshot):
        if self.dx or self.dy:
            snapshot.save()
            snapshot.translate(Graphene.Point().init(self.dx, self.dy))
            Gtk.Box.do_snapshot(self, snapshot)
            snapshot.restore()
        else:
            Gtk.Box.do_snapshot(self, snapshot)


def _gicon(icon):
    """A notifystore icon tuple as a Gio.Icon the theme has, or None."""
    kind, value = icon
    if kind == "desktop":
        try:
            info = Gio.DesktopAppInfo.new(value.removesuffix(".desktop") + ".desktop")
        except TypeError:
            return None
        return info.get_icon() if info is not None else None
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if kind == "name" and theme.has_icon(value):
        return Gio.ThemedIcon.new(value)
    return None


def icon_image(icon, size, fallback="dialog-information-symbolic"):
    """A Gtk.Image for a notifystore icon tuple."""
    image = None
    if icon is not None:
        if icon[0] == "file" and plate.loadable(icon[1]):
            image = Gtk.Image.new_from_file(icon[1])
        else:
            gicon = _gicon(icon)
            image = Gtk.Image.new_from_gicon(gicon) if gicon is not None else None
    if image is None:
        image = Gtk.Image.new_from_icon_name(fallback)
    image.set_pixel_size(size)
    return image


def icon_plate(icon, size, fallback="dialog-information-symbolic"):
    """The same in the user's icon shape (a picture, a contact's photo, is cut
    to it)."""
    if icon is not None and icon[0] == "file" and plate.loadable(icon[1]):
        return plates().picture(icon[1], size)
    gicon = _gicon(icon) if icon is not None else None
    return plates().app(gicon or Gio.ThemedIcon.new(fallback), size)


def set_icon(image, name):
    """`image` shows the named icon. The one it has already is left alone:
    GTK draws the window again for the same name too, and the bars and the
    home screen are told their state every few seconds."""
    if image.get_icon_name() != name:
        image.set_from_icon_name(name)


def icon_button(icon, label, callback, css=None):
    button = Gtk.Button()
    button.set_child(Gtk.Image.new_from_icon_name(icon))
    button.set_tooltip_text(label)
    button.update_property([Gtk.AccessibleProperty.LABEL], [label])
    button.set_focus_on_click(False)
    button.set_can_focus(False)
    if css:
        button.add_css_class(css)
    button.connect("clicked", lambda _b: callback())
    return button
