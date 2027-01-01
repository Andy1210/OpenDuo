"""A stand-in shell for the widget tests and the pictures (gtk_*.py): the
state a phone would have, no bus, no compositor. Fictional names only."""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, Gio, GLib, Graphene, Gsk, Gtk  # noqa: E402

from duoshell import look, notifications, widgets  # noqa: E402


class NoLayerShell:
    """The container has no layer shell: its calls do nothing here."""

    def __getattr__(self, _name):
        return self

    def __call__(self, *_args, **_kwargs):
        return None


def no_layer_shell(*modules):
    for module in modules:
        module.LayerShell = NoLayerShell()


class Monitor:
    """A panel of the phone: its name, its place, its size."""

    def __init__(self, name="DSI-1", width=538, height=757):
        self.name, self.width, self.height = name, width, height

    def get_connector(self):
        return self.name

    def get_geometry(self):
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = 0, 0, self.width, self.height
        return r

    def connect(self, *_args):
        return 0


class Center(notifications.NotificationCenter):
    """The store and its changes, without the bus and the banners."""

    def __init__(self, on_change=lambda: None):
        self.store = notifications.notifystore.Store()
        self.on_change = on_change
        self.banners = {}
        self.local_actions = {}
        self.conn = None

    def add(self, summary, body="", app="App", icon="", hints=None, actions=(), ago=0, replaces=0):
        n, _old = self.store.notify(
            app, replaces, icon, summary, body, list(actions), hints or {}, -1, time.time() - ago
        )
        self.on_change()
        return n.id


class Shell:
    def __init__(self):
        self.state = {
            "battery": (82, "Discharging"),
            "wifi": {"state": "connected", "ssid": "Home", "rssi": -52},
            "bluetooth": True,
            "keyboard": False,
            "mobile": {
                "present": True, "enabled": True, "state": "connected", "signal": 80,
                "operator": "Example Mobile", "data": True, "sim": True,
            },
        }  # fmt: skip
        self.wc_state = {"hinge_gap": True, "pose": "both", "overview": False}
        self.notifications = Center()
        self.volume_keys = type("Keys", (), {"level": (0.38, False), "ask": lambda self: None})()

    def __getattr__(self, name):
        if name in ("haptics", "dnd", "location", "media", "recording"):
            raise AttributeError(name)
        return lambda *_args: None


APPS = (
    ("Phone", "org.gnome.Calls"), ("Messages", "sm.puri.Chatty"), ("Browser", "firefox-esr"),
    ("Files", "org.gnome.Nautilus"), ("Contacts", "org.gnome.Contacts"),
    ("Calculator", "org.gnome.Calculator"), ("Clocks", "org.gnome.clocks"),
    ("Text Editor", "org.gnome.TextEditor"), ("Calendar", "org.gnome.Calendar"),
    ("Software", "org.gnome.Software"), ("Weather", "org.gnome.Weather"),
    ("Pictures", "org.gnome.Loupe"), ("Music", "io.bassi.Amberol"),
)  # fmt: skip


class Info:
    """An installed app, as Gio.AppInfo tells it. ICONS_DIR has the icons
    the container has not."""

    def __init__(self, name, icon):
        self.name = name
        directory = os.environ.get("APP_ICONS", "/icons")
        self.icon = Gio.ThemedIcon.new("application-x-executable")
        for ending in (".svg", ".png"):
            path = os.path.join(directory, icon + ending)
            if os.path.exists(path):
                self.icon = Gio.FileIcon.new(Gio.File.new_for_path(path))

    def get_name(self):
        return self.name

    get_display_name = get_name

    def get_icon(self):
        return self.icon

    def get_id(self):
        return self.name + ".desktop"


def dress(prefs=None):
    """The stylesheet and the user's look, as main.Shell sets them."""
    light = os.environ.get("STYLE") == "light"
    prefs = dict(look.DEFAULT, light=light, **(prefs or {}))
    display = Gdk.Display.get_default()
    colours, style = Gtk.CssProvider(), Gtk.CssProvider()
    colours.load_from_string(
        look.css(prefs["palette"], light=light)
        + look.wall_css(prefs["palette"], light and not os.environ.get("GROUND"))
    )
    with open(os.path.join(os.path.dirname(HERE), "duoshell", "style.css")) as f:
        style.load_from_string(look.scaled(f.read(), os.environ.get("TEXT", "normal")))
    Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", not light)
    for css in (colours, style):
        Gtk.StyleContext.add_provider_for_display(
            display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    Gtk.IconTheme.get_for_display(display).add_search_path(
        os.path.join(os.path.dirname(HERE), "icons")
    )
    widgets.plates().fixed_scale = 2.5
    widgets.plates().set_look(prefs)
    return colours


def spin(ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.002)


def picture(widget, path, scale=2, ground=None):
    """The widget as it is laid out now, as a PNG."""
    for _ in range(100):
        if not widgets.plates().waiting:
            break
        spin(50)
    else:
        raise SystemExit("the icons' plates were not drawn")
    w, h = widget.get_width(), widget.get_height()
    # the first snapshot after a relayout can come out empty under broadway
    paintable = Gtk.WidgetPaintable.new(widget)
    paintable.snapshot(Gtk.Snapshot(), w, h)
    spin(400)
    node = None
    for _ in range(20):
        snap = Gtk.Snapshot()
        snap.scale(scale, scale)
        if ground is not None:
            colour = Gdk.RGBA()
            colour.parse(ground)
            snap.append_color(colour, Graphene.Rect().init(0, 0, w, h))
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is not None:
            break
        spin(100)
    renderer = Gsk.CairoRenderer()
    renderer.realize_for_display(Gdk.Display.get_default())
    view = Graphene.Rect().init(0, 0, w * scale, h * scale)
    renderer.render_texture(node, view).save_to_png(path)
    renderer.unrealize()
    print("%s: %d x %d" % (os.path.basename(path), w, h), flush=True)
