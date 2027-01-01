"""The media players on the session bus (MPRIS), as the quick menu's card and
the lock screen's show them (mediamodel.py decides which). Nothing is polled:
a player that comes, goes or changes says so. What is played is never logged.
"""

from gi.repository import Gio, GLib

from . import mediamodel as model

PROPS = "org.freedesktop.DBus.Properties"
DBUS = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")


def log(*args):
    print("duo-shell: media:", *args, flush=True)


class MediaWatch:
    """`front`: the player shown (mediamodel.player), or None; `on_change()`
    when it, or anything it says, changed."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.players = {}  # bus name -> mediamodel.player
        self.raw = {}  # bus name -> (root properties, player properties)
        self.owners = {}  # bus name -> unique name (signals come from those)
        self.order = []
        self.front = None
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.bus.signal_subscribe(
            DBUS[0],
            DBUS[2],
            "NameOwnerChanged",
            DBUS[1],
            model.ROOT,
            Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE,
            self._owner_changed,
        )
        self.bus.signal_subscribe(
            None,
            PROPS,
            "PropertiesChanged",
            model.PATH,
            None,
            Gio.DBusSignalFlags.NONE,
            self._changed,
        )
        self._ask(*DBUS, "ListNames", None, self._got_names)

    def _ask(self, name, path, iface, method, args, done, *extra):
        def finished(bus, result):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error:
                reply = None  # gone again, or not a player after all
            done(reply, *extra)

        self.bus.call(
            name,
            path,
            iface,
            method,
            args,
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            3000,
            None,
            finished,
        )

    def _got_names(self, reply):
        for name in reply[0] if reply else ():
            if name.startswith(model.PREFIX):
                self._ask(
                    *DBUS,
                    "GetNameOwner",
                    GLib.Variant("(s)", (name,)),
                    lambda r, n: r and self._came(n, r[0]),
                    name,
                )

    def _owner_changed(self, _bus, _sender, _path, _iface, _signal, params):
        name, _old, new = params.unpack()
        if not name.startswith(model.PREFIX):
            return
        self._went(name)
        if new:
            self._came(name, new)

    def _came(self, name, owner):
        self.owners[name] = owner
        self.raw[name] = ({}, {})
        for i, iface in enumerate((model.ROOT, model.PLAYER)):
            self._ask(
                owner,
                model.PATH,
                PROPS,
                "GetAll",
                GLib.Variant("(s)", (iface,)),
                self._got_all,
                name,
                owner,
                i,
            )

    def _got_all(self, reply, name, owner, which):
        if reply is None or self.owners.get(name) != owner:
            return
        self.raw[name][which].update(reply[0])
        self._read(name)

    def _went(self, name):
        self.owners.pop(name, None)
        self.raw.pop(name, None)
        if name in self.order:
            self.order.remove(name)
        if self.players.pop(name, None) is not None:
            self._choose()

    def _changed(self, _bus, sender, _path, _iface, _signal, params):
        iface, changed, gone = params.unpack()
        if iface not in (model.ROOT, model.PLAYER):
            return
        # One program may have several names, all of the same player.
        for name in [n for n, owner in self.owners.items() if owner == sender]:
            self._told(name, sender, iface, changed, gone)

    def _told(self, name, sender, iface, changed, gone):
        which = (model.ROOT, model.PLAYER).index(iface)
        props = self.raw[name][which]
        props.update(changed)
        for key in gone:
            props.pop(key, None)
        self._read(name)
        if gone:  # changed, but the player wants to be asked for it
            self._ask(
                sender,
                model.PATH,
                PROPS,
                "GetAll",
                GLib.Variant("(s)", (iface,)),
                self._got_all,
                name,
                sender,
                which,
            )

    def _read(self, name):
        new = model.player(name, *self.raw[name])
        old = self.players.get(name)
        if new == old:
            return
        if old is None or new["status"] != old["status"]:
            if name in self.order:
                self.order.remove(name)
            self.order.append(name)
        self.players[name] = new
        self._choose()

    def _choose(self):
        front = model.front(self.players, self.order)
        if front != self.front:
            self.front = front
            self.on_change()

    # -- the buttons -------------------------------------------------------------------

    def _tell(self, iface, method):
        self._ask(
            self.front["name"],
            model.PATH,
            iface,
            method,
            None,
            lambda reply: reply is None and log("%s: the player refused" % method),
        )

    def act(self, action):
        if self.front is not None and self.front.get(action) is True:
            self._tell(model.PLAYER, model.METHODS[action])

    def show_app(self):
        """The player's own window comes forward; whether it can."""
        if self.front is None or not self.front["can_raise"]:
            return False
        self._tell(model.ROOT, "Raise")
        return True
