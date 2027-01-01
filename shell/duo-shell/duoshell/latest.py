"""A slider's writes: one command at a time, the newest value next.

A finger on a slider asks for a value many times a second, and each value is
a command (sudo and the helper, wpctl). Started for every value they overlap,
several processes a second beside the drawing, and an older one may finish
last and leave its value. `Latest` runs one; what is asked meanwhile waits,
and only the last of it is run. Pure (tests/test_latest.py); Duo Settings has the
same file for its sliders.
"""


class Latest:
    """`start(value, done)` begins a write and calls `done()` when it ended,
    however it ended."""

    def __init__(self, start):
        self.start = start
        self.busy = False
        self.waiting = None  # (value,)

    def set(self, value):
        if self.busy:
            self.waiting = (value,)
            return
        self.busy = True
        self.start(value, self._done)

    def _done(self):
        self.busy = False
        if self.waiting is not None:
            (value,), self.waiting = self.waiting, None
            self.set(value)
