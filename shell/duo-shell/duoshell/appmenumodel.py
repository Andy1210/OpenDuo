"""The app menu: what holding an app shows, the same in the dock, on the home
screen, in the app grid and list and on a desk's taskbar and app menu. Pure
(tests/test_appmenumodel.py); appmenu.py draws it and does what is picked.

From top to bottom: the app's open windows (each with a close button), New
window, Open on the other display, Open across both, Open as a small window, Full screen,
Pair with another app, the desktop file's own actions, the place's own entries (Edit home screen,
Add to home screen), Pin or Unpin, Close all. Only what works for that app
is there.
"""

from . import apps as applist
from . import dockmodel, pairmodel

# Each start of these is a process and a window of its own, by their own
# documentation, though their desktop files say nothing about it.
ALWAYS_NEW = ("foot.desktop", "xterm.desktop", "debian-xterm.desktop")

GROUPS = ("windows", "open", "actions", "place", "close")

ROW = 48  # a row's height (style.css: at least 44 for a finger)
ROWS_SHOWN = 5  # more windows than this scroll
MARGIN = 14  # from the panel's edges, the hinge among them
GAP = 8  # between what was held and the menu
WIDTH = 300


class Facts:
    """What the desktop file says about an app. `actions`: (id, label) in
    its order; `single`: SingleMainWindow (or GNOME's older key), None when
    it says nothing."""

    def __init__(
        self, desktop_id=None, name="", actions=(), single=None, dbus=False, terminal=False
    ):
        self.desktop_id = desktop_id
        self.name = name
        self.actions = list(actions)
        self.single = single
        self.dbus = dbus
        self.terminal = terminal
        self.pair = pairmodel.is_pair(desktop_id)


class Entry:
    """One row: `kind` (what it does), `arg` (a window's id, an action's id,
    an output) and the text only the app knows (a title, an action's name)."""

    def __init__(self, kind, arg=None, text=None):
        self.kind = kind
        self.arg = arg
        self.text = text

    def key(self):
        return (self.kind, self.arg)

    def __eq__(self, other):
        return isinstance(other, Entry) and (self.key(), self.text) == (other.key(), other.text)

    __hash__ = None

    def __repr__(self):
        return "Entry(%r, %r, %r)" % (self.kind, self.arg, self.text)


# -- windows ----------------------------------------------------------------------------


def windows_of(windows, desktop_id, app_id, index):
    """The app's open windows, the frontmost first. An app without a desktop
    file is known by its windows' app id."""
    out = []
    for w in reversed(windows or []):
        its = w.get("app_id")
        if not its:
            continue
        if its == app_id or (desktop_id and dockmodel.match_app(its, index) == desktop_id):
            out.append(w)
    return out


def keep_order(windows, order):
    """The windows in the order they are listed already (their ids), new ones
    after them: a window coming to the front moves no row under a finger."""
    place = {window: i for i, window in enumerate(order or [])}
    return sorted(windows, key=lambda w: place.get(w.get("id"), len(place)))


def spans(window):
    return window.get("placement") == "span"


def output_of(window):
    placement = window.get("placement")
    return placement.get("output") if isinstance(placement, dict) else None


# -- a new window ------------------------------------------------------------------------


def new_window_action(facts):
    """The desktop file's own "New window" action, or None."""
    for action, _label in facts.actions:
        if action.lower().replace("-", "").replace("_", "") == "newwindow":
            return action
    return None


def starts_again(facts):
    """Whether starting the app once more is known to open another window. A
    second start of an app of one instance only brings its window forward, or
    does nothing, so silence counts as no:

    - an Android app has one task, on Waydroid's one display: no;
    - SingleMainWindow says it outright, either way;
    - DBusActivatable: the start is a message to the running instance: no;
    - Terminal=true: every start is a terminal of its own: yes;
    - ALWAYS_NEW: yes."""
    if applist.is_android(facts.desktop_id):
        return False
    if facts.single is not None:
        return not facts.single
    if facts.dbus:
        return False
    return facts.terminal or facts.desktop_id in ALWAYS_NEW


# -- the displays ------------------------------------------------------------------------


def displays(state):
    """The lit outputs a window can be on: not laptop mode's keyboard panel,
    not a display that mirrors the phone."""
    state = state or {}
    return [
        o
        for o in state.get("lit") or []
        if not dockmodel.is_laptop_keys(state, o) and not dockmodel._mirrors(state, o)
    ]


def other_display(state, output):
    """The display opposite `output`: the phone's other panel; with one panel
    lit the external display; from there the phone's first lit panel."""
    rest = [o for o in displays(state) if o != output]
    panels = [o for o in rest if not dockmodel.is_external(o)]
    return next(iter(panels or rest), None)


def can_span(state):
    """Both panels lit and in use, and none of them is a keyboard."""
    if str((state or {}).get("pose") or "").startswith("single"):
        return False
    on = displays(state)
    return all(p in on for p in dockmodel.PANELS)


def can_be_small(state, facts, here):
    """Small windows are the phone's panels' (on a desk every window floats),
    and Android's apps have one display of one size."""
    if not state:
        return False
    laptop = state.get("laptop")
    return not (
        applist.is_android(facts.desktop_id)
        or dockmodel.is_external(here)
        or (isinstance(laptop, dict) and laptop.get("on"))
    )


# -- the menu ----------------------------------------------------------------------------


def build(
    facts,
    state,
    index,
    here,
    app_id=None,
    pinned=False,
    extra=(),
    order=(),
):
    """The menu for an app held on the output `here`: {group: [Entry]}, a list
    for each of GROUPS, empty when there is nothing for it. `extra`: the
    place's own entries ("edit-home", "add-home"); `order`: the windows' ids
    as they are listed now."""
    windows = windows_of((state or {}).get("windows"), facts.desktop_id, app_id, index)
    listed = keep_order(windows, order)
    known = bool(facts.desktop_id)
    titles = [
        Entry("window", w.get("id"), (w.get("title") or "").strip() or facts.name) for w in listed
    ]

    if facts.pair:
        own = [Entry(kind) for kind in extra] + [Entry("unpin" if pinned else "pin")]
        own.append(Entry("delete-pair"))
        return dict(zip(GROUPS, ([], [Entry("swap-pair")], [], own, [])))

    opening = []
    action = new_window_action(facts)
    if windows and (action or (known and starts_again(facts))):
        opening.append(Entry("new-window", action))
    if windows or known:
        front = windows[0] if windows else None
        at = here if front is None or spans(front) else output_of(front)
        there = other_display(state, at)
        if there == here:
            opening.append(Entry("bring-here", there))
        elif there is not None:
            opening.append(Entry("other-display", there))
        if can_span(state) and not (front is not None and spans(front)):
            opening.append(Entry("span"))
        if front is not None and front.get("small"):
            opening.append(Entry("full-size"))
        elif can_be_small(state, facts, here):
            opening.append(Entry("small-window"))
        if front is not None and can_be_small(state, facts, here):
            opening.append(Entry("leave-full" if front.get("fullscreen") else "full-screen"))
    if pairmodel.can_pair(facts.desktop_id) and can_span(state) and here in dockmodel.PANELS:
        opening.append(Entry("pair"))

    actions = [Entry("action", a, label) for a, label in facts.actions if a != action]
    own = [Entry(kind) for kind in extra if known or kind == "edit-home"]
    if known:
        own.append(Entry("unpin" if pinned else "pin"))
    close = [Entry("close-all")] if len(windows) > 1 else []
    return dict(zip(GROUPS, (titles, opening, actions, own, close)))


# -- a new window across both, or small ------------------------------------------------------------


class Spread:
    """An app started to open across both panels, as a small window or as one
    of a pair (`how`: "span", "small", a panel): duo-wc's launch hint names one output only, so its
    first new window is put there when it comes."""

    def __init__(self, desktop_id, state, index, now, wait_s, how="span"):
        self.desktop_id = desktop_id
        self.how = how
        self.known = {w.get("id") for w in windows_of(_list(state), desktop_id, None, index)}
        self.until = now + wait_s

    def over(self, now):
        return now >= self.until

    def arrived(self, state, index):
        """The id of the app's new window, or None."""
        for w in windows_of(_list(state), self.desktop_id, None, index):
            if w.get("id") not in self.known:
                return w.get("id")
        return None


class Spreads:
    """The ones still waited for, a pair's two among them."""

    def __init__(self):
        self.waiting = []

    def add(self, spread):
        self.waiting = [s for s in self.waiting if s.desktop_id != spread.desktop_id]
        self.waiting.append(spread)

    def arrived(self, state, index, now):
        """[(window id, how)] for what has come; each once. Waydroid's first
        window of a cold start is gone at once (androidstart.py): the next
        one is spread too."""
        out, still = [], []
        for spread in self.waiting:
            if spread.over(now):
                continue
            window = spread.arrived(state, index)
            if window is not None:
                out.append((window, spread.how))
                spread.known.add(window)
            if window is None or applist.is_android(spread.desktop_id):
                still.append(spread)
        self.waiting = still
        return out


def _list(state):
    return (state or {}).get("windows")


# -- where it stands ---------------------------------------------------------------------


def place(anchor, size, room):
    """The menu's corner (x, y) and whether it stands above what was held.
    `anchor`: (x, y, w, h) of that, `size`: the menu's (w, h), `room`: the
    surface's (w, h). Above it when it fits there (a finger covers what is
    below), else below, else wherever there is more room; never closer than
    MARGIN to an edge, one of which is the hinge."""
    ax, ay, aw, ah = anchor
    w, h = size
    width, height = room
    over, under = ay - GAP - MARGIN, height - (ay + ah) - GAP - MARGIN
    above = h <= over or (h > under and over >= under)
    x = ax + aw / 2 - w / 2
    y = ay - GAP - h if above else ay + ah + GAP
    return (
        int(max(MARGIN, min(x, width - MARGIN - w))),
        int(max(MARGIN, min(y, height - MARGIN - h))),
        above,
    )


def list_height(rows, others, room):
    """How high the list of windows is: all of them up to ROWS_SHOWN, then
    half a row more says that it scrolls; fewer where the rest of the menu
    (`others` px) leaves less of the `room`, but never under two and a
    half."""
    if rows <= ROWS_SHOWN:
        want = rows * ROW
    else:
        want = int((ROWS_SHOWN + 0.5) * ROW)
    least = min(rows * ROW, int(2.5 * ROW))
    return max(least, min(want, room - 2 * MARGIN - others))
