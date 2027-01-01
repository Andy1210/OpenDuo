"""The taskbar of a desk (an external display, laptop mode's desk panel):
what a desk has instead of the phone's status bar and dock (deskmodel.py).

A wlr-layer-shell surface on the top layer along the whole bottom edge,
with an exclusive zone of its height (the desk's windows stay above it),
keyboard none. Left to right:

- the **app menu** button (deskmenu.py: a search that types at once, every
  app);
- the **apps**: the pinned ones (dock.json, the dock's), then the windows of
  this desk that are not pinned; a dot under a running one, the front
  window's app lit. A click starts an app that has no window here, brings
  its window to the front, and sets it aside when it already is in front
  (deskmodel.tap_action); a right click or a long press opens its menu
  (appmenu.py);
- the **tray** (right): WiFi, the battery, the time and the date; a click
  opens the quick menu on this desk.
"""

from gi.repository import GLib, Gtk
from gi.repository import Gtk4LayerShell as LayerShell

from . import appmenu, apps, deskmodel, displaymodel, dockmodel, penscroll, status, timefmt, wc
from .i18n import _
from .widgets import set_icon

HEIGHT = 48


class Taskbar(Gtk.Window):
    def __init__(self, app, shell, monitor):
        super().__init__(application=app)
        self.shell = shell
        self.monitor = monitor
        self.shown = None
        self.add_css_class("duo-taskbar")
        self.set_decorated(False)
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-taskbar")
        LayerShell.set_layer(self, LayerShell.Layer.TOP)
        penscroll.install(self)  # the pen drags the lists like a finger
        LayerShell.set_monitor(self, monitor)
        for edge in (LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
            LayerShell.set_anchor(self, edge, True)
        LayerShell.set_exclusive_zone(self, HEIGHT)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        self.set_default_size(-1, HEIGHT)

        self.menu_button = Gtk.Button()
        self.menu_button.add_css_class("start")
        self.menu_button.set_child(Gtk.Image.new_from_icon_name("view-app-grid-symbolic"))
        self.menu_button.set_tooltip_text(_("Apps"))
        self.menu_button.update_property([Gtk.AccessibleProperty.LABEL], [_("Apps")])
        self.menu_button.set_can_focus(False)
        self.menu_button.connect("clicked", lambda _b: shell.toggle_desk_menu(self.connector()))

        self.row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.row.set_valign(Gtk.Align.CENTER)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroller.set_propagate_natural_width(True)
        scroller.set_hexpand(True)
        scroller.set_child(self.row)

        start = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        start.append(self.menu_button)
        start.append(scroller)
        start.set_hexpand(True)

        # The tray: one button, the quick menu.
        self.wifi = Gtk.Image.new_from_icon_name("network-wireless-offline-symbolic")
        self.battery = Gtk.Image.new_from_icon_name("battery-missing-symbolic")
        self.percent = Gtk.Label()
        self.percent.add_css_class("percent")
        self.clock = Gtk.Label()
        self.clock.add_css_class("clock")
        self.date = Gtk.Label()
        self.date.add_css_class("date")
        when = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        when.set_valign(Gtk.Align.CENTER)
        when.append(self.clock)
        when.append(self.date)
        tray_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for widget in (self.wifi, self.battery, self.percent, when):
            tray_box.append(widget)
        self.tray = Gtk.Button()
        self.tray.add_css_class("tray")
        self.tray.set_child(tray_box)
        self.tray.set_can_focus(False)
        self.tray.update_property([Gtk.AccessibleProperty.LABEL], [_("Quick settings")])
        self.tray.connect("clicked", lambda _b: shell.toggle_quick(self.monitor))

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        bar.append(start)
        bar.append(self.tray)
        bar.set_size_request(-1, HEIGHT)
        self.set_child(bar)
        appmenu.closes_menus(self, shell)

    def connector(self):
        return self.monitor.get_connector()

    def _windows(self):
        st = self.shell.wc_state or {}
        return dockmodel.windows_on(st.get("windows"), self.connector(), st)

    def keep_clear(self):
        """Off the edges a TV cuts off."""
        x, y = displaymodel.margin(self.shell.wc_state, self.connector())
        LayerShell.set_margin(self, LayerShell.Edge.LEFT, x)
        LayerShell.set_margin(self, LayerShell.Edge.RIGHT, x)
        LayerShell.set_margin(self, LayerShell.Edge.BOTTOM, y)

    def populate(self, force=False):
        self.keep_clear()
        index, infos = self.shell.app_index()
        windows = self._windows()
        entries = dockmodel.items(self.shell.pinned_on(self.connector()), windows, index)
        shown = deskmodel.taskbar_signature(entries, windows)
        if not force and shown == self.shown and self.row.get_first_child() is not None:
            return
        self.shown = shown
        child = self.row.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.row.remove(child)
            child = nxt
        pinned_done = False
        for item in entries:
            if not item.pinned and not pinned_done:
                pinned_done = True
                if self.row.get_first_child() is not None:
                    sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
                    sep.add_css_class("sep")
                    self.row.append(sep)
            front = bool(item.app_id) and deskmodel.is_front_app(windows, item.app_id)
            self.row.append(self._app_button(item, infos.get(item.desktop_id), front))

    def _app_button(self, item, info, front):
        button = Gtk.Button()
        button.add_css_class("task")
        if front:
            button.add_css_class("front")
        button.set_can_focus(False)
        box = Gtk.Overlay()
        image = Gtk.Image()
        if info is not None and info.get_icon() is not None:
            image.set_from_gicon(info.get_icon())
        else:
            image.set_from_icon_name("application-x-executable")
        image.set_pixel_size(28)
        image.set_halign(Gtk.Align.CENTER)
        image.set_valign(Gtk.Align.CENTER)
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

    def tap(self, item, info):
        action, window = deskmodel.tap_action(self._windows(), item.app_id)
        if action == "activate":
            self._wc("activate_window", window=window)
        elif action == "minimize":
            self._wc("minimize_window", window=window)
        else:
            self.shell.desk_launch(self.connector(), info, self.get_display())

    def app_menu(self, button, item):
        # The free room ends where the taskbar begins.
        self.shell.open_app_menu(
            self.connector(),
            item.desktop_id,
            item.app_id,
            appmenu.anchor_of(button),
            from_bottom=True,
        )

    def _wc(self, name, **args):
        try:
            wc.request(name, **args)
        except (OSError, RuntimeError, ValueError) as e:
            print("duo-shell: taskbar: %s: %s" % (name, e), flush=True)

    def update(self, st):
        """The tray from the shell's state (main.Shell.state, as the bar's)."""
        now = GLib.DateTime.new_now_local()
        self.clock.set_label(now.format(timefmt.hm()) or "")
        self.date.set_label(now.format("%x") or "")
        wifi = st.get("wifi") or {}
        set_icon(self.wifi, status.wifi_icon(wifi))
        percent, state = st.get("battery") or (None, None)
        set_icon(self.battery, status.battery_icon(percent, state))
        self.percent.set_label(deskmodel.tray_battery(st.get("battery")))
