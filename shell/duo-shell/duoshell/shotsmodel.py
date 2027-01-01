"""Screenshots and recordings: where they go, what is in the picture (shots.py
takes them). Pure but for `exists`; tests/test_shotsmodel.py."""

import os
import time

from . import dockmodel


def _home(home):
    return home or os.path.expanduser("~")


def screenshot_dir(home=None):
    return os.path.join(_home(home), "Pictures", "Screenshots")


def recording_dir(home=None):
    return os.path.join(_home(home), "Videos", "Screen recordings")


def _free(directory, name, ending, exists):
    """A file that is not there yet: a number when one of that second is."""
    path = os.path.join(directory, name + ending)
    n = 2
    while exists(path):
        path = os.path.join(directory, "%s (%d)%s" % (name, n, ending))
        n += 1
    return path


def _stamp(now):
    return time.strftime("%Y-%m-%d %H-%M-%S", time.localtime(now))


def screenshot_path(directory, now=None, exists=os.path.exists):
    """Named as GNOME names screenshots."""
    return _free(directory, "Screenshot from %s" % _stamp(now), ".png", exists)


def recording_path(directory, now=None, exists=os.path.exists):
    return _free(directory, "Recording from %s" % _stamp(now), ".mp4", exists)


def place(path, home=None):
    """A file's place for a notification, without the home directory."""
    return os.path.relpath(path, _home(home))


def outputs(state, output, layout):
    """The panels a picture of `output` is of, the left or upper one first:
    both while the front window there lies over both, else that one. And
    whether two lie beside each other. `layout`: the panels' places."""
    for w in reversed((state or {}).get("windows") or []):  # the front one is last
        placement = w.get("placement")
        if w.get("minimized") or w.get("small"):
            continue
        if placement == "span" and output in dockmodel.PANELS:
            first, second, beside = dockmodel.order(layout)
            return [first, second], beside
        if isinstance(placement, dict) and placement.get("output") == output:
            break
    return [output], False


def questions(state):
    """The windows that ask which display to record."""
    windows = (state or {}).get("windows") or []
    return [w["id"] for w in windows if w.get("app_id") in dockmodel.QUESTIONS]


def joined(sizes, side_by_side):
    """Two pictures in one without the hinge: its (w, h), and their places."""
    (w1, h1), (w2, h2) = sizes
    if side_by_side:
        return (w1 + w2, max(h1, h2)), [(0, 0), (w1, 0)]
    return (max(w1, w2), h1 + h2), [(0, 0), (0, h1)]


def verdict(line, dropped=False):
    """What the recorder's last line says: ("saved" | "cancelled" | "failed",
    the reason). `dropped`: it was ended before it began, and may have gone
    without a word."""
    word, _, rest = (line or "").partition(" ")
    if word in ("saved", "cancelled"):
        return word, ""
    if dropped:
        return "cancelled", ""
    return "failed", rest or "the recorder ended"


def clock(seconds):
    """A recording's length as it runs."""
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return "%d:%02d:%02d" % (hours, minutes, seconds) if hours else "%d:%02d" % (minutes, seconds)
