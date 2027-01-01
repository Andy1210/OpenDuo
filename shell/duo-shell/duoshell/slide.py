"""A full-panel sheet that slides in from an edge and out again, or follows
a finger (slidemodel.py has the rules).

Only a translation moves: the sheet is laid out once, at its final place, and
its picture (GTK's cached render nodes) is drawn lower or higher. No
stylesheet class changes on the way and nothing is faded, so a frame of the
motion costs one drawing of an opaque sheet.
"""

from gi.repository import GLib, Graphene, Gtk

from . import slidemodel

FAINT = 0.005  # the least GTK still draws: at most one step of a colour
LATE_MS = 800  # no motion takes this long, its long first frame included


class Slide(Gtk.Box):
    """`edge`: "top" (comes down) or "bottom" (comes up)."""

    def __init__(self, edge="top"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.edge = edge
        self.shown = 0.0
        self.tick = None
        self.done = None
        self.guard = None
        self.target = 0.0
        self.taken = False
        self.faint = False  # drawn whole, too faint to see (AppGrid.warm)
        self.faint_frames = 0

    def loose(self):
        """On its way and not nearly there: a finger catches it."""
        return self.moving() and (self.target == 0 or self.target - self.shown > 0.05)

    def place(self, shown):
        """There, at once (a finger holds it)."""
        self._stop()
        if shown != self.shown:
            self.shown = shown
            self.queue_draw()

    def run(self, target, done=None, speed=0.0):
        """To `target` by itself, from `speed` on (the finger's, of the panel
        a second); done() at the end, unless something else moves the sheet
        first."""
        self._stop()
        self.target = target
        settings = self.get_settings()
        if self.shown == target or not settings.get_property("gtk-enable-animations"):
            self.shown = target
            self.queue_draw()
            if done is not None:
                done()
            return
        self.done = done
        spring = slidemodel.Spring(self.shown, target, speed)
        # A sheet shown just now is laid out in its first frame, the long one.
        # That frame shows the motion's first step already (an empty one put
        # the work of drawing into a second long frame), and the motion's time
        # starts after it, so that nothing is skipped.
        state = {"began": None, "frames": 0 if self.shown else -1, "steps": 1}

        def step(_widget, clock):
            state["frames"] += 1
            if state["frames"] <= 0:
                self.shown = spring.at(1000.0 / 90)[0]
                state["steps"] = 2
                self.queue_draw()
                return GLib.SOURCE_CONTINUE
            now = clock.get_frame_time() / 1000.0
            if state["began"] is None:
                state["began"] = now - state["steps"] * 1000.0 / 90
            self.shown, there = spring.at(now - state["began"])
            self.queue_draw()
            if not there:
                return GLib.SOURCE_CONTINUE
            finished, self.tick = self.done, None
            self._stop()
            if finished is not None:
                finished()
            return GLib.SOURCE_REMOVE

        self.tick = self.add_tick_callback(step)
        # A panel that went dark draws no frames: there all the same.
        self.guard = GLib.timeout_add(LATE_MS, self._late, target)

    def _late(self, target):
        self.guard = None
        finished = self.done
        self._stop()
        self.shown = target
        self.queue_draw()
        if finished is not None:
            finished()
        return False

    def moving(self):
        return self.tick is not None

    def _stop(self):
        if self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None
        if self.guard is not None:
            GLib.source_remove(self.guard)
            self.guard = None
        self.done = None

    def do_snapshot(self, snapshot):
        if self.faint:
            snapshot.push_opacity(FAINT)
            Gtk.Box.do_snapshot(self, snapshot)
            snapshot.pop()
            self.faint_frames += 1
            return
        if self.shown >= 1.0:
            Gtk.Box.do_snapshot(self, snapshot)
        elif self.shown > 0.0:
            away = self.get_height() * (1.0 - self.shown)
            snapshot.save()
            snapshot.translate(Graphene.Point().init(0, -away if self.edge == "top" else away))
            Gtk.Box.do_snapshot(self, snapshot)
            snapshot.restore()


def follow_push(slide, room, caught, close, back):
    """A finger anywhere on the open sheet pushes it back out, and catches it
    while it moves. Seen before the content (the capture phase), claimed only
    once it is a push: then what was under the finger is not pressed.
    `room(x, y)`: how far the list there can still scroll that way (endlessly:
    the finger is not the sheet's), `caught()`: the sheet is the finger's now; `close(speed)` or `back(speed)` when it lets
    go."""
    finger = {"trace": None, "from": 0.0, "start": 1.0, "at": (0, 0)}
    drag = Gtk.GestureDrag()
    drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def take(gesture, away):
        finger.update(trace=slidemodel.Finger(), start=slide.shown)
        finger["from"] = away
        slide.place(slide.shown)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        caught()

    def begin(gesture, x, y):
        finger.update(trace=None, at=(x, y))
        slide.taken = False
        if slide.loose():
            take(gesture, 0.0)

    def update(gesture, dx, dy):
        away = -dy if slide.edge == "top" else dy
        if finger["trace"] is None:
            if slide.taken:
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            doing = slidemodel.push(dx, dy, slide.edge, room(*finger["at"]))
            if doing is None:
                return
            if doing == "leave":
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            take(gesture, away)  # from here on: no jump by the threshold
        at = slidemodel.pushed(finger["start"], away - finger["from"], slide.get_height())
        finger["trace"].at(GLib.get_monotonic_time() / 1e6, at)
        slide.place(at)

    def end(*_args):
        trace, finger["trace"] = finger["trace"], None
        if trace is None:
            return
        speed = trace.speed(GLib.get_monotonic_time() / 1e6)
        (close if slidemodel.closes(slide.shown, speed) else back)(speed)

    drag.connect("drag-begin", begin)
    drag.connect("drag-update", update)
    drag.connect("drag-end", end)
    drag.connect("cancel", end)
    slide.add_controller(drag)
    return drag


def finger_taken(widget):
    """Something on a sheet took the finger for itself (a long press): what it
    does from here on is no push. A claim deeper down does not reach a gesture
    that sees the touch first."""
    slide = widget.get_ancestor(Slide)
    if slide is not None:
        slide.taken = True


def room_below(adjustment):
    """How far a list can still scroll down."""
    return adjustment.get_upper() - adjustment.get_page_size() - adjustment.get_value()


def room_above(adjustment):
    return adjustment.get_value() - adjustment.get_lower()
