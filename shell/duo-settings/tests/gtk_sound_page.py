"""Settings > Sound under GTK 4 + libadwaita (tests/run-gtk.sh) with a slow
sound server: `wpctl` and `pactl` stand-ins that each take 0.3 s. Checked:
the page fills in, a dragged volume slider and the page's own reading never
hold the main loop, one wpctl writes at a time, the last value of the drag is
the one that stays, and mute and the output reach their commands."""

import os
import stat
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib  # noqa: E402
from gtk_battery_page import spin  # noqa: E402

SLOW_S = 0.3
# A turn of the loop longer than this is a hold (the stand-ins take 300 ms).
HOLD_MS = 150

WPCTL = """#!/bin/sh
D=%(dir)s
echo "start $*" >>$D/log
sleep %(slow)s
case $1 in
get-volume) cat $D/volume ;;
set-volume) echo "Volume: $3" >$D/volume ;;
esac
echo "end $*" >>$D/log
"""
PACTL = """#!/bin/sh
D=%(dir)s
sleep %(slow)s
case $1 in
-f) echo '[{"name": "a", "description": "Speakers"}, {"name": "b", "description": "Phones"}]' ;;
get-default-sink) echo b ;;
*) echo "pactl $*" >>$D/log ;;
esac
"""


def main():
    d = tempfile.mkdtemp()
    for name, text in (("wpctl", WPCTL), ("pactl", PACTL)):
        path = os.path.join(d, name)
        with open(path, "w") as f:
            f.write(text % {"dir": d, "slow": SLOW_S})
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    with open(os.path.join(d, "volume"), "w") as f:
        f.write("Volume: 0.40\n")
    os.environ["PATH"] = d + ":" + os.environ["PATH"]

    from duosettings import main as dmain

    failures = []

    def check(what, ok):
        if not ok:
            failures.append(what)

    def log():
        with open(os.path.join(d, "log")) as f:
            return f.read().splitlines()

    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    state = {}

    def activate(a):
        state["win"] = dmain.Window(a)
        state["win"].present()

    app.connect("activate", activate)
    app.register(None)
    app.activate()
    spin(500)
    win = state["win"]

    beats = [time.monotonic()]
    GLib.timeout_add(5, lambda: beats.append(time.monotonic()) or True)

    def longest():
        gap = max((b - a for a, b in zip(beats, beats[1:])), default=0) * 1000
        del beats[:-1]
        return gap

    win.open_tag("sound")
    page = win.current
    spin(100)
    beats[:] = [time.monotonic()]  # the page was just built and laid out
    spin(1500)
    check("the volume is read", round(page.volume.scale.get_value()) == 40)
    check("the outputs are listed", [s[1] for s in page.outputs] == ["Speakers", "Phones"])
    check("the one in use is picked", page.output_row.get_selected() == 1)
    gap = longest()
    check("reading held the loop for %d ms" % gap, gap < HOLD_MS)

    os.unlink(os.path.join(d, "log"))
    for i in range(41, 91):  # a drag of a second
        page.volume.scale.set_value(i)
        spin(20)
    spin(1500)
    gap = longest()
    check("the drag held the loop for %d ms" % gap, gap < HOLD_MS)
    with open(os.path.join(d, "volume")) as f:
        check("the last value stays", f.read().strip() == "Volume: 0.90")
    check("the slider stays", round(page.volume.scale.get_value()) == 90)
    writes = [line for line in log() if "set-volume" in line]
    check(
        "one write at a time: %s" % writes,
        all(line.startswith(("start", "end")[i % 2]) for i, line in enumerate(writes)),
    )
    check("few writes: %d" % (len(writes) // 2), 2 <= len(writes) // 2 <= 6)

    page.mute.set_active(True)
    page.output_row.set_selected(0)
    spin(700)
    check("mute", "start set-mute @DEFAULT_AUDIO_SINK@ 1" in log())
    check("the output", "pactl set-default-sink a" in log())

    for f in failures:
        print("FAIL", f)
    print("ok" if not failures else "%d failed" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
