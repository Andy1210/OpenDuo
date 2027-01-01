"""One of a few choices, each a small picture with its name (Appearance)."""

import math

from gi.repository import Gtk


class Choices(Gtk.Box):
    """`options`: (value, name, picture widget); `on_pick(value)` for the
    user's own choice, never for show()."""

    def __init__(self, options, on_pick):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, homogeneous=True)
        self.set_margin_top(6)
        self.set_margin_bottom(6)
        self.set_margin_start(6)
        self.set_margin_end(6)
        self.on_pick = on_pick
        self.quiet = False
        self.buttons = {}
        first = None
        for value, name, picture in options:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            picture.set_halign(Gtk.Align.CENTER)
            label = Gtk.Label(label=name, wrap=True, justify=Gtk.Justification.CENTER)
            label.set_vexpand(True)
            label.set_valign(Gtk.Align.START)
            box.append(picture)
            box.append(label)
            button = Gtk.ToggleButton(child=box)
            button.add_css_class("choice")
            button.update_property([Gtk.AccessibleProperty.LABEL], [name])
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", self._toggled, value)
            self.append(button)
            self.buttons[value] = button

    def _toggled(self, button, value):
        if button.get_active() and not self.quiet:
            self.on_pick(value)

    def show(self, value):
        self.quiet = True
        self.buttons[value].set_active(True)
        self.quiet = False

    def value(self):
        return next(v for v, b in self.buttons.items() if b.get_active())


def swatch(colour, ground):
    """A palette: its accent on its ground."""
    area = Gtk.DrawingArea(content_width=48, content_height=48)

    def draw(_area, ctx, w, h):
        for rgb, r in ((ground, 24), (colour, 15)):
            ctx.set_source_rgb(*rgb)
            ctx.arc(w / 2, h / 2, r, 0, 2 * math.pi)
            ctx.fill()

    area.set_draw_func(draw)
    return area


def bar_picture(mode, colours):
    """The two panels with their top bars: a line for the clock at the left,
    dots for the status icons at the right (`colours` as in dock_picture)."""
    area = Gtk.DrawingArea(content_width=72, content_height=56)

    def draw(_area, ctx, w, h):
        panel, bar, mark = colours()
        pw = (w - 6) / 2
        for i, side in enumerate(("left", "right")):
            x = i * (pw + 6)
            ctx.set_source_rgb(*panel)
            ctx.rectangle(x, 0, pw, h)
            ctx.fill()
            if mode in ("left", "right") and mode != side:
                continue
            ctx.set_source_rgb(*bar)
            # the long one goes on over the hinge
            left = x - (6 if mode == "split" and i else 0)
            ctx.rectangle(left, 0, x + pw - left, 10)
            ctx.fill()
            ctx.set_source_rgb(*mark)
            if mode != "split" or side == "left":
                ctx.rectangle(x + 4, 4, 9, 2.5)
                ctx.fill()
            if mode != "split" or side == "right":
                for k in range(3):
                    ctx.arc(x + pw - 5 - 5.5 * k, 5.2, 1.6, 0, 2 * math.pi)
                    ctx.fill()

    area.set_draw_func(draw)
    return area


def dock_picture(mode, colours):
    """The two panels with their docks: `colours()` gives (panel, dock, app)
    as rgb, asked at each drawing."""
    area = Gtk.DrawingArea(content_width=72, content_height=56)

    def draw(_area, ctx, w, h):
        panel, dock, app = colours()
        pw = (w - 6) / 2
        for i in range(2):
            x = i * (pw + 6)
            ctx.set_source_rgb(*panel)
            ctx.rectangle(x, 0, pw, h)
            ctx.fill()
            if mode == ("right", "left")[i]:
                continue
            ctx.set_source_rgb(*dock)
            # the shared one goes on over the hinge
            left = x + (-6 if mode == "shared" and i else 4)
            right = x + pw - (0 if mode == "shared" and not i else 4)
            ctx.rectangle(left, h - 14, right - left, 10)
            ctx.fill()
            count = 3 if mode != "separate" or i else 2
            ctx.set_source_rgb(*app)
            for k in range(count):
                cx = left + (right - left) * (k + 1) / (count + 1)
                if mode == "separate" and i:
                    ctx.rectangle(cx - 2.5, h - 11.5, 5, 5)
                else:
                    ctx.arc(cx, h - 9, 2.8, 0, 2 * math.pi)
                ctx.fill()

    area.set_draw_func(draw)
    return area
