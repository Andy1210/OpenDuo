"""The quick menu: pulled down from a panel's status bar.

A wlr-layer-shell surface on the overlay layer covering its panel (status bar
included: its own top row says the same), keyboard none (nothing to type, the
window's text field keeps the focus). One solid sheet (slide.py: it comes down
with the finger or by itself, and only moves). Top to bottom:

- the day and the date, and three round buttons: Settings, Lock, Power (it
  shows Screen off, Restart and Power off; the last two ask first);
- four wide tiles with their state: WiFi (the radio), Mobile data
  (duo2-wwan), Bluetooth (BlueZ; a radio rfkill-blocked by airplane mode is
  freed first), Sound (haptics.py: a tap goes to the next of the four sound
  modes, sound and vibration / sound only / vibration only / silent;
  feedbackd's profile and strength);
- four small ones: Airplane mode (WiFi, Bluetooth and the modem off; WiFi and
  Bluetooth can come back on one by one), Flashlight (torchmodel.py: the
  camera's flash LED as a torch; read again every second while the menu
  shows, so it follows a switch-off from elsewhere), Location (location.py:
  geoclue's agent), Do not disturb (dnd.py: no banners, notifications and
  calls silent but for the exceptions, alarms ring);
- "More": Screenshot (of this panel, once the menu is away) and Record screen
  (shots.py); Hotspot (hotspot/: shares mobile data over WiFi; the devices on
  it), Auto-rotate (duo-posed's auto_rotate; shown as "sensors off" while
  duo-posed only logs), Keyboard (sm.puri.OSK0), Hinge gap (duo-wc), Panels,
  Laptop mode (duo-wc's set_laptop: one panel a desk, the other a keyboard
  and a touchpad; laptopmodel.tile), Windows (duo-wc's task overview) and,
  with a display plugged in, Display. The button names those that are on;
- brightness (both panels), only where /sys/class/backlight has the panels,
  and the volume (volumeosd.VolumeKeys: the keys' own level);
- what plays (mediacard.py), while something does or is paused;
- the notifications, newest first: swipe one sideways to dismiss it, tap it
  for its default action; "Clear all".

A tile that is on is a full pill in the accent; one that is off is dark with
tighter corners, so its state shows without the colour. A small tile says a
state only when it is neither on nor off. There is no pose switch: the two
panels are one canvas, a window is carried to one panel, a half or both, and
the poses come from the sensors.

A long press on a tile with a Settings page (quickpages.py: WiFi, Bluetooth,
Hotspot, Mobile data -> SIM card ...) closes the menu and opens Duo Settings
on that page, also on a greyed tile (Mobile data without a SIM); a short
press is the tile's toggle.

Opened by a swipe down from the top edge (duo-wc's gesture, also over a
fullscreen app), dragging down on the status bar or tapping its status
icons, or by root's OpenQuickMenu on the system bus (shellbus.py: tests and
screenshots without a touch). Closed by the handle at the bottom (a tap, or
pushed up, as the top line can be), a swipe up from the bottom edge, Back (a
side swipe), or the screen going off.

Opening it does as little as it can: the menu is kept up to date while it is
hidden (main.Shell.refresh_quicks, when nothing else happens), and what is
read from the system anew comes after the motion.
"""

from gi.repository import Gio, GLib, Gtk, Pango
from gi.repository import Gtk4LayerShell as LayerShell

from . import (
    displaymodel,
    dndmodel,
    hapticsmodel,
    hotspot,
    hotspotmodel,
    laptopmodel,
    mobilemodel,
    penscroll,
    quickpages,
    shots,
    shotsmodel,
    system,
    timefmt,
    torchmodel,
    volume,
    wc,
)
from .bar import StatusIcons
from .i18n import _, ngettext
from .latest import Latest
from .mediacard import MediaCard
from .notifications import card, when_text
from .slide import Slide, finger_taken, follow_push, room_below
from .slidemodel import opens
from .slider import ThickSlider
from .widgets import icon_button, set_icon

GAP = 10  # px between tiles
TORCH_POLL_MS = 1000


def tile_grid(wide, small):
    """The tiles in equal columns (tests/gtk_quick_tiles.py lays this out at
    a panel's width)."""
    grid = Gtk.Grid(column_spacing=GAP, row_spacing=GAP, column_homogeneous=True)
    cells = quickpages.cells(len(wide), len(small))
    for tile, (col, row, span) in zip([*wide, *small], cells):
        grid.attach(tile, col, row, span, 1)
    return grid


def tile_at(grid, x, y):
    """The tile under (x, y) in the grid's coordinates, greyed ones too."""
    w = grid.pick(x, y, Gtk.PickFlags.INSENSITIVE)
    while w is not None and w is not grid:
        if isinstance(w, Tile):
            return w
        w = w.get_parent()
    return None


def hold_opens_pages(grid, on_hold):
    """A long press on a tile with a Settings page: on_hold(tile, page).
    The gesture sits on the grid, not on each tile: a greyed (insensitive)
    tile gets no events of its own, and Mobile data without a SIM should
    still lead to the SIM page. It claims the touch when it fires, which
    cancels the tile's click; on a tile without a page it steps aside and
    the press is a tap. GTK's long-press time, as the app grid's."""
    hold = Gtk.GestureLongPress()
    hold.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def pressed(gesture, x, y):
        tile = tile_at(grid, x, y)
        page = quickpages.page_for(tile.key) if tile is not None else None
        if page is None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        finger_taken(grid)
        tile.held_at = GLib.get_monotonic_time() / 1e6
        on_hold(tile, page)

    hold.connect("pressed", pressed)
    grid.add_controller(hold)
    return hold


def _wrapping(label):
    """A tile's line: wraps (between words, inside a word only when one
    word does not fit) to at most two lines, then ellipsizes."""
    label.set_wrap(True)
    label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_lines(2)
    label.set_ellipsize(Pango.EllipsizeMode.END)


class Tile(Gtk.Button):
    """`wide`: the icon beside the name and its state; else the icon over the
    name, with a state only when it is neither on nor off."""

    def __init__(self, icon, title, callback, key=None, wide=False):
        super().__init__()
        self.key = key  # quickpages.TILE_PAGES
        self.wide = wide
        self.held_at = None
        self.said = None
        self.add_css_class("tile")
        self.add_css_class("wide" if wide else "small")
        self.set_can_focus(False)
        self.set_focus_on_click(False)
        self.image = Gtk.Image.new_from_icon_name(icon)
        self.image.set_pixel_size(22)
        self.title = Gtk.Label(label=title)
        self.title.add_css_class("title")
        self.sub = Gtk.Label(label="")
        self.sub.add_css_class("sub")
        self.sub.set_visible(False)
        for label in (self.title, self.sub):
            _wrapping(label)
        if wide:
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            text.set_valign(Gtk.Align.CENTER)
            # the rest of the tile: a line wraps only where the tile is too narrow
            text.set_hexpand(True)
            for label in (self.title, self.sub):
                label.set_xalign(0)
                text.append(label)
            box.append(self.image)
            box.append(text)
        else:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.image.set_margin_bottom(4)
            for label in (self.title, self.sub):
                label.set_justify(Gtk.Justification.CENTER)
            box.append(self.image)
            box.append(self.title)
            box.append(self.sub)
        # GtkButton gives its child the tile's whole height: centre it.
        box.set_valign(Gtk.Align.CENTER)
        self.set_child(box)
        self.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.connect("clicked", lambda _b: self._clicked(callback))

    def _clicked(self, callback):
        # the end of a long press that opened Settings is no tap
        held, self.held_at = self.held_at, None
        if quickpages.swallow_click(held, GLib.get_monotonic_time() / 1e6):
            return
        callback()

    def show(self, on, sub, icon=None):
        if on != self.has_css_class("on"):
            (self.add_css_class if on else self.remove_css_class)("on")
        if sub != self.said:
            self.said = sub
            self.update_property([Gtk.AccessibleProperty.DESCRIPTION], [sub])
            self.sub.set_label(sub)
            self.sub.set_visible(bool(sub) and (self.wide or sub not in (_("On"), _("Off"))))
        if icon:
            set_icon(self.image, icon)


class QuickMenu(Gtk.Window):
    def __init__(self, app, shell, monitor):
        super().__init__(application=app)
        self.shell = shell
        self.monitor = monitor
        self.add_css_class("duo-quick")
        self.set_decorated(False)
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "duo-quick")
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
        LayerShell.set_exclusive_zone(self, -1)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)

        self.slide = Slide("top")
        sheet = self.sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sheet.add_css_class("sheet")
        sheet.set_hexpand(True)
        sheet.set_vexpand(True)
        self.slide.append(sheet)
        self.closing = None  # True on its way out
        self.stale = False  # something changed during the motion
        self.idle = None  # the update of a hidden menu, waiting for a quiet moment
        self.brightness_writes = Latest(
            lambda v, done: system.helper("brightness", v, done=lambda _ok: done())
        )

        # The bar's own line, on the sheet: the menu covers the bar.
        line = Gtk.CenterBox()
        line.add_css_class("status-line")
        self.time = Gtk.Label(xalign=0)
        self.time.add_css_class("clock")
        self.icons = StatusIcons()
        line.set_start_widget(self.time)
        line.set_end_widget(self.icons)
        sheet.append(line)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.add_css_class("content")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=GAP)
        header.add_css_class("header")
        day = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        day.set_hexpand(True)
        day.set_valign(Gtk.Align.CENTER)
        self.day = Gtk.Label(xalign=0)
        self.day.add_css_class("day")
        self.date = Gtk.Label(xalign=0)
        self.date.add_css_class("date")
        day.append(self.day)
        day.append(self.date)
        header.append(day)
        for icon, label, action in (
            ("emblem-system-symbolic", _("Settings"), self.open_settings),
            ("system-lock-screen-symbolic", _("Lock"), self.lock),
            ("system-shutdown-symbolic", _("Power"), self.toggle_power),
        ):
            header.append(icon_button(icon, label, action, "round"))
        content.append(header)
        content.append(self._power_choices())

        self.wifi = Tile(
            "network-wireless-symbolic", _("WiFi"), self.toggle_wifi, "wifi", wide=True
        )
        self.bt = Tile(
            "bluetooth-active-symbolic", _("Bluetooth"), self.toggle_bt, "bluetooth", wide=True
        )
        self.rotate = Tile(
            "rotation-allowed-symbolic", _("Auto-rotate"), self.toggle_rotate, "rotate"
        )
        self.keyboard = Tile(
            "input-keyboard-symbolic", _("Keyboard"), self.toggle_keyboard, "keyboard"
        )
        self.gap = Tile("view-dual-symbolic", _("Hinge gap"), self.toggle_gap, "gap")
        self.windows = Tile("focus-windows-symbolic", _("Windows"), self.open_overview, "windows")
        # Which panels are used: both (the sensors decide), or one only.
        self.panels = Tile("video-display-symbolic", _("Panels"), self.toggle_panels, "panels")
        # Laptop mode (duo-wc: one panel a desk, the other a keyboard and a touchpad).
        self.laptop = Tile(laptopmodel.ICON, _("Laptop mode"), self.toggle_laptop, "laptop")
        # A display plugged in: a desk or the phone's mirror (displaymodel;
        # only while one is connected).
        self.display = Tile("video-display-symbolic", _("Display"), self.toggle_display, "display")
        self.display.set_visible(False)
        # Mobile data (duo2-wwan honours the switch; a locked SIM: its PIN).
        self.data = Tile(
            "network-cellular-symbolic", _("Mobile data"), self.toggle_data, "data", wide=True
        )
        # The hotspot (duo2-hotspot; its state file, watched while shown).
        self.hotspot = Tile(hotspotmodel.ICON, _("Hotspot"), self.toggle_hotspot, "hotspot")
        self._hotspot_error = None
        self._hotspot_watch = hotspot.Watch(lambda: self.get_visible() and self.refresh())
        # Airplane mode (the helper blocks WiFi + Bluetooth, duo2-wwan the modem).
        self.airplane = Tile(
            mobilemodel.AIRPLANE_ICON, _("Airplane mode"), self.toggle_airplane, "airplane"
        )
        # Location (the shell is geoclue's agent: off, no app learns where
        # the phone is, and the GNSS engine stays off).
        self.location = Tile(
            "location-services-active-symbolic", _("Location"), self.toggle_location, "location"
        )
        # The sound mode (feedbackd's profile and strength: the ringtone, the
        # message sounds, the vibrations; a tap is the next of the four).
        self.vibration = Tile(
            hapticsmodel.MODE_ICONS[hapticsmodel.SOUND_VIBRATION],
            _("Sound"),
            self.toggle_vibration,
            "sound",
            wide=True,
        )
        # Do not disturb (dnd.py: GNOME's show-banners, Calls' ringer).
        self.dnd = Tile(
            "notifications-disabled-symbolic", _("Do not disturb"), self.toggle_dnd, "dnd"
        )
        # The flashlight (torchmodel.py: the camera's flash LED through the
        # kernel's LED class; read every second while the menu shows).
        self.torch = Tile(torchmodel.ICON_OFF, _("Flashlight"), self.toggle_torch, "torch")
        # A picture of this panel, and a film of one (shots.py).
        self.screenshot = Tile(
            "applets-screenshooter-symbolic", _("Screenshot"), self.take_screenshot, "screenshot"
        )
        self.record = Tile(
            "media-record-symbolic", _("Record screen"), self.toggle_recording, "record"
        )
        self.after = None  # once it is away
        self._torch_led = torchmodel.find()
        self._torch_timer = None
        tiles = self.tiles = {
            tile.key: tile
            for tile in (
                self.wifi,
                self.data,
                self.bt,
                self.vibration,
                self.airplane,
                self.torch,
                self.location,
                self.dnd,
                self.screenshot,
                self.record,
                self.hotspot,
                self.rotate,
                self.keyboard,
                self.gap,
                self.panels,
                self.laptop,
                self.windows,
                self.display,
            )
        }
        grids = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=GAP)
        grids.add_css_class("tiles")
        grids.append(
            tile_grid([tiles[k] for k in quickpages.WIDE], [tiles[k] for k in quickpages.SMALL])
        )
        # The seldom used ones: shown at once, nothing grows (a height that
        # moves lays the whole menu out at every frame).
        self.more = tile_grid([], [tiles[k] for k in quickpages.MORE])
        self.more.set_visible(False)
        grids.append(self.more)
        # A long press: the tile's Settings page (quickpages.py).
        hold_opens_pages(grids, lambda _tile, page: self.open_settings(page))
        content.append(grids)
        self.more_button = Gtk.Button()
        self.more_button.add_css_class("more")
        self.more_button.set_can_focus(False)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_halign(Gtk.Align.CENTER)
        self.more_label = Gtk.Label(label=_("More"))
        self.more_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.more_arrow = Gtk.Image.new_from_icon_name("pan-down-symbolic")
        row.append(self.more_label)
        row.append(self.more_arrow)
        self.more_button.set_child(row)
        self.more_button.connect("clicked", lambda _b: self.show_more(not self.more.get_visible()))
        content.append(self.more_button)

        sliders = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=GAP)
        sliders.add_css_class("sliders")
        self.brightness = None
        if system.has_backlight():
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=GAP)
            self.brightness = ThickSlider(
                "display-brightness-symbolic", _("Brightness"), self._brightness_changed, lower=1
            )
            row.append(self.brightness)
            # Automatic brightness (duo-brightness): the slider then sets
            # the user's offset on the light curve.
            self.auto_brightness = Gtk.ToggleButton(label=_("Auto"))
            self.auto_brightness.add_css_class("auto")
            self.auto_brightness.set_can_focus(False)
            self.auto_brightness.set_tooltip_text(_("Automatic brightness"))
            self.auto_brightness.update_property(
                [Gtk.AccessibleProperty.LABEL], [_("Automatic brightness")]
            )
            self.auto_brightness.connect("toggled", self._auto_brightness_toggled)
            row.append(self.auto_brightness)
            sliders.append(row)
        self._brightness_timer = None
        self._brightness_quiet = False
        self.volume = ThickSlider("audio-volume-high-symbolic", _("Volume"), self._volume_changed)
        sliders.append(self.volume)
        content.append(sliders)
        self.media = MediaCard(self._media, self._media_tapped)
        content.append(self.media)

        # Notifications.
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        head.add_css_class("list-head")
        title = Gtk.Label(label=_("Notifications"), xalign=0)
        title.set_hexpand(True)
        self.clear = Gtk.Button(label=_("Clear all"))
        self.clear.set_can_focus(False)
        self.clear.connect("clicked", lambda _b: self.shell.notifications.clear(self.connector()))
        head.append(title)
        head.append(self.clear)
        content.append(head)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.list.add_css_class("notes")
        self.cards = {}  # nid -> (its Notification, the card in the list)
        content.append(self.list)
        self.empty = Gtk.Label(label=_("No notifications"))
        self.empty.add_css_class("empty")
        content.append(self.empty)

        scroll = self.scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(content)
        sheet.append(scroll)

        handle = Gtk.Button()
        handle.add_css_class("handle")
        handle.set_can_focus(False)
        grip = Gtk.Box()
        grip.add_css_class("grip")
        grip.set_halign(Gtk.Align.CENTER)
        grip.set_valign(Gtk.Align.CENTER)
        handle.set_child(grip)
        handle.set_tooltip_text(_("Close"))
        handle.update_property([Gtk.AccessibleProperty.LABEL], [_("Close")])
        handle.connect("clicked", lambda _b: self.close_menu())
        sheet.append(handle)
        # A swipe up anywhere on it, once its list has no more to scroll.
        follow_push(
            self.slide,
            lambda _x, _y: room_below(scroll.get_vadjustment()),
            self._caught,
            self.close_menu,
            self._come_in,
        )
        self.set_child(self.slide)

    def _power_choices(self):
        """Behind the Power button: Screen off, Restart, Power off, and the
        question before the last two."""
        self.power = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=GAP, homogeneous=True)
        self.power.add_css_class("power")
        for icon, label, action in (
            ("weather-clear-night-symbolic", _("Screen off"), self.screen_off),
            ("system-reboot-symbolic", _("Restart"), lambda: self.ask("reboot")),
            ("system-shutdown-symbolic", _("Power off"), lambda: self.ask("poweroff")),
        ):
            self.power.append(Tile(icon, label, action))
        self.power.set_visible(False)

        self.confirm = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.confirm.add_css_class("confirm")
        self.confirm_label = Gtk.Label(xalign=0)
        self.confirm_label.set_hexpand(True)
        self.confirm_label.set_wrap(True)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.set_can_focus(False)
        cancel.connect("clicked", lambda _b: self.confirm.set_visible(False))
        self.confirm_go = Gtk.Button()
        self.confirm_go.add_css_class("destructive")
        self.confirm_go.set_can_focus(False)
        self.confirm_go.connect("clicked", lambda _b: self.confirmed())
        self.confirm.append(self.confirm_label)
        self.confirm.append(cancel)
        self.confirm.append(self.confirm_go)
        self.confirm.set_visible(False)
        self.pending = None
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        both.append(self.power)
        both.append(self.confirm)
        return both

    def connector(self):
        return self.monitor.get_connector()

    # -- open / close ---------------------------------------------------------------

    def open_menu(self):
        """Comes down by itself (a swipe duo-wc told, a tap, the remote)."""
        self.shell.quick_opens(self)
        self._appear()
        self._come_in()

    def _appear(self):
        """On the panel, as it was kept while hidden (or as far as it is
        still in: a menu on its way out turns back)."""
        self.closing = self.after = None
        if self.get_visible():
            return
        self.power.set_visible(False)
        self.confirm.set_visible(False)
        self.scroll.get_vadjustment().set_value(0)
        self._show_time()
        self.slide.place(0.0)
        self.present()

    def _come_in(self, speed=0.0):
        if self.get_visible():  # not dark meanwhile
            self.slide.run(1.0, self._opened, speed)

    def _caught(self):
        """Under a finger: neither coming nor going."""
        self.closing = self.after = None

    def _opened(self):
        """In, and still: now what the system says."""
        self.stale = False
        self.refresh()
        self.refresh_notifications()
        keys = getattr(self.shell, "volume_keys", None)
        if keys is not None:
            keys.ask()
        if self._torch_timer is None:
            self._torch_timer = GLib.timeout_add(TORCH_POLL_MS, self._torch_poll)
        self.shell.quick_changed()

    def pull_begin(self):
        """A finger pulls the bar down: the menu comes with it."""
        self.shell.quick_opens(self)
        self._appear()

    def pull_to(self, shown):
        self.slide.place(shown)

    def pull_end(self, speed):
        if not self.get_visible():
            return  # the screen went dark under the finger
        if opens(speed):
            self._come_in(speed)
        else:
            self.close_menu(speed)

    def show_more(self, on):
        self.more.set_visible(on)
        set_icon(self.more_arrow, "pan-up-symbolic" if on else "pan-down-symbolic")
        self._name_more()

    def _name_more(self):
        """What is on behind "More", while it is closed."""
        on = [
            tile.title.get_label()
            for tile in (self.record, self.hotspot, self.panels, self.laptop, self.display)
            if tile.get_visible() and tile.has_css_class("on")
        ]
        if self.more.get_visible():
            text = _("Less")
        elif on:
            # Translators: the button for more tiles, and those of them that are on.
            text = _("More (on: %s)") % ", ".join(on)
        else:
            text = _("More")
        if self.more_label.get_label() != text:
            self.more_label.set_label(text)

    def update_soon(self):
        """Something it shows changed. An open menu says so at once, one that
        moves when it stands, a hidden one when nothing else happens: so it
        has nothing to catch up with as it opens."""
        if self.slide.moving():
            self.stale = True
        elif self.get_visible():
            self.refresh()
            self.refresh_notifications()
        elif self.idle is None:
            self.idle = GLib.idle_add(self._update_hidden, priority=GLib.PRIORITY_LOW)

    def _update_hidden(self):
        self.idle = None
        self.refresh()
        self.refresh_notifications()
        # The texts are measured now, not in the first frame.
        if not self.get_realized():
            self.realize()  # the surface and its renderer
        width = self.monitor.get_geometry().width
        self.sheet.measure(Gtk.Orientation.VERTICAL, width)
        return False

    def open_settings(self, page=None):
        """Duo Settings (shell/duo-settings) on this panel, like the app grid
        starts an app: the next window here, then a launch with a token (a
        running Settings comes forward). With a page (a tile's long press):
        `duo-settings PAGE`, the desktop file's program with the page, with
        the same launch context, as its own actions (Battery) do."""
        info = Gio.DesktopAppInfo.new("org.duo2os.Settings.desktop")
        if info is None:
            return
        app = info
        if page:
            cmd = quickpages.commandline(info.get_executable(), page)
            try:
                app = Gio.AppInfo.create_from_commandline(
                    cmd,
                    info.get_name(),
                    Gio.AppInfoCreateFlags.SUPPORTS_STARTUP_NOTIFICATION,
                )
            except (GLib.Error, TypeError) as e:
                print("duo-shell: Settings %s: %s" % (page, e), flush=True)
                app = info
        try:
            wc.request("expect_window", output=self.monitor.get_connector())
        except (OSError, RuntimeError, ValueError) as e:
            print("duo-shell: expect_window: %s" % e, flush=True)
        try:
            app.launch([], self.get_display().get_app_launch_context())
            if page:
                print("duo-shell: Settings on its %s page" % page, flush=True)
        except GLib.Error as e:
            print("duo-shell: Settings: %s" % e.message, flush=True)
        self.close_menu()

    def close_menu(self, speed=0.0):
        """Goes up, then away."""
        if self.get_visible() and self.closing is None:
            self.closing = True
            self.slide.run(0.0, self._closed, speed)

    def _closed(self):
        self.closing = None
        if self._torch_timer is not None:
            GLib.source_remove(self._torch_timer)
            self._torch_timer = None
        self.set_visible(False)
        if self.stale:
            self.stale = False
            self.update_soon()
        self.shell.quick_changed()
        after, self.after = self.after, None
        if after is not None:
            after()

    def close_now(self):
        """The screen went dark: away without the motion."""
        self.after = None
        if self.get_visible():
            self.slide.place(0.0)
            self._closed()

    def lock(self):
        """Locked (with a PIN set) and dark, as the power key leaves it."""
        self.shell.lock_from_menu()
        self.screen_off()

    def toggle_power(self):
        self.confirm.set_visible(False)
        self.power.set_visible(not self.power.get_visible())

    def toggle(self):
        if self.get_visible() and self.closing is None:
            self.close_menu()
        else:
            self.open_menu()

    # -- what it shows ----------------------------------------------------------------

    def _show_time(self):
        now = GLib.DateTime.new_now_local()
        self.time.set_label(now.format(timefmt.hm()) or "")
        self.day.set_label(now.format("%A") or "")
        self.date.set_label(now.format(timefmt.day_month()) or "")

    def refresh(self):
        st = self.shell.state
        wcs = self.shell.wc_state or {}
        self._show_time()
        self.icons.update(st)

        blocked = system.rfkill_blocked("wlan")
        wifi = st.get("wifi") or {}
        hs = hotspotmodel.read_state()
        if blocked is None:
            self.wifi.show(False, _("No WiFi device"))
        elif hotspotmodel.wifi_held(hs):
            self.wifi.show(False, _("Off (hotspot on)"), "network-wireless-disabled-symbolic")
        elif blocked:
            self.wifi.show(False, _("Off"), "network-wireless-disabled-symbolic")
        elif wifi.get("state") == "connected":
            self.wifi.show(True, wifi.get("ssid") or _("Connected"), "network-wireless-symbolic")
        else:
            self.wifi.show(True, _("Not connected"), "network-wireless-symbolic")

        bt = st.get("bluetooth")
        if bt is None:
            self.bt.show(False, _("No adapter"), "bluetooth-hardware-disabled-symbolic")
        else:
            self.bt.show(
                bt,
                _("On") if bt else _("Off"),
                "bluetooth-active-symbolic" if bt else "bluetooth-disabled-symbolic",
            )

        rot = system.read_auto_rotate()
        if rot == "on":
            self.rotate.show(True, _("On"), "rotation-allowed-symbolic")
        elif rot == "dry":
            self.rotate.show(False, _("Sensors only log"), "rotation-locked-symbolic")
        elif rot == "off":
            self.rotate.show(False, _("Locked"), "rotation-locked-symbolic")
        else:
            self.rotate.show(False, _("No duo-posed"), "rotation-locked-symbolic")

        agent = getattr(self.shell, "location", None)
        if agent is None:
            self.location.show(False, _("No geoclue"), "location-services-disabled-symbolic")
        elif agent.enabled:
            self.location.show(
                True, _("In use") if agent.in_use else _("On"), "location-services-active-symbolic"
            )
        else:
            self.location.show(False, _("Off"), "location-services-disabled-symbolic")

        haptics = getattr(self.shell, "haptics", None)
        mode = haptics.mode if haptics is not None else None
        if mode is None:
            self.vibration.show(False, _("No feedbackd"))
        else:
            labels = {
                hapticsmodel.SOUND_VIBRATION: _("Sound and vibration"),
                hapticsmodel.SOUND: _("Sound only"),
                hapticsmodel.VIBRATION: _("Vibration only"),
                hapticsmodel.SILENT: _("Silent"),
            }
            self.vibration.show(
                mode != hapticsmodel.SILENT, labels[mode], hapticsmodel.MODE_ICONS[mode]
            )

        dnd = getattr(self.shell, "dnd", None)
        if dnd is None or not dnd.available:
            self.dnd.show(False, _("Not available"))
        else:
            on, _sub = dndmodel.tile(dnd.on)
            self.dnd.show(
                on,
                _("On") if on else _("Off"),
                "notifications-disabled-symbolic"
                if on
                else "preferences-system-notifications-symbolic",
            )

        self.refresh_torch()
        self.refresh_recording()

        kb = bool(st.get("keyboard"))
        self.keyboard.show(kb, _("Shown") if kb else _("Hidden"))

        gap = wcs.get("hinge_gap", "on") == "on"
        self.gap.show(gap, _("On") if gap else _("Off"))

        self.windows.show(bool(wcs.get("overview")), "")

        sensitive, on, label = laptopmodel.tile(wcs)
        labels = {
            "On": _("On"),
            "Off": _("Off"),
            "Needs both panels": _("Needs both panels"),
            "Not available": _("Not available"),
        }
        self.laptop.show(on, labels.get(label, label))
        self.laptop.set_sensitive(sensitive)

        display = displaymodel.tile(wcs)
        self.display.set_visible(display is not None)
        if display is not None:
            on, label = display
            self.display.show(
                on, {"Desktop": _("Desktop"), "Mirror": _("Mirror")}.get(label, label)
            )

        airplane = bool(st.get("airplane"))
        sensitive, on, sub = mobilemodel.data_tile(st.get("mobile"), airplane)
        labels = {
            "No SIM": _("No SIM"),
            "SIM locked": _("SIM locked"),
            "Off": _("Off"),
            "On": _("On"),
            "Connected": _("Connected"),
            "Waiting for the network": _("Waiting for the network"),
            "Airplane mode": _("Airplane mode"),
        }
        self.data.show(
            on,
            labels.get(sub, sub),
            "network-cellular-symbolic" if sensitive else "network-cellular-disabled-symbolic",
        )
        self.data.set_sensitive(sensitive)
        sensitive, on, label, count = hotspotmodel.tile(hs, hotspotmodel.installed(), airplane)
        labels = {
            "Not installed": _("Not installed"),
            "Airplane mode": _("Airplane mode"),
            "Off": _("Off"),
            "On": _("On"),
            "No mobile data": _("No mobile data"),
            "devices": ngettext("%d device", "%d devices", count) % count,
        }
        sub = labels.get(label, label)
        if self._hotspot_error and not on:
            sub = self._hotspot_error
        self.hotspot.show(on, sub, hotspotmodel.ICON)
        self.hotspot.set_sensitive(sensitive)
        on, sub = mobilemodel.airplane_tile(airplane)
        self.airplane.show(
            on,
            _("On") if on else _("Off"),
            mobilemodel.AIRPLANE_ICON if on else "airplane-mode-disabled-symbolic",
        )

        panels = system.read_panels()
        labels = {"both": _("Both"), "left": _("Left only"), "right": _("Right only")}
        self.panels.show(panels in ("left", "right"), labels.get(panels, _("No duo-posed")))

        if self.brightness is not None:
            percent = system.backlight_percent()
            if (
                percent is not None
                and self._brightness_timer is None
                and not self.brightness_writes.busy
            ):
                self.brightness.set_value(percent)
            auto = system.read_auto_brightness()
            self.auto_brightness.set_visible(auto is not None)
            self._brightness_quiet = True
            self.auto_brightness.set_active(bool(auto))
            self._brightness_quiet = False
        self.refresh_volume()
        self.refresh_media()
        self._name_more()
        for n, widget in self.cards.values():
            text = when_text(n)
            if widget.when.get_label() != text:
                widget.when.set_label(text)

    def refresh_media(self):
        watch = getattr(self.shell, "media", None)
        self.media.show_player(watch.front if watch is not None else None)

    def _media(self, action):
        watch = getattr(self.shell, "media", None)
        if watch is not None:
            watch.act(action)

    def _media_tapped(self):
        """The player's window comes forward, on this panel."""
        watch = getattr(self.shell, "media", None)
        if watch is not None and watch.show_app():
            self.close_menu()

    def refresh_volume(self):
        level = getattr(getattr(self.shell, "volume_keys", None), "level", None)
        self.volume.set_sensitive(level is not None)
        if level is not None:
            self.volume.set_icon(volume.icon_name(*level))
            self.volume.set_value(0 if level[1] else volume.percent(level[0]))

    def refresh_torch(self):
        if self._torch_led is None:
            self._torch_led = torchmodel.find()  # the driver came later
        sensitive, on, label = torchmodel.tile(torchmodel.read(self._torch_led))
        labels = {
            "No flashlight": _("No flashlight"),
            "No access": _("No access"),
            "On": _("On"),
            "Off": _("Off"),
        }
        self.torch.show(on, labels[label], torchmodel.ICON_ON if on else torchmodel.ICON_OFF)
        self.torch.set_sensitive(sensitive)

    def refresh_recording(self):
        rec = getattr(self.shell, "recording", None)
        on = rec is not None and rec.state is not None
        seconds = rec.seconds() if on else None
        self.record.show(
            on, shotsmodel.clock(seconds) if seconds is not None else _("On") if on else _("Off")
        )
        self.record.set_sensitive(rec is not None and rec.available())

    def _torch_poll(self):
        if not self.get_visible():
            self._torch_timer = None
            return False
        self.refresh_torch()
        return True

    def refresh_notifications(self):
        """The list as the store has it. A card whose notification is still
        the same one stays (a replaced notification is a new object); only
        what came or went is built or removed."""
        center = self.shell.notifications
        items = center.store.newest_first()
        shown = {n.id: n for n in items}
        for nid, (n, widget) in list(self.cards.items()):
            if shown.get(nid) is not n:
                self.list.remove(widget)
                del self.cards[nid]
        before = None
        for n in items:
            if n.id in self.cards:
                widget = self.cards[n.id][1]
                if widget.get_prev_sibling() is not before:
                    self.list.reorder_child_after(widget, before)
            else:
                widget = card(
                    n,
                    on_dismiss=lambda nid=n.id: center.dismiss(nid, self.connector()),
                    on_tap=lambda nid=n.id: self._tap_notification(nid),
                    on_action=lambda key, nid=n.id: center.invoke(nid, key),
                )
                self.cards[n.id] = (n, widget)
                self.list.insert_child_after(widget, before)
            before = widget
        self.empty.set_visible(not items)
        self.clear.set_visible(bool(items))

    def _tap_notification(self, nid):
        n = self.shell.notifications.store.get(nid)
        if n is not None and n.has_default_action():
            self.shell.notifications.invoke(nid, "default")
            self.close_menu()

    # -- actions ----------------------------------------------------------------------

    def _wc(self, name, **args):
        try:
            return wc.request(name, **args)
        except (OSError, RuntimeError, ValueError) as e:
            print("duo-shell: %s: %s" % (name, e), flush=True)
            return None

    def toggle_wifi(self):
        blocked = system.rfkill_blocked("wlan")
        if blocked is None:
            return
        if hotspotmodel.wifi_held(hotspotmodel.read_state()):
            # The hotspot holds the WiFi client off: ask it back (beside the
            # hotspot, or the hotspot goes) instead of switching the radio.
            hotspot.run(["wifi-client", "on"], done=lambda _r: self.refresh())
            return
        system.helper("wifi", "on" if blocked else "off", done=lambda _ok: self.refresh())

    def toggle_bt(self):
        """BlueZ powers the adapter; one rfkill-blocked (airplane mode) is
        freed first (BlueZ refuses to power it while blocked)."""
        if self.shell.state.get("bluetooth"):
            self.shell.bluetooth.set_powered(False)
        elif system.rfkill_blocked("bluetooth"):
            system.helper(
                "bluetooth", "on", done=lambda _ok: self.shell.bluetooth.set_powered(True)
            )
        else:
            self.shell.bluetooth.set_powered(True)

    def toggle_hotspot(self, words=None):
        """On / off. When the hotspot cannot run beside the phone's WiFi
        connection and the user may switch it off for it, asks first."""
        words = words or hotspotmodel.toggle_words(hotspotmodel.read_state())
        self._hotspot_error = None
        if words[0] == "on":
            self.hotspot.show(True, _("Starting…"), hotspotmodel.ICON)

        def done(reply):
            if hotspotmodel.needs_wifi_off(reply):
                self.ask("hotspot-wifi-off")
            elif not reply.get("ok") and reply.get("code") != "not-confirmed":
                self._hotspot_error = _("Not started: %s") % (reply.get("error") or "?")
            self.refresh()

        hotspot.run(words, done=done)

    def toggle_dnd(self):
        dnd = getattr(self.shell, "dnd", None)
        if dnd is not None and dnd.available:
            dnd.toggle()  # dnd.py tells the shell; the tile follows

    def toggle_airplane(self):
        """Airplane mode on / off: the helper blocks (or frees again) WiFi and
        Bluetooth, duo2-wwan follows the switch file with the modem."""
        on = not system.read_airplane()

        def done(_ok):
            self.shell.airplane_changed()
            self.shell.bluetooth.refresh()

        system.helper("airplane", "on" if on else "off", done=done)

    def toggle_torch(self):
        state = torchmodel.read(self._torch_led)
        if state is not None and state["writable"]:
            torchmodel.write(self._torch_led, torchmodel.level(state, not torchmodel.is_on(state)))
        self.refresh_torch()

    def toggle_vibration(self):
        haptics = getattr(self.shell, "haptics", None)
        if haptics is not None:
            haptics.cycle()
        self.refresh()

    def toggle_location(self):
        agent = getattr(self.shell, "location", None)
        if agent is not None:
            agent.set_enabled(not agent.enabled)
        self.refresh()

    def take_screenshot(self):
        """Of what is under the menu."""
        self.after = lambda: self.shell.screenshots.take(self.connector(), shots.CLEAR_MS)
        self.close_menu()

    def toggle_recording(self):
        self.after = self.shell.recording.toggle
        self.close_menu()

    def toggle_rotate(self):
        rot = system.read_auto_rotate()
        if rot is None:
            return
        system.helper(
            "auto-rotate", "on" if rot == "off" else "off", done=lambda _ok: self.refresh()
        )

    def toggle_data(self):
        """Mobile data on / off (duo2-wwan watches the switch); a locked SIM
        asks for its PIN instead."""
        mobile = self.shell.state.get("mobile") or {}
        if mobile.get("state") == "locked":
            self.close_menu()
            self.shell.sim_prompt_check(self.monitor.get_connector(), force=True)
            return
        if not mobile.get("present"):
            return
        system.helper(
            "mobile-data",
            "off" if mobile.get("data") == "on" else "on",
            done=lambda _ok: self.refresh(),
        )

    def toggle_panels(self):
        """Both -> left only -> right only: duo-posed keeps to it (its
        `panels`), and the pose changes now (the shell's own request)."""
        current = system.read_panels()
        if current is None:
            return
        nxt = system.next_panels(current)
        pose = {
            "both": {"pose": "dual"},
            "left": {"pose": "single", "output": "DSI-1"},
            "right": {"pose": "single", "output": "DSI-2"},
        }[nxt]

        def done(_ok):
            self._wc("set_pose", **pose)
            self.refresh()

        system.helper("panels", nxt, done=done)

    def toggle_keyboard(self):
        self.shell.keyboard.set_visible(not self.shell.state.get("keyboard"))
        self.close_menu()

    def toggle_display(self):
        """A display: desk <-> mirror; the display changes, the menu stays."""
        switch = displaymodel.toggle(self.shell.wc_state)
        if switch is not None:
            request, args = switch
            self._wc(request, **args)

    def toggle_laptop(self):
        """Laptop mode on / off; the panels change under the menu: it closes."""
        self.close_menu()
        self._wc("set_laptop", laptop="toggle")

    def toggle_gap(self):
        gap = (self.shell.wc_state or {}).get("hinge_gap", "on")
        self._wc("set_hinge_gap", gap="off" if gap == "on" else "on")

    def open_overview(self):
        self.close_menu()
        self._wc("overview", action="open")

    def screen_off(self):
        self.close_menu()
        self._wc("set_power", output="all", power="off")

    def ask(self, what):
        self.pending = what
        if what == "reboot":
            self.confirm_label.set_label(_("Restart the phone now?"))
            self.confirm_go.set_label(_("Restart"))
        elif what == "hotspot-wifi-off":
            self.confirm_label.set_label(
                _(
                    "The hotspot cannot run beside this WiFi connection. "
                    "Switch WiFi off for it? (An ssh session over WiFi drops.)"
                )
            )
            self.confirm_go.set_label(_("Switch WiFi off"))
        else:
            self.confirm_label.set_label(_("Power off the phone now?"))
            self.confirm_go.set_label(_("Power off"))
        self.confirm.set_visible(True)

    def confirmed(self):
        what, self.pending = self.pending, None
        self.confirm.set_visible(False)
        if what in ("reboot", "poweroff"):
            print("duo-shell: %s (quick menu)" % what, flush=True)
            system.helper(what)
        elif what == "hotspot-wifi-off":
            self.toggle_hotspot(["on", "--wifi-off"])

    def _volume_changed(self, value):
        self.shell.volume_keys.slide(value)
        self.volume.set_icon(volume.icon_name(*volume.slid(value)))

    def _brightness_changed(self, _value):
        # At most a few writes a second while the finger moves.
        if self._brightness_timer is None:
            self._brightness_timer = GLib.timeout_add(120, self._brightness_write)

    def _auto_brightness_toggled(self, button):
        if self._brightness_quiet:
            return
        system.helper("auto-brightness", "on" if button.get_active() else "off")

    def _brightness_write(self):
        self._brightness_timer = None
        self.brightness_writes.set(int(self.brightness.get_value()))
        return False
