"""An app's icon on its plate, as one texture per icon (look.py says which
shape and colour).

Each plate is drawn once, with cairo, at the panel's own pixels, on a thread
beside the main loop, and kept: a page or a list that moves draws a finished
picture, whatever the shape, and the first opening of the app grid does not
wait for a hundred SVG files. A change of the shape or the palette draws the
plates on screen anew; each shows its old picture until the new one is there.

The same file is in duo-shell and Duo Settings (its previews);
tests/test_look.py compares them.
"""

import math
import os
import queue
import stat
import threading
import weakref

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import look  # noqa: E402

FALLBACK = "application-x-executable"
# What an app names as its picture is any file: these are its limits.
MAX_BYTES = 20_000_000
MAX_PIXELS = 25_000_000  # unpacked, 100 MB for a moment
PICTURES = 48  # kept at once (covers, photos, screenshots)


def trace(ctx, shape, x, y, size):
    """The shape's outline as cairo's path."""
    ctx.new_path()
    if shape == "squircle":
        for px, py in look.superellipse(size):
            ctx.line_to(x + px, y + py)
        ctx.close_path()
        return
    r = look.corner(shape, size) or 0.0
    for cx, cy, turn in (
        (x + size - r, y + r, -1),
        (x + size - r, y + size - r, 0),
        (x + r, y + size - r, 1),
        (x + r, y + r, 2),
    ):
        ctx.arc(cx, cy, r, turn * math.pi / 2, (turn + 1) * math.pi / 2)
    ctx.close_path()


def measured(path):
    """A picture file's (w, h); ValueError for what is none, or too much to
    unpack (a pipe would hold whoever reads it for good)."""
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_BYTES:
        raise ValueError("no picture file, or too large")
    kind, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
    if kind is None:
        raise ValueError("no picture")
    if w * h > MAX_PIXELS and not kind.is_scalable():
        raise ValueError("%d x %d are too many pixels" % (w, h))
    return w, h


def loadable(path):
    try:
        measured(path)
        return True
    except (OSError, ValueError):
        return False


def stamp(path):
    """Another picture under the same name is another picture."""
    try:
        st = os.stat(path)
        return "%d:%d" % (st.st_mtime_ns, st.st_size)
    except OSError:
        return ""


def _pixbuf(file, px, cover=False):
    """The picture of a Gio.File in px x px: all of it, or (`cover`) its
    middle, filling the square."""
    path = file.get_path()  # None: one inside a program (a GResource)
    size = measured(path) if path is not None else None
    if not cover:
        return GdkPixbuf.Pixbuf.new_from_stream_at_scale(file.read(None), px, px, True, None)
    k = px / max(1, min(size))
    w, h = max(px, round(size[0] * k)), max(px, round(size[1] * k))
    pb = GdkPixbuf.Pixbuf.new_from_stream_at_scale(file.read(None), w, h, False, None)
    return pb.new_subpixbuf((w - px) // 2, (h - px) // 2, px, px)


def picture_of(file, px):
    """An icon's picture, for another program part to draw."""
    return _pixbuf(file, px)


def draw(file, shape, palette, px, symbolic=False, cover=False, light=False):
    """The plate as a cairo surface of px x px. `symbolic`: a one-colour icon,
    drawn in the text's colour; `cover`: a picture (a contact's photo) that
    fills the shape. Runs on any thread."""
    colours = look.colours(palette, light)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    ctx = cairo.Context(surface)
    if cover:
        trace(ctx, "rounded" if shape == "none" else shape, 0, 0, px)
        ctx.clip()
        Gdk.cairo_set_source_pixbuf(ctx, _pixbuf(file, px, cover=True), 0, 0)
        ctx.paint()
        return surface
    if shape != "none":
        trace(ctx, shape, 0, 0, px)
        ctx.set_source_rgb(*look.rgb(colours["plate"]))
        ctx.fill()
    inner = look.icon_size(shape, px)
    pb = _pixbuf(file, inner)
    x, y = (px - pb.get_width()) // 2, (px - pb.get_height()) // 2
    Gdk.cairo_set_source_pixbuf(ctx, pb, x, y)
    if symbolic:
        mask = ctx.get_source()
        ctx.set_source_rgb(*look.rgb(colours["text" if shape == "none" else "on_accent"]))
        ctx.mask(mask)
    else:
        ctx.paint()
    return surface


def texture_of(surface):
    surface.flush()
    return Gdk.MemoryTexture.new(
        surface.get_width(),
        surface.get_height(),
        Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        GLib.Bytes.new(bytes(surface.get_data())),
        surface.get_stride(),
    )


class Plate(Gtk.Image):
    """An app's icon on its plate, `size` logical px (Plates makes them)."""

    def __init__(self, source, size, shape=None):
        super().__init__()
        self.source = source  # (key, Gio.Icon or None, Gio.File or None)
        self.size = size
        self.shape = shape  # one of its own (Settings' previews), else the user's
        self.set_pixel_size(size)
        self.set_size_request(size, size)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)


class Plates:
    """Draws, keeps and hands out the plates of one program."""

    def __init__(self, prefs=None, scale=None):
        self.prefs = dict(prefs or look.DEFAULT)
        self.fixed_scale = scale
        self.kept = {}  # key -> Gdk.Texture
        self.waiting = {}  # key -> [weak Plate]
        self.live = weakref.WeakSet()
        self.work = queue.SimpleQueue()
        self.done = queue.SimpleQueue()
        self.thread = None

    # -- what a surface asks for --------------------------------------------------

    def app(self, icon, size, shape=None):
        """A widget with the plate of an app's Gio.Icon (None: a generic one)."""
        icon = icon or Gio.ThemedIcon.new(FALLBACK)
        return self._make((icon.to_string() or "icon:%d" % icon.hash(), icon, None), size, shape)

    def picture(self, path, size):
        """A widget with a picture file cut to the shape."""
        key = "picture:%s:%s" % (stamp(path), path)
        return self._make((key, None, Gio.File.new_for_path(path)), size)

    def _make(self, source, size, shape=None):
        plate = Plate(source, size, shape)
        self.live.add(plate)
        self._fill(plate)
        return plate

    def set_look(self, prefs):
        """The user's choice changed: every plate on screen follows."""
        old, self.prefs = self.prefs, dict(prefs)
        if any(old.get(k) != prefs.get(k) for k in ("icons", "palette", "light")):
            self.refresh()

    def refresh(self):
        """Draw them all anew (the look, the panels' scale, the apps' icons)."""
        self.kept.clear()
        for plate in list(self.live):
            self._fill(plate)

    def scale(self):
        if self.fixed_scale:
            return self.fixed_scale
        monitors = Gdk.Display.get_default().get_monitors()
        scales = [monitors.get_item(i).get_scale() for i in range(monitors.get_n_items())]
        return max(scales, default=1.0)

    # -- drawing ------------------------------------------------------------------

    def _fill(self, plate):
        shape = plate.shape or self.prefs["icons"]
        px = max(1, int(round(plate.size * self.scale())))
        key = (plate.source[0], shape, self.prefs["palette"], px, bool(self.prefs.get("light")))
        plate.key = key
        texture = self.kept.get(key)
        if texture is not None:
            plate.set_from_paintable(texture)
            return
        if key in self.waiting:
            self.waiting[key].append(weakref.ref(plate))
            return
        self.waiting[key] = [weakref.ref(plate)]
        _name, icon, file = plate.source
        symbolic = False
        if file is None:
            file, symbolic = self._icon_file(icon, look.icon_size(shape, px))
        self.work.put((key, file, symbolic, icon is None))
        if self.thread is None:
            self.thread = threading.Thread(target=self._draw, name="plates", daemon=True)
            self.thread.start()

    def _icon_file(self, icon, px):
        """The icon theme's file for an icon, and whether it is a symbolic one."""
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if not isinstance(icon, Gio.FileIcon) and not theme.has_gicon(icon):
            icon = Gio.ThemedIcon.new(FALLBACK)
        found = theme.lookup_by_gicon(icon, px, 1, Gtk.TextDirection.NONE, 0)
        return found.get_file(), found.is_symbolic()

    def _draw(self):
        while True:
            key, file, symbolic, cover = self.work.get()
            _source, shape, palette, px, light = key
            try:
                texture = texture_of(draw(file, shape, palette, px, symbolic, cover, light))
            except Exception as e:  # one broken icon file is one generic icon
                # A picture's name may tell what is played, or from whom.
                name = "a picture" if cover else key[0]
                print("plate: %s: %s" % (name, type(e).__name__ if cover else e), flush=True)
                texture = None
            self.done.put((key, texture))
            GLib.idle_add(self._show)

    def _show(self):
        """What is drawn so far, all of it in one go."""
        while True:
            try:
                key, texture = self.done.get_nowait()
            except queue.Empty:
                return False
            if texture is not None and key[2] == self.prefs["palette"]:
                self.kept[key] = texture
                if key[0].startswith("picture:"):
                    pictures = [k for k in self.kept if k[0].startswith("picture:")]
                    for old in pictures[:-PICTURES]:
                        del self.kept[old]
            for ref in self.waiting.pop(key, ()):
                plate = ref()
                if plate is None or plate.key != key:
                    continue  # gone, or another look was chosen meanwhile
                if texture is not None:
                    plate.set_from_paintable(texture)
                else:
                    plate.set_from_icon_name(FALLBACK)
