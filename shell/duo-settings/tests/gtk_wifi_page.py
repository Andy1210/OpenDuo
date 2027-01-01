"""The Wi-Fi page's list under GTK 4 + libadwaita (tests/run-gtk.sh): made
from given answers, it keeps its rows while nothing it shows changed and
makes them again when something did."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402
from gtk_battery_page import spin  # noqa: E402


def net(ssid, signal=-50, security="psk"):
    return {"ssid": ssid, "signal": signal, "security": security}


def main():
    from duosettings import main as dmain
    from duosettings import pages

    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    st = {}
    app.connect("activate", lambda a: st.update(win=dmain.Window(a)))
    app.register(None)
    app.activate()
    spin(200)
    page = st["win"].page(pages.WifiPage)
    failures = []

    def check(what, ok):
        if not ok:
            failures.append(what)

    status = {"wpa_state": "COMPLETED", "ssid": "Home", "ip_address": "192.0.2.7", "_signal": -50}
    saved = [{"id": 0, "ssid": "Home", "temp_disabled": False}]

    def show(scan, status=status, saved=saved):
        page.show([dict(n) for n in scan], dict(status), [dict(n) for n in saved])
        return list(page.net_rows), list(page.current_rows)

    first = show([net("Home"), net("Cafe"), net("Library", -80)])
    check("two others, one current", (len(first[0]), len(first[1])) == (2, 1))
    check("the same answers", show([net("Home"), net("Cafe"), net("Library", -80)]) == first)
    check(
        "a dBm more is no other icon",
        show([net("Home"), net("Cafe", -51), net("Library", -80)]) == first,
    )
    more = show([net("Home"), net("Cafe"), net("Library", -80), net("Station")])
    check("a new network", len(more[0]) == 3)
    page.connecting = "Cafe"
    show([net("Home"), net("Cafe"), net("Library", -80), net("Station")])
    check("connecting is told", "Connecting" in page.net_rows[0].get_subtitle())
    page.connecting = None
    off = show([], {}, [])
    check("nothing", off == ([], []))
    for f in failures:
        print("FAIL", f)
    print("ok" if not failures else "%d failed" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
