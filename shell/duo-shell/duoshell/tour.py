"""The gestures, shown once at the first start and again from Settings: a card
in the middle of the panel with a small moving picture per gesture
(tourmodel.py). The screen under it stays in use: the gesture can be tried at
once, and doing it goes on to the next one.
"""

import math
import os

import cairo
from gi.repository import GLib, Gtk
from gi.repository import Gtk4LayerShell as LayerShell

from . import look, tourmodel
from .i18n import _

DONE_MS = 900  # a gesture done: its tick, then the next page
W, H = 300, 196


def words(page):
    return {
        "home": (
            _("Home"),
            _(
                "Swipe up from the bottom edge. On the home screen the same swipe opens all apps, "
                "a slow short one shows the dock."
            ),
        ),
        "recent": (_("Running apps"), _("Swipe up and hold.")),
        "move": (
            _("To the other display"),
            _(
                "Swipe up, then flick to the side. Let go on the sign at the hinge for both displays."
            ),
        ),
        "back": (_("Back"), _("Swipe in from the left or the right edge.")),
        "quick": (_("Quick menu"), _("Swipe down from the top edge.")),
        "hold": (
            _("Hold an app"),
            _("Its menu opens it on the other display, as a small window or as a pair."),
        ),
    }[page]


def rounded(ctx, x, y, w, h, r):
    r = max(0.0, min(r, w / 2, h / 2))
    ctx.new_sub_path()
    for cx, cy, a in (
        (x + w - r, y + r, -0.5),
        (x + w - r, y + h - r, 0),
        (x + r, y + h - r, 0.5),
        (x + r, y + r, 1),
    ):
        ctx.arc(cx, cy, r, a * math.pi, (a + 0.5) * math.pi)
    ctx.close_path()


def paint(ctx, scene, roles):
    """The scene in W x H px."""

    def colour(role, alpha=1.0):
        ctx.set_source_rgba(*look.rgb(roles[role]), alpha)

    pw, ph, gap = 138, 184, 8
    left, top = (W - 2 * pw - gap) / 2, (H - ph) / 2

    def at(x, y):
        return left + x * pw + (gap if x >= 1 else gap * max(0, x - 0.5) * 2), top + y * ph

    for panel in (0, 1):
        x = left + panel * (pw + gap)
        rounded(ctx, x, top, pw, ph, 12)
        colour("bg")
        ctx.fill_preserve()
        colour("outline")
        ctx.set_line_width(1)
        ctx.stroke()
    ctx.save()
    for panel in (0, 1):
        rounded(ctx, left + panel * (pw + gap) + 1, top + 1, pw - 2, ph - 2, 11)
    ctx.clip()
    if scene["apps"]:
        for i in range(12):
            x = left + pw * (0.5 + 0.213 * (i % 4 - 1.5))
            y = top + ph * (0.3 + 0.19 * (i // 4))
            ctx.arc(x, y, 9.5, 0, 2 * math.pi)
            colour("card_pressed", scene["apps"])
            ctx.fill()
    if scene["cards"]:
        ctx.save()
        ctx.rectangle(left, top, pw, ph)  # this display's own
        ctx.clip()
        for side in (-1, 1):
            x, y = left + pw * (0.5 + side * 0.64), top + ph * 0.44
            rounded(ctx, x - 0.275 * pw, y - 0.275 * ph, 0.55 * pw, 0.55 * ph, 9)
            colour("card_raised", scene["cards"])
            ctx.fill()
        ctx.restore()
    if scene["window"]:
        wx, wy, ww, wh = scene["window"]
        x, y = at(wx, wy)
        w, h = ww * pw, wh * ph
        rounded(ctx, x, y, w, h, 11)
        colour("card_pressed")
        ctx.fill()
        for i, share in enumerate((0.5, 0.78, 0.66)):
            rounded(ctx, x + w * 0.1, y + h * (0.12 + 0.11 * i), w * share, h * 0.045, h)
            colour("accent" if i == 0 else "faint")
            ctx.fill()
    if scene["sheet"]:
        h = scene["sheet"] * ph * 0.72
        rounded(ctx, left, top + h - ph, pw, ph, 12)
        colour("sheet")
        ctx.fill()
        for i in range(4):
            x = left + 10 + (i % 2) * (pw / 2 - 6)
            rounded(ctx, x, top + h - 92 + (i // 2) * 34, pw / 2 - 14, 27, 13)
            colour("accent" if i in (0, 3) else "card_raised")
            ctx.fill()
    if scene["menu"]:
        x, y = at(0.22, 0.14)
        ctx.push_group()
        rounded(ctx, x, y, pw * 0.62, ph * 0.36, 9)
        colour("card_raised")
        ctx.fill_preserve()
        colour("outline")
        ctx.stroke()
        for i, share in enumerate((0.34, 0.44, 0.38)):
            rounded(ctx, x + 10, y + 12 + 18 * i, pw * share, 6, 3)
            colour("text" if i == 0 else "dim")
            ctx.fill()
        ctx.pop_group_to_source()
        ctx.paint_with_alpha(scene["menu"])
    ctx.restore()
    if scene["arrow"]:
        x, y = at(0.1, 0.55)
        ctx.arc(x, y, 13 * scene["arrow"], 0, 2 * math.pi)
        colour("accent", scene["arrow"])
        ctx.fill()
        colour("on_accent", scene["arrow"])
        ctx.set_line_width(2.4)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.move_to(x + 2.5, y - 5)
        ctx.line_to(x - 2.5, y)
        ctx.line_to(x + 2.5, y + 5)
        ctx.stroke()
    if scene["finger"]:
        fx, fy, press = scene["finger"]
        if press > 0:
            x, y = at(fx, fy)
            ctx.arc(x, y, 15 - 3 * press, 0, 2 * math.pi)
            colour("text", 0.28 * press)
            ctx.fill()
            ctx.arc(x, y, 8, 0, 2 * math.pi)
            colour("text", 0.92 * press)
            ctx.fill()


class Tour(Gtk.Window):
    def __init__(self, app, shell, monitor):
        super().__init__(application=app)
        self.shell = shell
        self.monitor = monitor
        self.page = 0
        self.began = None
        self.tick = self.timer = None
        self.still = True  # the picture rests
        self.add_css_class("duo-tour")
        self.set_decorated(False)
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-tour")
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        LayerShell.set_monitor(self, monitor)  # no edge: in the middle
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        LayerShell.set_exclusive_zone(self, -1)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("tour-card")
        self.picture = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.picture.set_content_width(W)
        self.picture.set_content_height(H)
        self.picture.set_draw_func(self._draw)
        self.title = Gtk.Label(xalign=0)
        self.title.add_css_class("tour-title")
        self.text = Gtk.Label(xalign=0, yalign=0, wrap=True)
        self.text.add_css_class("tour-text")
        self.text.set_max_width_chars(20)  # the picture's width decides
        self.text.set_lines(4)
        # Room for the longest text: the card keeps its size.
        scale = look.TEXT_SCALE[shell.look["text"]]
        self.text.set_size_request(-1, round(80 * scale))
        self.count = Gtk.Label(hexpand=True, xalign=0)
        self.count.add_css_class("tour-count")
        self.skip = Gtk.Button(label=_("Skip"))
        self.next = Gtk.Button(label=_("Next"))
        self.next.add_css_class("go")
        self.skip.connect("clicked", lambda _b: self.finish())
        self.next.connect("clicked", lambda _b: self.forward())
        row = Gtk.Box(spacing=8)
        for child in (self.count, self.skip, self.next):
            child.set_can_focus(False)
            row.append(child)
        for child in (self.picture, self.title, self.text, row):
            card.append(child)
        self.set_child(card)
        self.show_page(0)

    def name(self):
        return tourmodel.PAGES[self.page]

    def show_page(self, page):
        self._stop()
        self.page = page
        title, text = words(self.name())
        self.title.set_label(title)
        self.title.remove_css_class("done")
        self.text.set_label(text)
        last = page == len(tourmodel.PAGES) - 1
        self.count.set_label("%d / %d" % (page + 1, len(tourmodel.PAGES)))
        self.skip.set_visible(not last)
        self.next.set_label(_("Done") if last else _("Next"))
        self.picture.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.began = None
        self.still = not self.get_settings().get_property("gtk-enable-animations")
        if not self.still:
            self.tick = self.picture.add_tick_callback(self._step)
        self.picture.queue_draw()

    def _step(self, _widget, clock):
        now = clock.get_frame_time() / 1000.0
        if self.began is None:
            self.began = now
        self.at = (now - self.began) / tourmodel.STEP_MS
        self.picture.queue_draw()
        if self.at >= tourmodel.PASSES - 1 + tourmodel.REST:
            self.tick, self.still = None, True
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _draw(self, _area, ctx, _w, _h):
        t = tourmodel.REST if self.still else (0.0 if self.began is None else self.at % 1.0)
        roles = look.colours(self.shell.look["palette"], self.shell.look["light"])
        paint(ctx, tourmodel.scene(self.name(), t), roles)

    def _stop(self):
        if self.tick is not None:
            self.picture.remove_tick_callback(self.tick)
            self.tick = None
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def swiped(self, edge, kind):
        """An edge swipe went to the shell: the page's own one?"""
        if self.timer is None and tourmodel.did(self.name(), edge, kind):
            self.title.set_label("✓  " + words(self.name())[0])
            self.title.add_css_class("done")
            self.timer = GLib.timeout_add(DONE_MS, self._went)

    def _went(self):
        self.timer = None
        self.forward()
        return False

    def forward(self):
        if self.page + 1 < len(tourmodel.PAGES):
            self.show_page(self.page + 1)
        else:
            self.finish()

    def finish(self):
        """Seen to its end or skipped: not by itself again."""
        try:
            tourmodel.remember()
        except OSError as e:
            print("duo-shell: tour: %s" % e, flush=True)
        self.close_tour()

    def close_tour(self):
        self._stop()
        self.shell.tour = None
        self.destroy()


def asked():
    """Settings' button; the file is its one message."""
    try:
        os.unlink(tourmodel.ask_path())
        return True
    except OSError:
        return False
