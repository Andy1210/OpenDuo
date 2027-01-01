"""What each panel's status bar carries (Settings > Appearance, Top bar).
Pure (tests/test_barmodel.py); bar.py shows it.

- split: one long bar over both displays, the clock, the operator and the
  notifications on the left one, the status icons and the battery on the
  right one;
- same: everything on both;
- left, right: only that display has a bar, the other is all app (a swipe
  down from its top opens the quick menu there as before).

A panel that is alone in view has everything: the other one is dark, is
laptop mode's keyboard or desk, or its bar is under a fullscreen window.
The buttons act on their own panel, so every bar has them.
"""

from .dockmodel import PANELS, in_view, order

WHOLE, LEFT, RIGHT, BUTTONS = "whole", "left", "right", "buttons"
STATUS = (WHOLE, RIGHT)  # the parts with the status icons
CLOCK = (WHOLE, LEFT)  # the parts with the clock and the notifications


def parts(mode, state, layout, panels):
    """{panel: WHOLE, LEFT, RIGHT, BUTTONS or None (no bar)} for `panels`,
    from duo-wc's state and the panels' places ({panel: (x, y, w, h)}).
    One above the other the upper panel is the left one, and has it all."""
    state = state or {}
    out = {p: WHOLE for p in panels}
    if mode == "same" or any(p not in out for p in PANELS):
        return out
    if len(in_view(state)) < 2:
        return out
    first, second, beside = order(layout)
    if mode in ("left", "right"):
        out[second if mode == "left" else first] = None
        return out
    if any(p in (state.get("fullscreen") or []) for p in PANELS):
        return out  # not to change under a video: the other one has it all
    if beside:
        out[first], out[second] = LEFT, RIGHT
    else:
        out[second] = BUTTONS
    return out
