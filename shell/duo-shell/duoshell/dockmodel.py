"""What the dock shows: pinned apps, then running apps that are not pinned.
Pure (tests/test_dockmodel.py); dock.py draws it.

Apps are named by their desktop file id (`foot.desktop`). A window's
Wayland app id (`foot`, `org.gnome.TextEditor`) is matched to a desktop file
by id, then by StartupWMClass, then by the executable's name; a window
nothing matches still shows (by its app id, with a generic icon).

The pinned lists live in ~/.config/duo-shell/dock.json: "pinned", and once
used "separate" and "shared" (Lists).
"""

import json
import os

# Pinned when the user has not chosen yet: the first of these that exist.
DEFAULT_PINNED = [
    "foot.desktop",
    "org.gnome.Console.desktop",
    "org.gnome.TextEditor.desktop",
    "org.gnome.Nautilus.desktop",
    "firefox-esr.desktop",
    "firefox.desktop",
    "org.gnome.Epiphany.desktop",
]
MAX_DEFAULT = 4
# Windows that only ask something and go again (duo-screencast's chooser).
QUESTIONS = ("org.duo2os.ScreencastChooser",)
PANELS = ("DSI-1", "DSI-2")
ONE_LIST = ("same", "left", "right")  # the modes with the one "same" list


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "duo-shell", "dock.json")


def default_pinned(available):
    return [d for d in DEFAULT_PINNED if d in available][:MAX_DEFAULT]


class Lists:
    """The docks' pinned apps. Each mode of Settings > Appearance keeps its
    own arrangement, so changing the mode loses none:

    - same: one list, on both panels;
    - separate: a list for each panel;
    - shared: the list of the one wide dock;
    - left, right (a dock on that display only): the "same" list.

    A mode used for the first time starts from the "same" list. Whatever is
    no panel of the phone (a desk's taskbar) shows the "same" list. An app
    that is not installed now keeps its place in the file."""

    def __init__(self, same, separate=None, shared=None):
        self.same = list(same)
        self.separate = {k: list(v) for k, v in (separate or {}).items()}
        self.shared = None if shared is None else list(shared)

    def of(self, mode, output, available=None):
        """What the dock on `output` pins (only the installed ones)."""
        if is_external(output) or mode in ONE_LIST:
            pinned = self.same
        elif mode == "shared":
            pinned = self.same if self.shared is None else self.shared
        else:
            pinned = self.separate.get(output, self.same)
        return [d for d in pinned if available is None or d in available]

    def put(self, mode, output, pinned):
        if is_external(output) or mode in ONE_LIST:
            if mode not in ONE_LIST:
                self.freeze(mode)
            self.same = list(pinned)
        elif mode == "shared":
            self.shared = list(pinned)
        else:
            self.freeze(mode)
            self.separate[output] = list(pinned)

    def freeze(self, mode):
        """The mode in use has its own list from now on: a later change of
        the "same" list (or of the other panel's) does not reach it."""
        if mode == "shared" and self.shared is None:
            self.shared = list(self.same)
        if mode == "separate":
            for panel in PANELS:
                self.separate.setdefault(panel, list(self.same))

    def toggle(self, mode, output, desktop_id):
        """Pin (at the end) or unpin; whether it is pinned now."""
        pinned = toggle_pin(self.of(mode, output), desktop_id)
        self.put(mode, output, pinned)
        return desktop_id in pinned


def _names(value):
    """A saved list, or None when it is none."""
    if not isinstance(value, list):
        return None
    return list(dict.fromkeys(d for d in value if isinstance(d, str)))


def load_lists(path, available):
    """The saved lists, else the defaults. A file of an older version has
    only "pinned", the list every mode starts from."""
    data = None
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    data = data if isinstance(data, dict) else {}
    same = _names(data.get("pinned"))
    separate = data.get("separate") if isinstance(data.get("separate"), dict) else {}
    separate = {k: _names(v) for k, v in separate.items()}
    return Lists(
        default_pinned(available) if same is None else same,
        {k: v for k, v in separate.items() if v is not None},
        _names(data.get("shared")),
    )


def save_lists(path, lists):
    data = {"pinned": lists.same}
    if lists.separate:
        data["separate"] = lists.separate
    if lists.shared is not None:
        data["shared"] = lists.shared
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def toggle_pin(pinned, desktop_id):
    """The list with `desktop_id` pinned (at the end) or unpinned."""
    if desktop_id in pinned:
        return [d for d in pinned if d != desktop_id]
    return list(pinned) + [desktop_id]


# -- one dock across both panels --------------------------------------------------


def in_view(state):
    """The phone's panels in front of the user as panels: lit (both, when
    nothing is), and neither laptop mode's keyboard nor its desk."""
    lit = (state or {}).get("lit") or []
    return [
        p
        for p in PANELS
        if (p in lit or not any(q in lit for q in PANELS))
        and not is_desk(state, p)
        and not is_laptop_keys(state, p)
    ]


def order(layout):
    """(first, second, side by side) of the two panels: left and right, or
    upper and lower; in their own order while their places are not known."""
    if any(p not in layout for p in PANELS):
        return (*PANELS, False)
    a, b = PANELS
    ax, aw, bx, bw = layout[a][0], layout[a][2], layout[b][0], layout[b][2]
    if ax + aw <= bx:
        return a, b, True
    if bx + bw <= ax:
        return b, a, True
    return (*sorted(PANELS, key=lambda p: layout[p][1]), False)


def place(mode, wants, layout, in_use, view=PANELS):
    """How each panel shows its dock, from `wants` ({panel: "home",
    "overview" or None}, what dockmodel.wanted says), the panels' places
    ({panel: (x, y, w, h)}) and the panel in use. A dict panel -> "whole",
    "left", "right" or None (no dock there).

    "left" and "right" have it on that display only (the upper one is the
    left one), unless the other is alone in `view` (in_view).

    The shared dock: with both panels showing one
    side by side, each shows its half; one above the other, there is one dock,
    on the panel in use; with one panel lit, or a window on the other, that
    one has it all."""
    out = {p: "whole" if w else None for p, w in wants.items()}
    if mode in ("left", "right") and len(view) == 2:
        first, second, _beside = order(layout)
        out.update({p: None for p in (second if mode == "left" else first,) if p in out})
        return out
    both = [p for p in PANELS if out.get(p)]
    if mode != "shared" or len(both) < 2 or any(p not in layout for p in both):
        return out
    first, second, beside = order(layout)
    if beside:
        out[first], out[second] = "left", "right"
    else:
        a, b = both
        out[a if in_use not in both else b if in_use == a else a] = None
    return out


def part(entries, side):
    """The entries of a half of the shared dock (all of them on a whole one).
    The left half takes one more: the Apps button is at the right's end."""
    if side not in ("left", "right"):
        return list(entries)
    cut = (len(entries) + 2) // 2
    return entries[:cut] if side == "left" else entries[cut:]


def match_app(app_id, index):
    """The desktop id for a window's app id. `index` maps desktop id ->
    (StartupWMClass or None, executable basename or None)."""
    if not app_id:
        return None
    want = app_id.lower()
    for desktop_id in index:
        if desktop_id.lower() == want + ".desktop":
            return desktop_id
    for desktop_id, (wm_class, _exe) in index.items():
        if wm_class and wm_class.lower() == want:
            return desktop_id
    for desktop_id, (_wm, exe) in index.items():
        if exe and exe.lower() == want:
            return desktop_id
    return None


class Item:
    def __init__(self, desktop_id, app_id, pinned, running):
        self.desktop_id = desktop_id
        self.app_id = app_id
        self.pinned = pinned
        self.running = running

    def key(self):
        return self.desktop_id or "app:" + (self.app_id or "")

    def __repr__(self):
        return "Item(%r, %r, pinned=%r, running=%r)" % (
            self.desktop_id,
            self.app_id,
            self.pinned,
            self.running,
        )


def signature(items):
    """What a dock row shows, to compare: the same signature means the
    buttons on screen are still right (a window's title or the stacking of
    windows of one app changed nothing the dock shows)."""
    return tuple((i.desktop_id, i.app_id, i.pinned, i.running) for i in items)


def items(pinned, windows, index):
    """Dock items: every pinned app (running or not), then the running ones
    that are not pinned, newest window first. `windows` is duo-wc's list
    (back to front, dicts with app_id)."""
    running = []  # (desktop_id or None, app_id), newest first, unique
    seen = set()
    for w in reversed(windows or []):
        app_id = w.get("app_id")
        desktop_id = match_app(app_id, index)
        key = desktop_id or "app:" + (app_id or "")
        if key in seen or not app_id:
            continue
        seen.add(key)
        running.append((desktop_id, app_id))
    running_by_desktop = {d: a for d, a in running if d}
    out = [Item(d, running_by_desktop.get(d), True, d in running_by_desktop) for d in pinned]
    for desktop_id, app_id in running:
        if desktop_id and desktop_id in pinned:
            continue
        out.append(Item(desktop_id, app_id, False, True))
    return out


def _shows(window, panel):
    """Whether a window that is not set aside takes (part of) a panel."""
    place = window.get("placement")
    if window.get("minimized") or window.get("accessory") or window.get("small"):
        return False
    return place == "span" or (isinstance(place, dict) and place.get("output") == panel)


def remember(places, state):
    """`places` ({app_id: panel}) with where the apps are now; an app across
    both panels keeps the one it had."""
    out = dict(places)
    for w in (state or {}).get("windows") or []:
        place = w.get("placement")
        if w.get("app_id") and isinstance(place, dict) and place.get("output") in PANELS:
            out[w["app_id"]] = place["output"]
    return out


def target(choice, dock, tapped, state, app_id, last=None):
    """The panel an app opens on when it is tapped in the dock on `tapped`;
    None: it runs and comes to the front where it is.

    `choice` (Settings > Appearance): "tapped", the display that was tapped (a
    running app comes over); "free", the one with nothing on it, else as
    "last"; "last", where the app was (`last`), else the tapped one; "auto":
    the tapped one where both displays have a dock, else "free"."""
    view = in_view(state)
    if tapped not in view:
        return tapped  # a desk's own, or nothing known
    if choice == "auto":
        choice = "tapped" if dock in ("same", "separate") else "free"
    windows = (state or {}).get("windows") or []
    mine = [w for w in windows if app_id and w.get("app_id") == app_id]
    if len(view) < 2 or choice == "tapped":
        return tapped
    if mine:
        return None
    if choice == "free":
        free = [p for p in view if not any(_shows(w, p) for w in windows)]
        if len(free) == 1:
            return free[0]
    return last if last in view else tapped


def window_for(state, app_id, panel):
    """(the app's window to show on `panel`, whether it has to move there):
    the newest one already there or across both, else the newest one."""
    mine = [w for w in (state or {}).get("windows") or [] if w.get("app_id") == app_id]
    for w in reversed(mine):
        place = w.get("placement")
        if w.get("small"):
            return w["id"], False  # it floats: to the front where it lies
        if place == "span" or (isinstance(place, dict) and place.get("output") == panel):
            return w["id"], False
    return (mine[-1]["id"], True) if mine else (None, False)


def is_external(output):
    """An external display (a monitor or a TV on the USB-C port), not one of
    the phone's panels (DSI-1, DSI-2)."""
    return bool(output) and not output.startswith("DSI-")


def _laptop(state):
    lt = (state or {}).get("laptop")
    return lt if isinstance(lt, dict) and lt.get("on") else None


def _mirrors(state, output):
    """Whether duo-wc uses this display as a mirror of the phone (not a
    desk: displaymodel.py)."""
    d = (state or {}).get("displays")
    for c in (d.get("connected") or []) if isinstance(d, dict) else []:
        if isinstance(c, dict) and c.get("output") == output:
            return c.get("use") == "mirror"
    return False


def is_desk(state, output):
    """A desk (windows float there, a taskbar stands): an external display
    in use as a desk (not one that mirrors the phone), or the desk panel of
    laptop mode."""
    lt = _laptop(state)
    return (is_external(output) and not _mirrors(state, output)) or (
        lt is not None and lt.get("desk") == output
    )


def is_laptop_keys(state, output):
    """Laptop mode's keyboard panel: duo-wc shows its keys there, no dock."""
    lt = _laptop(state)
    return lt is not None and lt.get("keys") == output


def windows_on(windows, output, state=None):
    """The windows a dock lists: on a desk only its own (the desk's
    taskbar), on a panel all of them. A question is no app."""
    windows = [w for w in windows or [] if w.get("app_id") not in QUESTIONS]
    if not (is_external(output) or is_desk(state, output)):
        return windows
    return [
        w
        for w in windows
        if isinstance(w.get("placement"), dict) and w["placement"].get("output") == output
    ]


def wanted(state, output):
    """The dock a panel shows on its own, from duo-wc's state: "overview"
    while the task overview is open there (lit), "home" while the panel shows
    the home screen (no window on it), else None. In span there is no
    standing taskbar any more (the owner, 2026-11-07): the dock peeks on a
    short swipe up, as on every other pose. A desk (an external display,
    laptop mode's desk panel) has it standing as a taskbar while it is lit,
    except under a fullscreen window and while the phone is locked; laptop
    mode's keyboard panel has none."""
    state = state or {}
    if output not in (state.get("lit") or []):
        return None
    if is_laptop_keys(state, output) or _mirrors(state, output):
        return None  # duo-wc draws its keys there / the phone's panels there
    if is_desk(state, output):
        if state.get("locked") or output in (state.get("fullscreen") or []):
            return None
        return "taskbar"
    if state.get("overview"):
        return "overview"
    if output in (state.get("home") or []) and not state.get("locked"):
        return "home"
    return None


def may_peek(state, output):
    """Whether a short swipe may show the dock on a panel: lit, and no
    fullscreen window (a video) in front there; then the dock never shows."""
    state = state or {}
    if (
        output not in (state.get("lit") or [])
        or is_laptop_keys(state, output)
        or _mirrors(state, output)
    ):
        return False
    return output not in (state.get("fullscreen") or [])
