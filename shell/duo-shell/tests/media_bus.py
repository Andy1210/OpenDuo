"""media.MediaWatch on a real session bus with a stand-in player:

    dbus-run-session -- python3 tests/media_bus.py

Exit code 0 when everything holds."""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gi.repository import Gio, GLib  # noqa: E402

from duoshell import media  # noqa: E402
from duoshell import mediamodel as model  # noqa: E402

XML = """<node><interface name="org.mpris.MediaPlayer2">
<method name="Raise"/><property name="Identity" type="s" access="read"/>
<property name="CanRaise" type="b" access="read"/></interface>
<interface name="org.mpris.MediaPlayer2.Player"><method name="PlayPause"/><method name="Next"/>
<property name="PlaybackStatus" type="s" access="read"/>
<property name="Metadata" type="a{sv}" access="read"/>
<property name="CanPause" type="b" access="read"/>
<property name="CanGoNext" type="b" access="read"/></interface></node>"""


class Player:
    def __init__(self, name, title):
        address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None
        )
        self.status, self.title, self.called = "Playing", title, []
        for iface in Gio.DBusNodeInfo.new_for_xml(XML).interfaces:
            self.bus.register_object(model.PATH, iface, self.call, self.get, None)
        self.own = Gio.bus_own_name_on_connection(
            self.bus, model.PREFIX + name, Gio.BusNameOwnerFlags.NONE, None, None
        )

    def call(self, _c, _s, _p, _i, method, _args, invocation):
        self.called.append(method)
        if method == "PlayPause":
            self.say("Paused" if self.status == "Playing" else "Playing")
        invocation.return_value(None)

    def get(self, _c, _s, _p, _i, prop):
        return {
            "Identity": GLib.Variant("s", "Stand-in"),
            "PlaybackStatus": GLib.Variant("s", self.status),
            "Metadata": GLib.Variant("a{sv}", {"xesam:title": GLib.Variant("s", self.title)}),
        }.get(prop, GLib.Variant("b", True))

    def say(self, status):
        self.status = status
        changed = {"PlaybackStatus": GLib.Variant("s", status)}
        self.bus.emit_signal(
            None,
            model.PATH,
            media.PROPS,
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (model.PLAYER, changed, [])),
        )

    def quit(self):
        self.bus.close_sync(None)


failures = []


def check(what, holds):
    end = time.monotonic() + 3
    while not holds() and time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.002)
    ok = holds()
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def title():
    return watch.front and watch.front["title"]


first = Player("first", "One")
told = []
watch = media.MediaWatch(lambda: told.append(1))
check("a player that was there before", lambda: title() == "One")
second = Player("second.instance_1", "Two")
check("one that comes and plays takes the card", lambda: title() == "Two")
watch.act("toggle")
check("paused by the button: the other one plays on", lambda: title() == "One")
check("the press reached it", lambda: second.called == ["PlayPause"])
watch.act("previous")
watch.act("next")
check("next, and no way back", lambda: first.called in (["Next"], ["Previous", "Next"]))
check("its window comes forward", lambda: watch.show_app() and "Raise" in first.called)
first.quit()
check("gone: the paused one is left", lambda: title() == "Two")
Gio.bus_own_name_on_connection(
    second.bus, model.PREFIX + "other", Gio.BusNameOwnerFlags.NONE, None, None
)
check("a second name of the same program", lambda: len(watch.players) == 2)
second.say("Playing")
check(
    "what it says holds for both",
    lambda: {p["status"] for p in watch.players.values()} == {"Playing"},
)
second.quit()
check("nobody", lambda: watch.front is None and not watch.players and not watch.raw)
sys.exit(bool(failures))
