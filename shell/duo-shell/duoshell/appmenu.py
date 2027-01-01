"""The app menu on a panel or a desk: what holding an app opens, everywhere
(appmenumodel.py says what is in it).

A wlr-layer-shell surface on the overlay layer over the panel's free room,
see-through but for the card. It comes up while the finger is still down: that
finger stays with the surface it went down on, so its lift presses nothing
here, and on_hold's claim keeps it from pressing what was held. A tap beside
the card, back, a swipe from an edge, the overview, a lock, a turn, a window
coming to the front or the panel going dark closes it (main.Shell tells).

Windows that open, close or change their title while it is up change its
rows in place: a row rebuilt under a finger would lose the tap.
"""

from gi.repository import Gdk, Gio, GLib, Gtk, Pango
from gi.repository import Gtk4LayerShell as LayerShell

from . import appmenumodel as model
from . import apps, deskmodel, penscroll, wc
from .i18n import _
from .slide import finger_taken

# duo-wc closes the surfaces of these names on a back swipe (its BACK_CLOSES);
# "duo-appmenu" is not one of them yet, a question's name is.
NAMESPACE = "duo-confirm"
CLOSING_MS = 2500  # a window that has not gone by then can be asked again

ICONS = {
    "new-window": "window-new-symbolic",
    "other-display": "go-next-symbolic",
    "bring-here": "go-previous-symbolic",
    "span": "view-dual-symbolic",
    "small-window": "view-restore-symbolic",
    "full-size": "view-fullscreen-symbolic",
    "full-screen": "view-fullscreen-symbolic",
    "leave-full": "view-restore-symbolic",
    "pair": "view-dual-symbolic",
    "swap-pair": "object-flip-horizontal-symbolic",
    "delete-pair": "user-trash-symbolic",
    "edit-home": "document-edit-symbolic",
    "add-home": "go-home-symbolic",
    "pin": "view-pin-symbolic",
    "unpin": "view-pin-symbolic",
    "close-all": "window-close-symbolic",
}


def label_of(entry, desk=False):
    if entry.text is not None:
        return entry.text
    return {
        "new-window": _("New window"),
        "other-display": _("Open on the other display"),
        "bring-here": _("Open on this display"),
        "span": _("Open across both displays"),
        "small-window": _("Open as a small window"),
        "full-size": _("Fill the display"),
        "full-screen": _("Full screen"),
        "leave-full": _("Leave full screen"),
        "pair": _("Pair with another app"),
        "swap-pair": _("Swap the displays"),
        "delete-pair": _("Delete this pair"),
        "edit-home": _("Edit home screen"),
        "add-home": _("Add to home screen"),
        "pin": _("Pin to the taskbar") if desk else _("Pin to the dock"),
        "unpin": _("Unpin from the taskbar") if desk else _("Unpin from the dock"),
        "close-all": _("Close all windows"),
    }[entry.kind]


def facts_of(desktop_id, info, app_id=None):
    """appmenumodel.Facts from the app's Gio.AppInfo (None: a window without
    a desktop file)."""
    name = apps.info_label(info, app_id or "")
    if info is None:
        return model.Facts(None, name)
    if not isinstance(info, Gio.DesktopAppInfo):
        return model.Facts(desktop_id, name)
    single = None
    for key in ("SingleMainWindow", "X-GNOME-SingleWindow"):
        if single is None and info.has_key(key):
            single = info.get_boolean(key)
    return model.Facts(
        desktop_id,
        name,
        [(a, info.get_action_name(a) or a) for a in info.list_actions() or []],
        single,
        info.get_boolean("DBusActivatable"),
        info.get_boolean("Terminal"),
    )


def on_hold(widget, callback):
    """`callback()` when `widget` is held (GTK's long-press time, the finger
    still down) or clicked with the right button. The touch is claimed: its
    lift is no click, neither the widget's nor a scrolling list's."""

    def held(gesture, *_args):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        finger_taken(widget)
        callback()

    hold = Gtk.GestureLongPress()
    secondary = Gtk.GestureClick()
    secondary.set_button(3)
    for gesture in (hold, secondary):
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", held)
        widget.add_controller(gesture)


def closes_menus(window, shell):
    """The bars keep their own strip free of the menu's surface: a press on
    one is a press beside the menu too."""
    press = Gtk.GestureClick()
    press.set_button(0)
    press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    press.connect("pressed", lambda *_a: shell.close_app_menus())
    window.add_controller(press)


def anchor_of(widget, dx=0, dy=0):
    """Where `widget` is in its surface, moved by (dx, dy)."""
    ok, r = widget.compute_bounds(widget.get_root())
    if not ok:
        return (dx, dy, 0, 0)
    return (r.get_x() + dx, r.get_y() + dy, r.get_width(), r.get_height())


class Stage(Gtk.Widget):
    """The panel's free room, with the card where the held app is."""

    def __init__(self, card):
        super().__init__()
        self.card = card
        self.anchor = (0, 0, 0, 0)
        self.from_bottom = False
        card.set_parent(self)

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, width, height, _baseline):
        x, y, w, h = self.anchor
        if self.from_bottom:
            y += height
        wide = min(model.WIDTH, width - 2 * model.MARGIN)
        wide = max(wide, self.card.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
        least, natural, _b, _n = self.card.measure(Gtk.Orientation.VERTICAL, wide)
        high = max(least, min(natural, height - 2 * model.MARGIN))
        at = Gdk.Rectangle()
        at.x, at.y, _above = model.place((x, y, w, h), (wide, high), (width, height))
        at.width, at.height = wide, high
        self.card.size_allocate(at, -1)


class Row(Gtk.Box):
    """An entry; a window has a close button at its end."""

    def __init__(self, menu, entry):
        super().__init__()
        self.entry = entry
        self.label = Gtk.Label(xalign=0)
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.label.set_hexpand(True)
        line = Gtk.Box(spacing=14)
        if entry.kind != "window":
            image = Gtk.Image()
            image.set_pixel_size(20)
            if entry.kind in ICONS:
                image.set_from_icon_name(ICONS[entry.kind])
            line.append(image)
        line.append(self.label)
        self.button = self._button(line, "menu-item", lambda: menu.pick(self.entry))
        self.button.set_hexpand(True)
        self.append(self.button)
        self.close = None
        if entry.kind == "window":
            icon = Gtk.Image.new_from_icon_name("window-close-symbolic")
            self.close = self._button(icon, "close-window", lambda: menu.close_window(self))
            self.append(self.close)
        self.show_text(label_of(entry, menu.desk))

    def _button(self, child, css, callback):
        button = Gtk.Button()
        button.set_child(child)
        button.add_css_class(css)
        button.set_can_focus(False)
        button.connect("clicked", lambda _b: callback())
        return button

    def show_text(self, text):
        if text == self.label.get_label():
            return
        self.label.set_label(text)
        self.button.update_property([Gtk.AccessibleProperty.LABEL], [text])
        if self.close is not None:
            # Translators: %s is a window's title.
            self.close.update_property([Gtk.AccessibleProperty.LABEL], [_("Close %s") % text])


class AppMenu(Gtk.Window):
    def __init__(self, application, shell, monitor):
        super().__init__(application=application)
        self.shell = shell
        self.monitor = monitor
        self.facts = None
        self.app_id = None
        self.info = None
        self.extra = {}
        self.desk = False
        self.on_used = self.on_closed = None
        self.rows = {name: {} for name in model.GROUPS}
        self.closing = {}  # window id -> the timer that gives its button back
        self.add_css_class("duo-appmenu")
        self.set_decorated(False)
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, NAMESPACE)
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        penscroll.install(self)  # the pen drags the lists like a finger
        LayerShell.set_monitor(self, monitor)
        for edge in (
            LayerShell.Edge.TOP,
            LayerShell.Edge.BOTTOM,
            LayerShell.Edge.LEFT,
            LayerShell.Edge.RIGHT,
        ):
            LayerShell.set_anchor(self, edge, True)

        self.name = Gtk.Label(xalign=0)
        self.name.add_css_class("app-name")
        self.name.set_ellipsize(Pango.EllipsizeMode.END)
        self.groups = {}
        for name in model.GROUPS:
            self.groups[name] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.groups[name].add_css_class("group")
        self.windows = self._scroller(self.groups["windows"])
        rest = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for name in model.GROUPS[1:]:
            rest.append(self.groups[name])
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.card.add_css_class("card")
        self.card.set_overflow(Gtk.Overflow.HIDDEN)
        self.card.append(self.name)
        self.card.append(self.windows)
        self.rest = self._scroller(rest)
        self.rest.set_propagate_natural_height(True)
        self.card.append(self.rest)
        self.stage = Stage(self.card)
        self.set_child(self.stage)

        beside = Gtk.GestureClick()
        beside.set_button(0)
        beside.connect("released", self._released)
        self.stage.add_controller(beside)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)

    def _scroller(self, child):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(child)
        return scroll

    def connector(self):
        return self.monitor.get_connector()

    # -- opening and closing ----------------------------------------------------------

    def open_menu(
        self,
        desktop_id,
        info,
        app_id,
        anchor,
        from_bottom=False,
        extra=None,
        used=None,
        closed=None,
    ):
        """For an app held at `anchor` (x, y, w, h in the panel's free room;
        y from its bottom edge with `from_bottom`). `extra`: the place's own
        entries, {kind: callback}; `used()`: something was started or brought
        to the front; `closed()`: the menu is gone."""
        self.close_menu()
        self.facts = facts_of(desktop_id, info, app_id)
        self.info, self.app_id = info, app_id
        self.extra = dict(extra or {})
        self.on_used, self.on_closed = used, closed
        self.desk = deskmodel.is_desk(self.shell.wc_state or {}, self.connector())
        # A desk has keys (Escape); on a panel the window keeps the keyboard.
        LayerShell.set_keyboard_mode(
            self,
            LayerShell.KeyboardMode.ON_DEMAND if self.desk else LayerShell.KeyboardMode.NONE,
        )
        for name in model.GROUPS:
            self._drop_rows(name, ())
        self.stage.anchor, self.stage.from_bottom = anchor, from_bottom
        up = from_bottom or anchor[1] > self.monitor.get_geometry().height / 2
        self.card.remove_css_class("down" if up else "up")
        self.card.add_css_class("up" if up else "down")
        self.name.set_label(self.facts.name)
        self.name.set_visible(bool(self.facts.name))
        self.windows.get_vadjustment().set_value(0)
        self.rest.get_vadjustment().set_value(0)
        if not self._fill():
            self.close_menu()
            return False
        print(
            "duo-shell: app menu of %s on %s" % (desktop_id or app_id, self.connector()),
            flush=True,
        )
        self.present()
        return True

    def close_menu(self):
        for timer in self.closing.values():
            GLib.source_remove(timer)
        self.closing.clear()
        self.on_used = None
        closed, self.on_closed = self.on_closed, None
        if self.get_visible():
            self.set_visible(False)
        if closed is not None:
            closed()

    def _released(self, _gesture, _n, x, y):
        ok, card = self.card.compute_bounds(self.stage)
        inside = ok and (
            card.get_x() <= x <= card.get_x() + card.get_width()
            and card.get_y() <= y <= card.get_y() + card.get_height()
        )
        if not inside:
            self.close_menu()

    def _key(self, _ctrl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close_menu()
            return True
        return False

    # -- the rows ---------------------------------------------------------------------

    def update(self):
        """The windows or the pins changed."""
        if self.get_visible() and not self._fill():
            self.close_menu()

    def _fill(self):
        """The rows as they are now; False when there is nothing to show."""
        index, _infos = self.shell.app_index()
        here = self.connector()
        entries = model.build(
            self.facts,
            self.shell.wc_state or {},
            index,
            here,
            self.app_id,
            self.facts.desktop_id in self.shell.pinned_on(here),
            tuple(self.extra),
            [window for _kind, window in self.rows["windows"]],
        )
        for name in model.GROUPS:
            self._sync(name, entries[name])
        count = len(entries["windows"])
        others = [entries[name] for name in model.GROUPS[1:] if entries[name]]
        fixed = 48 + sum(len(g) * model.ROW + 13 for g in others)
        height = self.monitor.get_geometry().height - 48  # the bar's or the taskbar's
        self.windows.set_visible(count > 0)
        self.windows.set_size_request(-1, model.list_height(count, fixed, height) if count else -1)
        self.rest.set_visible(bool(others))
        first = True
        for name in model.GROUPS:
            group = self.groups[name]
            shown = bool(entries[name])
            group.set_visible(shown)
            (group.remove_css_class if first else group.add_css_class)("next")
            first = first and not shown
        return bool(count or others)

    def _drop_rows(self, name, keep):
        for key in [k for k in self.rows[name] if k not in keep]:
            self.groups[name].remove(self.rows[name].pop(key))

    def _sync(self, name, entries):
        """The group's rows are `entries`; a row that stays is not touched."""
        rows, box = self.rows[name], self.groups[name]
        self._drop_rows(name, {e.key() for e in entries})
        before = None
        for entry in entries:
            row = rows.get(entry.key())
            if row is None:
                row = rows[entry.key()] = Row(self, entry)
                box.insert_child_after(row, before)
            else:
                row.entry = entry
                row.show_text(label_of(entry, self.desk))
                if row.get_prev_sibling() is not before:
                    box.reorder_child_after(row, before)
            before = row

    # -- what they do -----------------------------------------------------------------

    def pick(self, entry):
        kind, arg = entry.key()
        own = self.extra.get(kind)
        windows = self._windows()
        used = self.on_used
        facts, info, here = self.facts, self.info, self.connector()
        self.close_menu()
        if own is not None:
            own()
        elif kind in ("pin", "unpin"):
            self.shell.toggle_pin(facts.desktop_id, here)
        elif kind == "pair":
            self.shell.pick_pair(here, facts.desktop_id)
        elif kind == "swap-pair":
            self.shell.swap_pair(facts.desktop_id)
        elif kind == "delete-pair":
            self.shell.delete_pair(facts.desktop_id, here)
        elif kind == "close-all":
            for window in windows:
                self._wc("close_window", window=window)
        else:
            if kind == "window":
                self._wc("activate_window", window=arg)
            elif kind in ("new-window", "action"):
                self.shell.launch_on(here, info, arg)
            elif kind in ("small-window", "full-size") and windows:
                self._wc("small_window", window=windows[0], small=kind == "small-window")
            elif kind in ("full-screen", "leave-full") and windows:
                self._wc("full_screen", window=windows[0], on=kind == "full-screen")
            elif kind == "small-window":
                self.shell.launch_on(here, info, how="small")
            elif windows:
                self._wc("move_window", window=windows[0], target="span" if arg is None else arg)
            elif kind == "span":
                self.shell.launch_on(here, info, how="span")
            else:
                self.shell.launch_on(arg, info)
            if used is not None:
                used()

    def close_window(self, row):
        """Asks it to close; its row goes when it has."""
        window = row.entry.arg
        if window in self.closing:
            return
        row.set_sensitive(False)

        def again():
            self.closing.pop(window, None)
            row.set_sensitive(True)
            return False

        self.closing[window] = GLib.timeout_add(CLOSING_MS, again)
        self._wc("close_window", window=window)

    def _windows(self):
        """The app's windows, the frontmost first."""
        index, _infos = self.shell.app_index()
        listed = (self.shell.wc_state or {}).get("windows")
        found = model.windows_of(listed, self.facts.desktop_id, self.app_id, index)
        return [w.get("id") for w in found]

    def _wc(self, name, **args):
        try:
            wc.request(name, **args)
        except (OSError, RuntimeError, ValueError) as e:
            print("duo-shell: app menu: %s: %s" % (name, e), flush=True)
