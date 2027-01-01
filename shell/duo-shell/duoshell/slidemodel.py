"""How a full-panel sheet (the quick menu, the app grid) moves. Pure
(tests/test_slidemodel.py); slide.py draws it.

`shown` is how much of the sheet is in, 0 (all of it past its edge) to 1.
While a finger pulls the sheet, its far edge is under the finger; let go, the
sheet goes on by itself, at the finger's speed, to the end it was heading for.
An open sheet is pushed back from anywhere on it (`push`).
"""

import math

# The one spring of the shell's sheets, critically damped (no overshoot: past
# its place a sheet would show a gap at its edge). Its stiffness, 1/s.
SPRING = 24.0
STILL = 0.0015  # of the panel: about a pixel from its place is there
# A sheet going out aims this far past the edge: it leaves at a speed instead
# of creeping up to the edge.
BEYOND = 0.12
PUSH_STARTS = 8.0  # px, GTK's own drag threshold: before a list scrolls
# A finger going back faster than this (panel heights a second) when it lets
# go gives the pull up; at rest or onwards it opens, however short the pull
# was (the bar has always opened the menu on a 24 px drag).
BACK_SPEED = 0.35
# Pushing an open sheet back: this much of the panel closes it, or a flick.
PUSH_CLOSES = 0.25
# The speed is the last moments' only.
SPEED_WINDOW_S = 0.08


def shown_at(y, height):
    """The sheet pulled down with the finger at `y` px of a panel `height`
    px high."""
    if height <= 0:
        return 0.0
    return min(1.0, max(0.0, y / height))


class Finger:
    """The finger's latest places, for its speed at the end."""

    def __init__(self):
        self.points = []

    def at(self, when, shown):
        self.points = [p for p in self.points if when - p[0] <= SPEED_WINDOW_S]
        self.points.append((when, shown))

    def speed(self, when):
        """Of `shown`, a second; 0 for a finger that stopped."""
        points = [p for p in self.points if when - p[0] <= SPEED_WINDOW_S]
        if len(points) < 2 or points[-1][0] <= points[0][0]:
            return 0.0
        return (points[-1][1] - points[0][1]) / (points[-1][0] - points[0][0])


def opens(speed):
    """Whether a pull let go at this speed opens the sheet."""
    return speed > -BACK_SPEED


def closes(shown, speed):
    """Whether an open sheet pushed back to `shown` and let go closes."""
    return speed < -BACK_SPEED or (shown < 1 - PUSH_CLOSES and speed <= BACK_SPEED)


def push(dx, dy, edge, room):
    """What a finger on an open sheet that came from `edge` is doing, once it
    has gone (dx, dy): None (not known yet), "push" (the sheet goes back with
    it) or "leave" (it is the content's: sideways, the other way, or the list
    under it still has `room` px to scroll that way)."""
    if max(abs(dx), abs(dy)) <= PUSH_STARTS:
        return None
    away = -dy if edge == "top" else dy
    if away <= abs(dx) or room > 0.5:
        return "leave"
    return "push"


def pushed(start, moved, height):
    """`shown` of a sheet caught at `start` once the finger has pushed it
    `moved` px (negative: pulled it back in)."""
    if height <= 0:
        return start
    return min(1.0, max(0.0, start - moved / height))


class Spring:
    """The way from `start` to `target` (0 or 1), begun at `speed` (of the
    panel, a second)."""

    def __init__(self, start, target, speed=0.0):
        self.target = target
        self.rest = target - (BEYOND if target < start and target == 0 else 0.0)
        self.a = start - self.rest
        self.b = speed + SPRING * self.a

    def at(self, ms):
        """(shown, whether it is there) after `ms`."""
        t = max(0.0, ms) / 1000.0
        off = (self.a + self.b * t) * math.exp(-SPRING * t)
        shown = self.rest + off
        if self.rest != self.target:
            there = shown <= self.target
        else:
            there = abs(off) < STILL and t > 0
        return (self.target if there else min(1.0, max(0.0, shown))), there
