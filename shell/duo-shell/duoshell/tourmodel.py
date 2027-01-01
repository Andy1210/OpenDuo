"""The gestures shown once, at the first start (tour.py draws them): the
pages, what counts as having done one, and where the finger and the windows
of its little picture are. Pure (tests/test_tourmodel.py).
"""

import os

STEP_MS = 2600  # one pass of a page's picture
PASSES = 3  # then it rests: nothing moves forever
REST = 0.72  # the moment it rests at, and the only one with less motion

PAGES = ("home", "recent", "move", "back", "quick", "hold")


def done_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "duo-shell", "tour-done")


def ask_path():
    """Duo Settings asks for the tour again with this file beside look.conf."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "duo2", "show-tour")


def wanted():
    return not os.path.exists(done_path())


def remember():
    path = done_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w"):
        pass


def may_show(state, sheets_open):
    """Both the phone's own look and the user's eyes are there: unlocked, lit,
    not laptop mode, nothing of the shell's in front."""
    st = state or {}
    laptop = st.get("laptop")
    return bool(
        st.get("lit")
        and not st.get("locked")
        and not st.get("overview")
        and not (isinstance(laptop, dict) and laptop.get("on"))
        and not sheets_open
    )


def did(page, edge, kind):
    """Whether an edge swipe of duo-wc's is the page's gesture. A window
    carried to the other display and a held app tell nothing: Next."""
    return {
        "home": edge == "bottom" and kind in ("home", "long"),
        "recent": edge == "bottom" and kind == "hold",
        "back": edge in ("left", "right") and kind == "back",
        "quick": edge == "top" and kind == "down",
    }.get(page, False)


def ease(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def part(t, a, b):
    """How far t is from a to b, eased."""
    return ease((t - a) / (b - a))


def scene(page, t):
    """The picture at t (0..1). Places are in panels: x 0..1 on the left one,
    1..2 on the right one, y 0..1 down. `finger`: (x, y, how much it
    presses); `window`: (x, y, w, h); `cards`, `sheet`, `menu`, `arrow`,
    `grid`: how much of it is there, 0..1."""
    s = {"finger": None, "window": None, "cards": 0, "sheet": 0, "menu": 0, "arrow": 0, "apps": 0}
    press = part(t, 0.08, 0.16) * (1 - part(t, 0.74, 0.82))
    if page in ("home", "recent", "move"):
        up = part(t, 0.16, 0.45)
        x, y = 0.5, 0.97 - 0.42 * up
        k = 1 - 0.45 * up
        cx, cy = 0.5, 0.5 - 0.06 * up
        if page == "home":
            away = part(t, 0.5, 0.66)
            k *= 1 - 0.7 * away
            cy += 0.35 * away
            press = part(t, 0.08, 0.16) * (1 - part(t, 0.46, 0.54))
            s["apps"] = away
            shown = away < 0.98
        elif page == "recent":
            s["cards"] = part(t, 0.55, 0.68)
            shown = True
        else:
            side = part(t, 0.5, 0.66)
            x += side
            cx += side
            k += (1 - k) * part(t, 0.68, 0.8)
            cy += (0.5 - cy) * part(t, 0.68, 0.8)
            press = part(t, 0.08, 0.16) * (1 - part(t, 0.66, 0.72))
            shown = True
        if shown:
            s["window"] = (cx - k / 2, cy - k / 2, k, k)
        s["finger"] = (x, y, press)
    elif page == "back":
        s["window"] = (0, 0, 1, 1)
        inward = part(t, 0.16, 0.42)
        s["finger"] = (0.02 + 0.3 * inward, 0.55, press)
        s["arrow"] = inward * (1 - part(t, 0.76, 0.84))
    elif page == "quick":
        s["window"] = (0, 0, 1, 1)
        down = part(t, 0.16, 0.5)
        s["finger"] = (0.5, 0.03 + 0.6 * down, press)
        s["sheet"] = down
    else:
        s["apps"] = 1
        s["finger"] = (0.5, 0.62, press)
        s["menu"] = part(t, 0.38, 0.5)
    return s
