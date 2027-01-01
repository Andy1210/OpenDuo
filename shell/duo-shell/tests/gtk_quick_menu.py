"""The quick menu's work under GTK 4 (tests/run-gtk.sh): the real QuickMenu,
notification store and status bar with a stand-in shell. Checked: a second
opening and a refresh with nothing new build no card and draw nothing again,
a new, a replaced, a dismissed notification touch only their own card (the
order too), "Clear all" tells its watchers once, and a bar told the same
state again is not drawn. Exit code 0 when everything holds."""

import os
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from duoshell import bar, mediamodel, notifications, quickmenu, shots, shotsmodel, undo  # noqa: E402

failures = []


class NoLayerShell:
    """The container has no layer shell: its calls do nothing here."""

    def __getattr__(self, _name):
        return self

    def __call__(self, *_args, **_kwargs):
        return None


bar.LayerShell = notifications.LayerShell = quickmenu.LayerShell = undo.LayerShell = NoLayerShell()


class Monitor:
    def get_connector(self):
        return "DSI-1"

    def get_geometry(self):
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = 0, 0, 538, 757
        return r


class Center(notifications.NotificationCenter):
    """The store and its changes, without the bus and the banners."""

    def __init__(self, on_change):
        self.store = notifications.notifystore.Store()
        self.on_change = on_change
        self.banners = {}
        self.held = {}
        self.local_actions = {}
        self.conn = None
        self.told = []  # (id, reason) as the apps hear it

    def _signal(self, name, variant):
        self.told.append(variant.unpack())

    def show_banner(self, _n):
        pass

    def add(self, summary, replaces=0):
        n, _old = self.store.notify("App", replaces, "", summary, "", [], {}, -1, time.time())
        self.on_change()
        return n.id


class Shell:
    def __init__(self):
        self.state = {"battery": (57, "Discharging"), "wifi": {"state": "connected"}}
        self.wc_state = {}
        self.changes = 0
        self.pressed = []
        self.bar = None
        self.lit = True
        self.panel_layout = {}
        self.screenshots = types.SimpleNamespace(take=lambda *a: self.pressed.append(a))
        self.recording = shots.Recording(self, os.path.join(HERE, "fake_recorder.py"))
        self.quick = None
        self.notifications = Center(self.changed)
        self.media = types.SimpleNamespace(
            front=None, act=self.pressed.append, show_app=lambda: True
        )

    def changed(self):
        self.changes += 1
        if self.quick is not None:
            self.quick.refresh_notifications()

    def recording_changed(self):
        self.bar.show_recording(self.recording.seconds())
        if self.quick is not None:
            self.quick.refresh_recording()

    def __getattr__(self, name):
        """What a surface calls and this test does not look at; what the
        shell only sometimes has (its agents) it has not."""
        if name in ("haptics", "dnd", "location", "volume_keys"):
            raise AttributeError(name)
        return lambda *_args: None


def check(what, ok):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def spin(ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.002)


def frames(window, fn):
    """The frames a window draws after fn(), once it has come to rest
    (broadway draws a frame late, a second after its cause at times)."""
    seen = []
    clock = window.get_frame_clock()
    handler = clock.connect("paint", lambda _c: seen.append(1))
    for _ in range(10):
        seen.clear()
        spin(1500)
        if not seen:
            break
    fn()
    spin(1500)
    clock.disconnect(handler)
    return len(seen)


def idle(window, fn):
    """The frames fn() costs when it should cost none: what fn() itself draws
    comes every time, a late frame of broadway's does not."""
    return min(frames(window, fn) for _ in range(2)) if frames(window, fn) else 0


def picture(window, name):
    """To $OUT. Right after a change broadway has nothing to draw yet."""
    for _ in range(20):
        snapshot = Gtk.Snapshot()
        w, h = window.get_width(), window.get_height()
        Gtk.WidgetPaintable.new(window.get_child()).snapshot(snapshot, w, h)
        node = snapshot.to_node()
        if node is not None:
            break
        spin(100)
    texture = window.get_renderer().render_texture(node, None)
    texture.save_to_png(os.path.join(os.environ.get("OUT", "/tmp"), "quick-%s.png" % name))


def children(box):
    out = []
    child = box.get_first_child()
    while child is not None:
        out.append(child)
        child = child.get_next_sibling()
    return out


def run():
    from duoshell import look

    for text in (look.css("green"), None):
        css = Gtk.CssProvider()
        if text:
            css.load_from_string(text)
        else:
            css.load_from_path(os.path.join(os.path.dirname(HERE), "duoshell", "style.css"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    app = Gtk.Application(application_id="org.duo2os.ShellTest")
    app.register(None)
    shell = Shell()
    center = shell.notifications
    undone = undo.Undo(app, lambda _name: Monitor())
    center.shell = types.SimpleNamespace(lit=True, undo=undone)

    status_bar = shell.bar = bar.StatusBar(app, shell, Monitor())
    status_bar.update(shell.state)
    status_bar.present()
    spin(800)
    again = idle(status_bar, lambda: status_bar.update(shell.state))
    check("the same state draws the bar %d times" % again, again == 0)
    shell.state["battery"] = (15, "Discharging")
    check("another one does", frames(status_bar, lambda: status_bar.update(shell.state)) > 0)

    ids = [center.add("Message %d" % i) for i in range(12)]
    quick = shell.quick = quickmenu.QuickMenu(app, shell, Monitor())
    quick.set_default_size(538, 757)
    quick.open_menu()
    spin(1200)
    first = children(quick.list)
    check("a card each", len(first) == 12)
    quick.refresh()
    quick.refresh_notifications()
    check("the same cards after a refresh", children(quick.list) == first)
    # The flashlight is asked every second while the menu is open.
    again = idle(quick, lambda: (quick.refresh(), quick.refresh_notifications()))
    check("nothing new draws the menu %d times" % again, again == 0)

    new = center.add("New")
    now = children(quick.list)
    check("a new one comes first, the others stay", len(now) == 13 and now[1:] == first)
    center.dismiss(ids[5], "DSI-1")
    left = [w for i, w in enumerate(first) if i != 11 - 5]
    check("one dismissed: the others stay", children(quick.list) == now[:1] + left)
    center.add("Replaced", replaces=ids[0])
    after = children(quick.list)
    check("a replaced one is built again and moves up", after[0] not in now)
    check("the rest keep their order", after[1:] == now[:1] + left[:-1])
    check("the store's order", list(quick.cards) and center.store.newest_first()[1].id == new)

    before = shell.changes
    center.clear("DSI-1")
    check("clear all is one change", shell.changes == before + 1)
    check("and an empty list", not children(quick.list) and quick.empty.get_visible())
    before = shell.changes
    center.clear("DSI-1")
    check("clearing nothing is none", shell.changes == before)

    # Closed ones come back for a moment, and only then the apps hear of it.
    check("the first one is settled by the next", center.told == [(ids[5], 2)])
    spin(300)
    check("a pill says so", undone.pill is not None and undone.pill.get_mapped())
    picture(undone.pill, "undo")
    undone.pill.button.emit("clicked")
    back = [n.id for n in center.store.newest_first()]
    check("all back, in their order", len(back) == 12 and back[1] == new and len(center.told) == 1)
    check("and on the menu", len(children(quick.list)) == 12 and undone.pill is None)
    center.dismiss(ids[1], "DSI-1")
    center.dismiss(ids[2], "DSI-1")
    again = center.notify("App", ids[2], "", "Goes on", "", [], {}, -1)
    undone.undo()
    check(
        "one its app goes on with is not doubled", again == ids[2] and len(center.store.items) == 11
    )
    center.dismiss(ids[3], "DSI-1")
    center.close(ids[3], 3)
    undone.undo()
    check("one its app closed stays closed", center.store.get(ids[3]) is None)
    check("each told once", center.told[1:] == [(ids[1], 2), (ids[3], 3)])
    center.clear("DSI-1")
    undone.settle()
    check("the rest", len(center.told) == 13 and not center.held)
    # No panel to offer it on: closed for good at once.
    undone.monitor_named = lambda _name: None
    lone = center.add("Lone")
    center.dismiss(lone, "DSI-9")
    check("no panel, told at once", center.told[-1] == (lone, 2) and not center.held)
    undone.monitor_named = lambda _name: Monitor()

    # Closing builds nothing; opening again shows what is there, unasked.
    kept = [center.add("Kept %d" % i) for i in range(3)]
    before = children(quick.list)
    asked = []
    refresh, quick.refresh = quick.refresh, lambda: (asked.append(1), refresh())
    quick.close_menu()
    check("no refresh while it closes", not asked)
    spin(900)
    check("it is away", not quick.get_visible())
    quick.open_menu()
    check("nor in the call that opens it", not asked and quick.get_visible())
    check("the same cards", children(quick.list) == before and len(kept) == 3)
    spin(1500)
    check("refreshed once it stands", bool(asked) and quick.slide.shown == 1.0)

    # A finger pulls it, lets go on the way back, then pulls it again.
    quick.close_menu()
    spin(900)
    quick.pull_begin()
    quick.pull_to(0.4)
    check("it is where the finger is", quick.slide.shown == 0.4)
    quick.pull_end(-2.0)
    spin(900)
    check("let go upwards: away", not quick.get_visible())
    quick.pull_begin()
    quick.pull_to(0.1)
    quick.pull_end(0.0)
    spin(900)
    check("a short pull opens it", quick.get_visible() and quick.slide.shown == 1.0)
    quick.close_now()
    check("the screen went dark: away at once", not quick.get_visible())

    # What plays has a card, and keeps it while paused.
    quick.open_menu()
    spin(900)
    check("no card while nothing plays", not quick.media.get_mapped())
    song = mediamodel.player(
        "org.mpris.MediaPlayer2.test",
        {"Identity": "Music"},
        {
            "PlaybackStatus": "Playing",
            "CanPause": True,
            "CanGoNext": True,
            "Metadata": {"xesam:title": "A long way home " * 6, "xesam:artist": ["Ann Example"]},
        },
    )
    shell.media.front = song
    quick.update_soon()
    spin(300)
    check("the card of what plays", quick.media.get_mapped())
    check(
        "it is no wider than the menu",
        quick.sheet.measure(Gtk.Orientation.HORIZONTAL, -1)[0] <= 538,
    )
    picture(quick, "media")
    buttons = quick.media.buttons
    check("no way back: greyed", not buttons["previous"].get_sensitive())
    buttons["toggle"].emit("clicked")
    buttons["next"].emit("clicked")
    check("its buttons", shell.pressed == ["toggle", "next"])
    icon = buttons["toggle"].get_child().get_icon_name()
    shell.media.front = dict(song, status="Paused")
    quick.update_soon()
    check("paused: it offers play", icon != buttons["toggle"].get_child().get_icon_name())
    again = idle(quick, quick.update_soon)
    check("the same song draws the menu %d times" % again, again == 0)
    shell.media.front = None
    quick.update_soon()
    check("gone with the player", not quick.media.get_visible())
    quick.close_now()

    # A screenshot and a recording begin once the menu is away.
    shell.pressed.clear()
    quick.open_menu()
    spin(900)
    quick.screenshot.emit("clicked")
    check("no picture with the menu in it", not shell.pressed)
    spin(900)
    check("then of this panel", shell.pressed == [("DSI-1", shots.CLEAR_MS)])
    folder = tempfile.mkdtemp()
    shotsmodel.recording_dir = lambda: folder
    quick.open_menu()
    spin(900)
    quick.record.emit("clicked")
    check("nothing recorded yet", shell.recording.state is None)
    spin(2500)
    check(
        "recording: the bar says so",
        shell.recording.state == "on" and status_bar.record.get_mapped(),
    )
    check("for how long: %s" % status_bar.record_time.get_label(), shell.recording.seconds() >= 1)
    picture(status_bar, "recording")
    quick.open_menu()
    spin(900)
    check("the tile too", quick.record.has_css_class("on"))
    check(
        "and the button of the hidden tiles",
        quick.record.title.get_label() in quick.more_label.get_label(),
    )
    status_bar.record.emit("clicked")
    spin(600)
    check("a tap ends it", shell.recording.state is None and not status_bar.record.get_visible())
    newest = center.store.newest_first()[0]
    check("its file", newest.summary == "Recording saved" and len(os.listdir(folder)) == 1)
    quick.close_now()
    status_bar.destroy()

    # Every tile is on the menu, those behind "More" once it is open.
    quick.open_menu()
    spin(900)
    check("More is closed", not quick.windows.get_mapped() and quick.wifi.get_mapped())
    quick.more_button.emit("clicked")
    spin(300)
    hidden = [k for k, t in quick.tiles.items() if not t.get_mapped()]
    check("all the tiles: %s missing" % hidden, hidden == ["display"])
    quick.toggle_power()
    spin(200)
    check("the power choices", quick.power.get_mapped())
    print("ok" if not failures else "%d failed" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
