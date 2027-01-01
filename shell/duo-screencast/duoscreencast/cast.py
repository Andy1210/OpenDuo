"""The ScreenCast portal as an app uses it, for the recorder (../record) and
duo-screencast-test."""

import os

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

PORTAL = "org.freedesktop.portal.Desktop"
OBJECT = "/org/freedesktop/portal/desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"


class Refused(Exception):
    """The portal said no: `code` 1 the user, 2 something else."""

    def __init__(self, method, code):
        super().__init__("%s: response %d" % (method, code))
        self.code = code


class Portal:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")
        self.n = 0

    def token(self):
        self.n += 1
        return "duo_screencast_%d_%d" % (os.getpid(), self.n)

    def call(self, iface, method, args_fn, timeout_s=180):
        """Call a portal method that answers with a Request's Response
        signal; returns (response code, results dict)."""
        token = self.token()
        path = "/org/freedesktop/portal/desktop/request/%s/%s" % (self.sender, token)
        loop = GLib.MainLoop()
        got = {}

        def on_response(_conn, _sender, _path, _iface, _signal, params):
            code, results = params.unpack()
            got["code"], got["results"] = code, results
            loop.quit()

        # Subscribed before the call (the path is known from the token), so
        # a quick Response is not missed.
        sub = self.bus.signal_subscribe(
            PORTAL, REQUEST, "Response", path, None, Gio.DBusSignalFlags.NONE, on_response
        )
        self.bus.call_sync(
            PORTAL, OBJECT, iface, method, args_fn(token), None, Gio.DBusCallFlags.NONE, -1, None
        )
        GLib.timeout_add_seconds(timeout_s, loop.quit)
        loop.run()
        self.bus.signal_unsubscribe(sub)
        if "code" not in got:
            raise RuntimeError("%s.%s: no answer in %d s" % (iface, method, timeout_s))
        return got["code"], got["results"]


class Cast:
    """One session with one panel, which the user picks in the chooser."""

    def __init__(self, portal=None):
        self.portal = portal or Portal()
        self.session = self._ask(
            "CreateSession",
            lambda t: GLib.Variant(
                "(a{sv})",
                (
                    {
                        "handle_token": GLib.Variant("s", t),
                        "session_handle_token": GLib.Variant("s", t + "_s"),
                    },
                ),
            ),
        )["session_handle"]
        self._ask(
            "SelectSources",
            lambda t: GLib.Variant(
                "(oa{sv})",
                (
                    self.session,
                    {
                        "handle_token": GLib.Variant("s", t),
                        "types": GLib.Variant("u", 1),  # monitor
                        "multiple": GLib.Variant("b", False),
                        "cursor_mode": GLib.Variant("u", 1),  # hidden
                    },
                ),
            ),
        )
        streams = (
            self._ask(
                "Start",
                lambda t: GLib.Variant(
                    "(osa{sv})", (self.session, "", {"handle_token": GLib.Variant("s", t)})
                ),
            ).get("streams")
            or []
        )
        if not streams:
            raise RuntimeError("Start: no stream")
        self.node, self.props = streams[0]

    def _ask(self, method, args_fn):
        code, results = self.portal.call(SCREENCAST, method, args_fn)
        if code != 0:
            raise Refused(method, code)
        return results

    def remote(self):
        """A connection to PipeWire for the stream (each reader takes its own)."""
        reply, fds = self.portal.bus.call_with_unix_fd_list_sync(
            PORTAL,
            OBJECT,
            SCREENCAST,
            "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (self.session, {})),
            GLib.VariantType("(h)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            None,
        )
        return fds.get(reply.unpack()[0])

    def on_closed(self, callback):
        """The portal ended the session itself."""
        self.portal.bus.signal_subscribe(
            PORTAL,
            SESSION,
            "Closed",
            self.session,
            None,
            Gio.DBusSignalFlags.NONE,
            lambda *_a: callback(),
        )

    def close(self):
        self.portal.bus.call_sync(
            PORTAL, self.session, SESSION, "Close", None, None, Gio.DBusCallFlags.NONE, -1, None
        )
