"""The quick menu's card of what plays (media.py): the cover (or the app's
icon), the title, who, and three buttons. A tap on it brings the player's
window forward. Hidden while nothing plays and nothing is paused."""

import os

from gi.repository import Gio, Gtk, Pango

from . import mediamodel as model
from .i18n import _
from .plate import stamp
from .widgets import icon_button, icon_plate, set_icon

COVER = 48


class MediaCard(Gtk.Box):
    def __init__(self, act, on_tap):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.add_css_class("media")
        self.shown = None
        self.picture = None
        self.source = None
        self.about = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.about.set_hexpand(True)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        text.set_valign(Gtk.Align.CENTER)
        text.set_hexpand(True)
        self.title = Gtk.Label(xalign=0)
        self.title.add_css_class("title")
        self.artist = Gtk.Label(xalign=0)
        self.artist.add_css_class("sub")
        for label in (self.title, self.artist):
            label.set_ellipsize(Pango.EllipsizeMode.END)
            text.append(label)
        self.about.append(text)
        tap = Gtk.GestureClick()
        tap.connect("released", lambda *_a: on_tap())
        self.about.add_controller(tap)
        self.append(self.about)
        self.buttons = {}
        for action, name, icon in (
            ("previous", _("Previous"), model.ICONS["previous"]),
            ("toggle", _("Play"), model.ICONS["play"]),
            ("next", _("Next"), model.ICONS["next"]),
        ):
            button = icon_button(icon, name, lambda a=action: act(a), "round")
            button.set_valign(Gtk.Align.CENTER)
            self.buttons[action] = button
            self.append(button)
        self.set_visible(False)

    def show_player(self, p):
        """`p`: mediamodel.player, or None. Only what changed is drawn."""
        if p == self.shown:
            return
        self.shown = p
        self.set_visible(p is not None)
        if p is None:
            return
        self._picture(p)
        for label, said in ((self.title, p["title"] or p["app"]), (self.artist, p["artist"])):
            if label.get_label() != said:
                label.set_label(said)
        self.artist.set_visible(bool(p["artist"]))
        for action, button in self.buttons.items():
            button.set_sensitive(p[action])
        on = model.playing(p)
        toggle = self.buttons["toggle"]
        set_icon(toggle.get_child(), model.ICONS["pause" if on else "play"])
        name = _("Pause") if on else _("Play")
        toggle.set_tooltip_text(name)
        toggle.update_property([Gtk.AccessibleProperty.LABEL], [name])

    def _picture(self, p):
        """The cover while its file is there, else the app's icon."""
        cover = p["cover"]
        source = ("desktop", p["desktop"]) if p["desktop"] else None
        if cover and os.path.isfile(cover) and _is_picture(cover):
            source = ("file", cover)
        # A player may write every cover into the same file.
        known = (source, stamp(source[1]) if source and source[0] == "file" else "")
        if self.picture is not None and known == self.source:
            return
        self.source = known
        if self.picture is not None:
            self.about.remove(self.picture)
        self.picture = icon_plate(source, COVER, "audio-x-generic-symbolic")
        self.picture.set_valign(Gtk.Align.CENTER)
        self.about.prepend(self.picture)


def _is_picture(path):
    """What the file says it is, by its contents (covers have no endings)."""
    try:
        info = Gio.File.new_for_path(path).query_info(
            "standard::content-type,standard::size", Gio.FileQueryInfoFlags.NONE, None
        )
    except Exception:
        return False
    kind = info.get_content_type() or ""
    return kind.startswith("image/") and 0 < info.get_size() < 20_000_000
