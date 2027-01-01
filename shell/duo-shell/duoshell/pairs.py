"""The app pairs' files (pairmodel.py): made, swapped, deleted. The icon is a
picture of the two apps' icons, drawn when the pair is made."""

import os
import uuid

import cairo
from gi.repository import Gdk, Gio

from . import apps, pairmodel
from .i18n import _
from .plate import picture_of
from .widgets import plates

PX = 256
SHARE = 0.6  # of the picture's side, each app's icon
RING = 0.035  # free around the second one, where it lies over the first


def _data(*parts):
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, *parts)


def paths(desktop_id):
    return (
        _data("applications", desktop_id),
        _data("duo2", "pairs", desktop_id.removesuffix(".desktop") + ".png"),
    )


def members(info):
    """The two apps of a pair's Gio.DesktopAppInfo, or None."""
    return pairmodel.members(info.get_string(pairmodel.APPS)) if info else None


def draw(infos):
    """The two icons, the second over the first's corner."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, PX, PX)
    ctx = cairo.Context(surface)
    side = round(PX * SHARE)
    for info, at in zip(infos, (0, PX - side)):
        file, _symbolic = plates()._icon_file(
            info.get_icon() or Gio.ThemedIcon.new("application-x-executable"), side
        )
        pb = picture_of(file, side)
        Gdk.cairo_set_source_pixbuf(
            ctx, pb, at + (side - pb.get_width()) // 2, at + (side - pb.get_height()) // 2
        )
        if at:
            # The shape of the second icon, a little larger, out of the first.
            mask = ctx.get_source()
            ctx.save()
            ctx.set_operator(cairo.OPERATOR_DEST_OUT)
            r = PX * RING
            for dx, dy in ((-r, 0), (r, 0), (0, -r), (0, r), (-r, -r), (r, -r), (-r, r), (r, r)):
                ctx.save()
                ctx.translate(dx, dy)
                ctx.mask(mask)
                ctx.restore()
            ctx.restore()
            ctx.set_source(mask)
        ctx.paint()
    return surface


def write(desktop_id, ids, infos):
    """The pair's two files, the picture first."""
    file, icon = paths(desktop_id)
    for path in (file, icon):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    draw(infos).write_to_png(icon + ".new")
    os.replace(icon + ".new", icon)
    text = pairmodel.desktop_file(
        ids, [apps.info_label(i) for i in infos], icon, _("Opens both apps, one on each display")
    )
    with open(file + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(file + ".new", file)


def make(ids, infos):
    """A new pair; its desktop file id."""
    desktop_id = "%s%s.desktop" % (pairmodel.PREFIX, uuid.uuid4().hex[:8])
    write(desktop_id, ids, infos)
    return desktop_id


def take(desktop_id):
    """Delete the pair's files; what put_back() needs."""
    kept = []
    for path in paths(desktop_id):
        try:
            with open(path, "rb") as f:
                kept.append((path, f.read()))
            os.unlink(path)
        except FileNotFoundError:
            pass
    return kept


def put_back(kept):
    for path, data in reversed(kept):  # the picture before the file that names it
        with open(path + ".new", "wb") as f:
            f.write(data)
        os.replace(path + ".new", path)
