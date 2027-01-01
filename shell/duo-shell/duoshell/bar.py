"""The status bar: one per panel, along its top edge; what each carries is
barmodel's (Settings > Appearance, Top bar).

A wlr-layer-shell surface on the top layer, anchored left, top and right,
with an exclusive zone of its height (duo-wc then shrinks that panel's
windows below it). Left: the clock and the icons of the newest
notifications' apps. Right: the location icon while an app uses the position, WiFi,
Bluetooth, battery (icon and per cent), the length of a running screen recording (a tap ends it),
and the buttons: the on-screen keyboard, the app grid, and with the edge
swipes off the task overview (duo-wc's).

Dragging down anywhere on the bar (the menu follows the finger), or tapping its status icons or the
notification icons, opens the quick menu on this panel.
"""

from gi.repository import GLib, Gtk
from gi.repository import Gtk4LayerShell as LayerShell

from . import appmenu, barmodel, mobilemodel, oskpolicy, shotsmodel, slidemodel, status, timefmt
from .i18n import _
from .widgets import icon_image, set_icon

PULL_DOWN = 24  # px a finger drags down on the bar to open the quick menu

BAR_HEIGHT = 48


def _icon(name, css="status"):
    image = Gtk.Image.new_from_icon_name(name)
    image.add_css_class(css)
    return image


def _button(icon, label, callback):
    button = Gtk.Button()
    button.set_child(Gtk.Image.new_from_icon_name(icon))
    button.set_tooltip_text(label)
    button.update_property([Gtk.AccessibleProperty.LABEL], [label])
    button.set_focus_on_click(False)
    button.set_can_focus(False)
    button.connect("clicked", lambda _b: callback())
    return button


class StatusIcons(Gtk.Box):
    """What the phone is doing, in icons: do not disturb, location, the mobile
    network, WiFi, Bluetooth, the battery. In the bar and at the top of the
    quick menu, which covers the bar."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add_css_class("status-icons")
        self.sim_locked = False
        # The mobile network (mobilemodel.bar): only with a SIM.
        self.mobile = _icon("network-cellular-offline-symbolic")
        self.mobile.set_visible(False)
        self.wifi = _icon("network-wireless-offline-symbolic")
        # an app knows (or is finding out) where the phone is (location.py)
        self.location = _icon("location-services-active-symbolic")
        self.location.set_tooltip_text(_("Location in use"))
        self.location.update_property([Gtk.AccessibleProperty.LABEL], [_("Location in use")])
        self.location.set_visible(False)
        # do not disturb (dnd.py): a crossed-out bell while it is on
        self.dnd = _icon("notifications-disabled-symbolic")
        self.dnd.set_tooltip_text(_("Do not disturb"))
        self.dnd.update_property([Gtk.AccessibleProperty.LABEL], [_("Do not disturb")])
        self.dnd.set_visible(False)
        self.bt = _icon("bluetooth-disabled-symbolic")
        self.battery = _icon("battery-missing-symbolic")
        self.percent = Gtk.Label()
        self.percent.add_css_class("percent")
        for widget in (
            self.dnd,
            self.location,
            self.mobile,
            self.wifi,
            self.bt,
            self.battery,
            self.percent,
        ):
            self.append(widget)

    def update(self, st):
        mobile = mobilemodel.bar(st.get("mobile"), bool(st.get("airplane")))
        self.sim_locked = bool(mobile and mobile.get("locked"))
        self.mobile.set_visible(mobile is not None)
        if mobile is not None:
            set_icon(self.mobile, mobile["icon"])
            tips = {
                "Airplane mode": _("Airplane mode"),
                "SIM locked": _("SIM locked"),
                "Searching": _("Searching"),
                "Mobile network off": _("Mobile network off"),
            }
            self.mobile.set_tooltip_text(tips.get(mobile.get("tip"), mobile.get("tip") or ""))

        self.location.set_visible(bool(st.get("location_in_use")))
        self.dnd.set_visible(bool(st.get("dnd")))

        wifi = st.get("wifi") or {}
        set_icon(self.wifi, status.wifi_icon(wifi))
        if wifi.get("state") == "connected":
            text = wifi.get("ssid") or _("WiFi connected")
            if wifi.get("rssi") is not None:
                # Translators: WiFi network name and signal strength in dBm.
                text = _("%(ssid)s, %(rssi)d dBm") % {"ssid": text, "rssi": wifi["rssi"]}
        elif wifi.get("state") == "absent":
            text = _("No WiFi device")
        else:
            text = _("WiFi not connected")
        self.wifi.set_tooltip_text(text)

        powered = st.get("bluetooth")
        if powered is None:
            set_icon(self.bt, "bluetooth-hardware-disabled-symbolic")
            self.bt.set_tooltip_text(_("No Bluetooth adapter"))
        elif powered:
            set_icon(self.bt, "bluetooth-active-symbolic")
            self.bt.set_tooltip_text(_("Bluetooth on"))
        else:
            set_icon(self.bt, "bluetooth-disabled-symbolic")
            self.bt.set_tooltip_text(_("Bluetooth off"))

        percent, state = st.get("battery") or (None, None)
        set_icon(self.battery, status.battery_icon(percent, state))
        if percent is None:
            self.percent.set_label("")
        else:
            # Translators: battery level in the status bar.
            self.percent.set_label(_("%d%%") % percent)
        charging = state in ("Charging", "Full")
        self.battery.set_tooltip_text(_("Charging") if charging else _("On battery"))


class StatusBar(Gtk.Window):
    def __init__(self, app, shell, monitor):
        super().__init__(application=app)
        self.shell = shell
        self.monitor = monitor
        self.add_css_class("duo-bar")
        self.set_decorated(False)

        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-bar")
        LayerShell.set_layer(self, LayerShell.Layer.TOP)
        LayerShell.set_monitor(self, monitor)
        for edge in (LayerShell.Edge.TOP, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
            LayerShell.set_anchor(self, edge, True)
        LayerShell.set_exclusive_zone(self, BAR_HEIGHT)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        self.set_default_size(-1, BAR_HEIGHT)
        self.part = barmodel.WHOLE
        self.operator_known = False
        self.grid_open = False

        self.clock = Gtk.Label()
        self.clock.add_css_class("clock")

        self.operator = Gtk.Label()
        self.operator.add_css_class("operator")
        self.operator.set_visible(False)
        self.keyboard = _button(
            "input-keyboard-symbolic",
            _("Keyboard"),
            lambda: shell.toggle_keyboard(self.connector()),
        )
        self.apps = _button(
            "view-app-grid-symbolic", _("Apps"), lambda: shell.toggle_grid(self.monitor)
        )
        # Only while the edge swipes are off: a swipe up held still opens it.
        self.windows = _button("focus-windows-symbolic", _("Windows"), shell.toggle_overview)
        self.windows.set_visible(False)

        # While the screen is recorded: for how long, and a tap ends it.
        self.record = Gtk.Button()
        self.record.add_css_class("recording")
        self.record.set_can_focus(False)
        self.record.set_valign(Gtk.Align.CENTER)
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        line.append(Gtk.Image.new_from_icon_name("media-playback-stop-symbolic"))
        self.record_time = Gtk.Label()
        line.append(self.record_time)
        self.record.set_child(line)
        self.record.set_tooltip_text(_("Stop recording"))
        self.record.update_property([Gtk.AccessibleProperty.LABEL], [_("Stop recording")])
        self.record.connect("clicked", lambda _b: shell.recording.stop())
        self.record.set_visible(False)
        self.recorded = False

        # The status icons: tapping them opens the quick menu.
        icons = self.icons = StatusIcons()
        tap = Gtk.GestureClick()
        tap.connect("released", lambda *_a: self._icons_tapped())
        icons.add_controller(tap)

        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        right.set_valign(Gtk.Align.CENTER)
        for widget in (self.record, icons, self.keyboard, self.windows, self.apps):
            right.append(widget)
        right.set_margin_end(2)

        # The newest notifications' app icons, after the clock.
        self.notes = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.notes.add_css_class("notes")
        self.notes.set_valign(Gtk.Align.CENTER)
        notes_tap = Gtk.GestureClick()
        notes_tap.connect("released", lambda *_a: shell.toggle_quick(self.monitor))
        self.notes.add_controller(notes_tap)
        self.notes_key = None
        # The clock: a tap opens Clocks' alarms on this panel.
        clock_tap = Gtk.GestureClick()
        clock_tap.connect("released", lambda *_a: shell.open_alarms(self.connector()))
        self.clock.add_controller(clock_tap)
        self.clock.update_property([Gtk.AccessibleProperty.DESCRIPTION], [_("Opens the alarms")])
        left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        left.set_valign(Gtk.Align.CENTER)
        left.append(self.clock)
        left.append(self.operator)
        left.append(self.notes)

        bar = Gtk.CenterBox()
        bar.set_start_widget(left)
        bar.set_end_widget(right)
        bar.set_size_request(-1, BAR_HEIGHT)
        self.set_child(bar)
        appmenu.closes_menus(self, shell)

        # Pull down: a drag that goes down from anywhere on the bar (seen
        # before the buttons; it claims the touch only once it is a pull).
        # The quick menu then comes down with the finger.
        self.pulled = None  # the quick menu under the finger
        self.finger = None
        pull = Gtk.GestureDrag()
        pull.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        pull.connect("drag-update", self._pull)
        pull.connect("drag-end", self._let_go)
        pull.connect("cancel", self._let_go)
        self.add_controller(pull)

    def set_home(self, home):
        """Over the home screen the bar has no ground of its own, and no
        buttons for what is on the page below (the apps, in its dock) or has
        no use there (the keyboard)."""
        if home == self.has_css_class("home"):
            return
        (self.add_css_class if home else self.remove_css_class)("home")
        self.keyboard.set_visible(not home)
        self._show_apps()

    def _show_apps(self):
        """The Apps button: not over the home screen, whose dock has it, and
        not over the app grid itself."""
        self.apps.set_visible(not self.grid_open and not self.has_css_class("home"))

    def set_part(self, part):
        """What this bar carries of the two panels' (barmodel.parts)."""
        if part == self.part:
            return
        self.part = part
        self._show_part()

    def _show_part(self):
        clock = self.part in barmodel.CLOCK
        self.clock.set_visible(clock)
        self.operator.set_visible(clock and self.operator_known)
        self.notes.set_visible(clock)
        self.icons.set_visible(self.part in barmodel.STATUS)
        self.record.set_visible(self.recorded and self.part in barmodel.STATUS)

    def show_recording(self, seconds):
        """How long the screen has been recorded, or None."""
        self.recorded = seconds is not None
        self.record.set_visible(self.recorded and self.part in barmodel.STATUS)
        if self.recorded:
            self.record_time.set_label(shotsmodel.clock(seconds))

    def _icons_tapped(self):
        # A locked SIM: its PIN dialog; otherwise the quick menu.
        if self.icons.sim_locked:
            self.shell.sim_prompt_check(self.connector(), force=True)
        else:
            self.shell.toggle_quick(self.monitor)

    def _pull(self, gesture, dx, dy):
        if self.pulled is None:
            if dy < PULL_DOWN or abs(dx) > dy:
                return
            quick = self.shell.pull_quick(self.connector())
            if quick is None:
                return
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.pulled, self.finger = quick, slidemodel.Finger()
        _ok, _x, y = gesture.get_start_point()
        shown = slidemodel.shown_at(y + dy, self.monitor.get_geometry().height)
        self.finger.at(GLib.get_monotonic_time() / 1e6, shown)
        self.pulled.pull_to(shown)

    def _let_go(self, *_args):
        quick, self.pulled = self.pulled, None
        if quick is not None:
            quick.pull_end(self.finger.speed(GLib.get_monotonic_time() / 1e6))

    def connector(self):
        return self.monitor.get_connector()

    def update(self, st):
        """Show a Shell state dict (see main.Shell.status)."""
        now = GLib.DateTime.new_now_local()
        # Translators: the status bar clock, a GLib.DateTime format.
        self.clock.set_label(now.format(timefmt.hm()) or "")

        self.icons.update(st)
        mobile = mobilemodel.bar(st.get("mobile"), bool(st.get("airplane"))) or {}
        self.operator_known = bool(mobile.get("text"))
        self._show_part()
        self.operator.set_label(mobile.get("text") or "")

        if oskpolicy.button_lit(
            st.get("keyboard"), st.get("osk_away"), st.get("osk_output"), self.connector()
        ):
            self.keyboard.add_css_class("on")
        else:
            self.keyboard.remove_css_class("on")
        self.grid_open = self.connector() in (st.get("grids_open") or [])
        self._show_apps()
        if st.get("overview"):
            self.windows.add_css_class("on")
        else:
            self.windows.remove_css_class("on")

        notes = st.get("notifications") or []
        key = tuple((n.id, n.small_icon()) for n in notes)
        if key != self.notes_key:
            self.notes_key = key
            child = self.notes.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.notes.remove(child)
                child = nxt
            for n in notes:
                image = icon_image(n.small_icon(), 18)
                image.add_css_class("note")
                image.set_tooltip_text(n.app_name or n.summary)
                self.notes.append(image)
