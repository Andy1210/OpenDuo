"""The Bluetooth page's answers under GTK 4 + libadwaita (tests/run-gtk.sh
tests/gtk_bluetooth_page.py), with the real bluetooth.Bluez on a stand-in bus: a
headset not in pairing mode gives a dialog that says what to do, a pairing the
user refuses in the agent's question gives none, one the device takes back does,
and a pairing that works gives no dialog. A picture of the page to $OUT."""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)  # gtk_battery_page's helpers (python3 -I adds no script directory)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib  # noqa: E402
from gtk_battery_page import render, spin  # noqa: E402

OUT = os.environ.get("OUT", "/tmp")
PATH = "/org/bluez/hci0/dev_H1"


class FakeBus:
    """The system bus with BlueZ on it: one adapter, one headset; Pair fails as told."""

    def __init__(self):
        self.pair_error = None
        self.pending = None

    def signal_subscribe(self, *_a):
        return 1

    def signal_unsubscribe(self, _id):
        pass

    def register_object(self, *_a):
        return 1

    def call_sync(self, _bus, _path, _iface, method, *_a):
        objects = {
            "/org/bluez/hci0": {"org.bluez.Adapter1": {"Powered": GLib.Variant("b", True)}},
            PATH: {
                "org.bluez.Device1": {
                    "Name": GLib.Variant("s", "Buds"),
                    "Adapter": GLib.Variant("o", "/org/bluez/hci0"),
                    "Paired": GLib.Variant("b", False),
                }
            },
        }
        return (
            GLib.Variant("(a{oa{sa{sv}}})", (objects,)) if method == "GetManagedObjects" else None
        )

    def call(self, _bus, _path, _iface, method, *args):
        done = args[-1]
        if method == "Pair":
            self.pending = done
        elif done is not None:
            GLib.idle_add(lambda: done(self, None) and False)

    def call_finish(self, res):
        if res is not None:
            raise res

    def answer_pair(self, error):
        err = None
        if error:
            err = Gio.DBusError.new_for_dbus_error("org.bluez.Error." + error, error)
        self.pending(self, err)


class Invocation:
    def return_value(self, _v):
        pass

    def return_dbus_error(self, _name, _message):
        pass


def main():
    os.environ["HOME"] = tempfile.mkdtemp()
    from duosettings import bluetooth, pages
    from duosettings import main as dmain

    bus = FakeBus()
    real_get = Gio.bus_get_sync
    bluetooth.Gio.bus_get_sync = lambda *_a: bus
    said = []
    real_inform = pages.inform

    def inform(window, heading, body):
        said.append((heading, body))
        return real_inform(window, heading, body)

    pages.inform = inform
    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    st = {}

    def activate(a):
        st["win"] = dmain.Window(a)
        st["win"].set_default_size(538, 757)
        st["win"].present()

    app.connect("activate", activate)
    app.register(None)
    app.activate()
    spin(800)
    win, failures = st["win"], []
    win.open_tag("bluetooth")
    spin(500)
    page = win.current
    Gio.bus_get_sync = real_get
    dev = page.bt.devices()[0]

    # A search tells the signal strength over and over: the rows stay.
    def device_told(**props):
        page.bt.objects[PATH]["org.bluez.Device1"].update(props)
        page.changed_soon()
        spin(400)

    rows = list(page.near_rows)
    device_told(RSSI=-60)
    if len(rows) != 1 or page.near_rows != rows:
        failures.append("a new signal strength rebuilt the rows")
    device_told(Name="Buds 2")
    if [r.get_title() for r in page.near_rows] != ["Buds 2"]:
        failures.append("a new name is not shown")
    device_told(Name="Buds")

    page.pair(dev)
    bus.answer_pair("AuthenticationRejected")
    spin(500)
    want = "Buds did not accept the pairing. Put it in pairing mode and try again."
    if said != [("Pairing failed", want)]:
        failures.append("rejected: %r" % said)
    render(win, os.path.join(OUT, "bluetooth-rejected.png"))

    def question(method="RequestConfirmation"):
        args = GLib.Variant("(ou)", (PATH, 123456))
        if method == "RequestAuthorization":
            args = GLib.Variant("(o)", (PATH,))
        page.bt._agent_call(None, None, None, None, method, args, Invocation())
        spin(300)

    for method in ("RequestConfirmation", "RequestAuthorization"):
        said.clear()
        page.pair(dev)
        question(method)
        page.dialog.close()  # the user's Cancel
        spin(500)
        bus.answer_pair("AuthenticationFailed")
        spin(300)
        if said:
            failures.append("%s refused by the user: %r" % (method, said))

    page.pair(dev)
    question()
    page.bt._agent_call(None, None, None, None, "Cancel", GLib.Variant("()", ()), Invocation())
    spin(500)
    bus.answer_pair("AuthenticationCanceled")
    spin(300)
    if len(said) != 1 or "interrupted" not in said[0][1]:
        failures.append("taken back by the device: %r" % said)

    said.clear()
    page.pair(dev)
    bus.answer_pair(None)
    spin(300)
    if said:
        failures.append("paired: %r" % said)
    page.hidden()
    for f in failures:
        print("FAIL", f)
    print("bluetooth page: %s" % ("ok" if not failures else "%d failures" % len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
