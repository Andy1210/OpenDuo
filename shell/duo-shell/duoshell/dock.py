"""The dock: pinned and running apps along the bottom of a panel.

A wlr-layer-shell surface on the overlay layer (the home screen's dock: the
top one, under the app grid), anchored to the bottom.
Three ways it shows (main.Shell decides):

- **peek**: a short swipe up from the panel's bottom edge (duo-wc's
  `edge_swipe` with kind `short`) shows it on that panel for a few seconds;
- **with the overview**: on every panel the task overview is open on (duo-wc
  keeps room for it at the bottom), until the overview closes;
- **home**: standing at the bottom of a panel that shows the home screen
  (duo-wc's state names those: `home`);
- **taskbar**: standing with an exclusive zone on a desk (an external
  display, laptop mode's desk panel: dockmodel.is_desk), listing that
  desk's windows; in span it is not used (the owner wants the dock in span
  only when pulled up, 2026-11-07). Never on laptop mode's keyboard panel.

Never over a fullscreen window (a video): duo-wc names those panels in its
state (`fullscreen`), and hides the dock there itself too.

A long swipe up is the app grid, a swipe that holds is the overview (both
duo-wc's gestures), so the three do not compete. Tap an app: a running one
comes to the front (duo-wc's activate_window), another starts; on which
  display: dockmodel.target.
Hold an app: its menu (appmenu.py), while the finger is still down. The last
button is the app grid;
where the dock is not the home screen's, the first opens the overview.

In the shared mode of Settings > Appearance the two panels' docks are the
halves of one (dockmodel.place): they meet at the hinge, their icons keep
clear of it. More apps than fit scroll sideways.

The row is rebuilt only when what it shows changes (dockmodel.signature): a
row rebuilt while a finger goes down has no buttons in place yet (GTK lays
the new ones out at the next frame), so the press lands on the row and the
tap is lost. That was the "lost first tap": duo-wc raised the window under
the dock when the dock was touched, the window list changed, and the dock
rebuilt itself under the finger (both are fixed).
"""

from gi.repository import Gio, GLib, Gtk
from gi.repository import Gtk4LayerShell as LayerShell

from . import appmenu, apps, dockmodel, wc
from .i18n import _
from .widgets import app_plate, icon_button

# duo-wc keeps 84 px for the dock under the overview: the pill and its margin
# stay within them there. On the home screen it has more room (home.py).
HEIGHT = {"home": 86}
DOCK_HEIGHT = 68
MARGINS = {"home": (16, 14)}  # sides, bottom
MARGIN = (8, 8)
PLATE = {"home": 62}
PLATE_SMALL = 48
PADDING = 18  # inside the pill's round ends
HINGE_ROOM = 26  # a half's icons from the hinge
PEEK_MS = 5000


def app_index():
    """desktop id -> (StartupWMClass, executable basename), for matching
    windows to apps; and desktop id -> AppInfo."""
    index, infos = {}, {}
    for info in Gio.AppInfo.get_all():
        desktop_id = info.get_id()
        if not desktop_id:
            continue
        wm_class = info.get_startup_wm_class() if hasattr(info, "get_startup_wm_class") else None
        exe = info.get_executable()
        index[desktop_id] = (wm_class, GLib.path_get_basename(exe) if exe else None)
        infos[desktop_id] = info
    return index, infos


class Dock(Gtk.Window):
    def __init__(self, app, shell, monitor):
        super().__init__(application=app)
        self.shell = shell
        self.monitor = monitor
        self.mode = None
        self.timer = None
        # What the row shows now (dockmodel.signature), so it is rebuilt only
        # when that changes: rebuilding under a finger loses its tap (the new
        # buttons have no place until the next frame).
        self.shown = None
        self.add_css_class("duo-dock")
        self.set_decorated(False)
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-dock")
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        LayerShell.set_monitor(self, monitor)
        for edge in (LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
            LayerShell.set_anchor(self, edge, True)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        self.side = "whole"
        self.dressed = None  # the (mode, side) the pill is laid out for

        self.row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.row.set_valign(Gtk.Align.CENTER)
        self.grid_button = None  # in the row, or beside it (_fit)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.row)
        self.pill = Gtk.Box()
        self.pill.add_css_class("pill")
        self.scroll.set_hexpand(True)
        self.pill.append(self.scroll)
        self.set_child(self.pill)

    def connector(self):
        return self.monitor.get_connector()

    def populate(self, force=False):
        index, infos = self.shell.app_index()
        st = self.shell.wc_state or {}
        windows = dockmodel.windows_on(st.get("windows"), self.connector(), st)
        pinned = self.shell.pinned_on(self.connector())
        entries = dockmodel.part(dockmodel.items(pinned, windows, index), self.side)
        shown = (self.mode == "home", self.side, dockmodel.signature(entries))
        if not force and shown == self.shown and self.row.get_first_child() is not None:
            return
        self.shown = shown
        if self.grid_button is not None and self.grid_button.get_parent() is self.pill:
            self.pill.remove(self.grid_button)
        self.grid_button = None
        child = self.row.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.row.remove(child)
            child = nxt
        # The home screen has the status bar's Windows button above it.
        if self.mode != "home" and self.side != "right":
            self._add(
                icon_button("focus-windows-symbolic", _("Windows"), self.overview, "dock-tool")
            )
        for item in entries:
            self._add(self._app_button(item, infos.get(item.desktop_id)))
        if self.side != "left":
            tool = icon_button("view-app-grid-symbolic", _("Apps"), self.apps, "dock-tool")
            plate = tool.get_child()
            plate.add_css_class("tool-plate")
            plate.set_halign(Gtk.Align.CENTER)
            plate.set_valign(Gtk.Align.CENTER)
            self._add(tool)
            self.grid_button = tool
        self._fit()

    def _add(self, button):
        """The buttons share the row evenly; too many of them scroll."""
        button.set_hexpand(True)
        button.set_halign(Gtk.Align.CENTER)
        self.row.append(button)

    def _fit(self):
        """When the buttons are too many for the row, the Apps button stands
        beside it: it never scrolls out of reach."""
        tool = self.grid_button
        if tool is None or tool.get_parent() is not self.row:
            return
        sides = MARGINS.get(self.mode, MARGIN)[0] * (2 if self.side == "whole" else 1)
        ends = self.scroll.get_margin_start() + self.scroll.get_margin_end()
        room = self.monitor.get_geometry().width - sides - ends
        if self.row.measure(Gtk.Orientation.HORIZONTAL, -1)[1] <= room:
            return
        self.row.remove(tool)
        tool.set_hexpand(False)
        tool.set_margin_end(self.scroll.get_margin_end())
        self.pill.append(tool)

    def _app_button(self, item, info):
        button = Gtk.Button()
        button.add_css_class("dock-app")
        button.set_can_focus(False)
        # The icon centred in the button (like the tool buttons' icons), the
        # running dot over the bottom padding.
        box = Gtk.Overlay()
        image = app_plate(info, PLATE.get(self.mode, PLATE_SMALL))
        dot = Gtk.Box()
        dot.add_css_class("dot")
        dot.set_halign(Gtk.Align.CENTER)
        dot.set_valign(Gtk.Align.END)
        dot.set_opacity(1.0 if item.running else 0.0)
        box.set_child(image)
        box.add_overlay(dot)
        button.set_child(box)
        name = apps.info_label(info, item.app_id or "")
        button.set_tooltip_text(name)
        button.update_property([Gtk.AccessibleProperty.LABEL], [name])
        button.connect("clicked", lambda _b: self.tap(item, info))
        appmenu.on_hold(button, lambda: self.app_menu(button, item))
        return button

    # -- actions ----------------------------------------------------------------------

    def tap(self, item, info):
        self.keep()
        if item.running and item.app_id:
            try:
                self.show_app(item.app_id)
            except (OSError, RuntimeError, ValueError) as e:
                print("duo-shell: activate %s: %s" % (item.app_id, e), flush=True)
            self.shell.dock_used(self)
            return
        if info is None:
            return
        panel = self.shell.dock_target(self.connector(), item) or self.connector()
        self.shell.launch_on(panel, info)
        self.shell.dock_used(self)

    def show_app(self, app_id):
        """A running app to the front, on the display it belongs on."""
        panel = self.shell.dock_target(self.connector(), None, app_id)
        window, move = None, False
        if panel is not None:
            window, move = dockmodel.window_for(self.shell.wc_state, app_id, panel)
        if window is None:
            wc.request("activate_window", app_id=app_id)
            return
        if move:
            wc.request("move_window", window=window, target=panel)
        wc.request("activate_window", window=window)

    def app_menu(self, button, item):
        sides, bottom = MARGINS.get(self.mode, MARGIN)
        x, _y, width, _h = appmenu.anchor_of(button, 0 if self.side == "right" else sides)
        height = self.get_height()
        anchor = (x, -bottom - height, width, height)  # clear of the whole pill
        if self.timer is not None:
            GLib.source_remove(self.timer)  # a peek stays while its menu is up
            self.timer = None
        self.shell.open_app_menu(
            self.connector(),
            item.desktop_id,
            item.app_id,
            anchor,
            from_bottom=True,
            used=lambda: self.shell.dock_used(self),
            closed=self.keep,
        )

    def overview(self):
        try:
            wc.request("overview", action="toggle")
        except (OSError, RuntimeError, ValueError) as e:
            print("duo-shell: overview: %s" % e, flush=True)
        if self.mode == "peek":
            self.hide_dock()

    def apps(self):
        if self.mode == "overview":
            try:
                wc.request("overview", action="close")
            except (OSError, RuntimeError, ValueError):
                pass
        self.shell.open_grid_on(self.connector())
        if self.mode == "peek":
            self.hide_dock()

    # -- showing ----------------------------------------------------------------------

    def _dress(self, mode, side):
        """The pill's size, ends and distance from the edges."""
        if self.dressed == (mode, side):
            return
        self.dressed = (mode, side)
        for name in ("left", "right"):
            (self.pill.add_css_class if name == side else self.pill.remove_css_class)(name)
        (self.add_css_class if mode == "home" else self.remove_css_class)("home")
        # On the home screen under the app grid (the top layer too, shown
        # later): it need not go and come back with it. Else over all.
        LayerShell.set_layer(
            self, LayerShell.Layer.TOP if mode == "home" else LayerShell.Layer.OVERLAY
        )
        sides, bottom = MARGINS.get(mode, MARGIN)
        LayerShell.set_margin(self, LayerShell.Edge.BOTTOM, bottom)
        LayerShell.set_margin(self, LayerShell.Edge.LEFT, 0 if side == "right" else sides)
        LayerShell.set_margin(self, LayerShell.Edge.RIGHT, 0 if side == "left" else sides)
        self.scroll.set_margin_start(HINGE_ROOM if side == "right" else PADDING)
        self.scroll.set_margin_end(HINGE_ROOM if side == "left" else PADDING)
        self.set_default_size(-1, HEIGHT.get(mode, DOCK_HEIGHT))

    def show_dock(self, mode, side="whole"):
        """mode: 'peek', 'overview', 'home' (standing on the home screen) or
        'taskbar'; side: all of it, or the left or right half of the shared
        dock (dockmodel.place)."""
        self.remove_css_class("closing")
        self.mode, self.side = mode, side
        self._dress(mode, side)
        # -1: at the panel's edge whatever else takes room there. The on-screen
        # keyboard comes up over it (and pushed it up, even put away).
        LayerShell.set_exclusive_zone(self, DOCK_HEIGHT if mode == "taskbar" else -1)
        self.populate()
        self.present()
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        if mode == "peek":
            self.timer = GLib.timeout_add(PEEK_MS, self._peek_over)

    def keep(self):
        """Someone is using it: a peek lasts a while longer."""
        if self.mode == "peek":
            if self.timer is not None:
                GLib.source_remove(self.timer)
            self.timer = GLib.timeout_add(PEEK_MS, self._peek_over)

    def _peek_over(self):
        self.timer = None
        if self.mode == "peek":
            self.hide_dock()
        return False

    def hide_dock(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        peeked = self.mode == "peek"
        self.mode = None
        self.shell.close_app_menu(self.connector())
        LayerShell.set_exclusive_zone(self, -1)
        if peeked and self.get_visible():
            # A peek sinks away (CSS, 160 ms); other modes go at once.
            self.add_css_class("closing")
            GLib.timeout_add(160, self._sunk)
        else:
            self.set_visible(False)

    def _sunk(self):
        self.remove_css_class("closing")
        if self.mode is None:
            self.set_visible(False)
        return False
