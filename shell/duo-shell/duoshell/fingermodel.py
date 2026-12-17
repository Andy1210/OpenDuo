"""What the lock screen shows of the fingerprint, and when a match unlocks (pure).

duo-lock runs `duo-lock-helper fingerprint` (fingerunlock.py) while a PIN
lock is up and reads its lines; this turns them into the line under "Enter
PIN" and into the decision to unlock (tests/test_fingermodel.py).

The sensor is in the power button. A press that wakes the phone leaves the
finger on it: the helper is resumed when the screen comes on and reads that
finger at once, which unlocks at once. A press that puts the phone to sleep
touches the sensor too, while the lock screen is up: such a match is held
for a moment, and dropped when the screen goes off in it (Android's
side-sensor rule), so the power button never unlocks on its way to sleep.
"""

# A finger read this soon after the screen came on was on the button when
# it was pressed to wake the phone: no reason to wait.
PRESS_WAKE_S = 0.6
# A match on a lit lock screen waits this long for the power key's blank.
POWER_GRACE_S = 0.35
MESSAGE_S = 2.0  # "Not recognized" and the retry texts, then the hint again

HINT = "Touch the power button to unlock"
READING = "Reading fingerprint…"
NOT_RECOGNIZED = "Not recognized"
RETRY_TEXT = {
    "again": "Couldn't read it. Try again",
    "short": "Hold your finger on it a moment longer",
    "center": "Partial fingerprint. Try again",
    "remove": "Lift your finger, then touch again",
}
NEED_PIN_TEXT = {
    "restart": "PIN required after restart",
    "timeout": "PIN required for additional security",
    "lockout": "Too many attempts. Enter your PIN",
}
LOCKOUT_TEXT = "Too many attempts. Try again in %d s"

# Tones: how a line is drawn.
HINT_TONE, BUSY_TONE, BAD_TONE = "hint", "busy", "bad"


class FingerView:
    """The helper's lines -> the line to show and the unlock decision."""

    def __init__(self):
        self.state = "starting"  # ready | paused | lockout | need-pin | off | match
        self.reading = False
        self.message = None  # (text, tone, until)
        self.lockout_until = 0.0
        self.need_pin = None
        self.off_reason = None  # why the helper gave up (unavailable WHY)
        self.armed_at = None  # when it was last resumed (the screen came on)
        self.finger_at = None
        self.held_until = None  # a match waiting for a possible blank

    @property
    def running(self):
        """The helper still runs (worth a pause / resume)."""
        return self.state not in ("need-pin", "off")

    def resumed(self, now):
        self.armed_at = now
        self.finger_at = None
        if self.state == "match":
            self.state = "ready"

    def screen_off(self):
        """The screen went off: a held match is dropped."""
        dropped = self.held_until is not None
        self.held_until = None
        self.reading = False
        return dropped

    def feed(self, line, now):
        """One line of the helper: "unlock" when it is time, "hold" when a
        match waits for a possible blank, else None (a match with the
        screen off waits for the next resume)."""
        words = line.split()
        if not words:
            return None
        what, arg = words[0], (words[1] if len(words) > 1 else "")
        if what == "ready":
            self.state = "ready"
            self.reading = False
        elif what == "paused":
            self.state = "paused"
            self.reading = False
        elif what == "finger":
            self.reading = True
            self.finger_at = now
        elif what == "retry":
            self.reading = False
            self.message = (RETRY_TEXT.get(arg, RETRY_TEXT["again"]), BAD_TONE, now + MESSAGE_S)
        elif what == "no-match":
            self.reading = False
            self.message = (NOT_RECOGNIZED, BAD_TONE, now + MESSAGE_S)
        elif what == "lockout":
            self.reading = False
            try:
                self.lockout_until = now + int(arg)
            except ValueError:
                self.lockout_until = now + 30
            self.state = "lockout"
        elif what == "need-pin":
            self.reading = False
            self.need_pin = arg if arg in NEED_PIN_TEXT else "lockout"
            self.state = "need-pin"
        elif what == "unavailable":
            self.reading = False
            self.state = "off"
            self.off_reason = arg
        elif what == "match":
            self.reading = False
            self.state = "match"
            return self.matched(now)
        return None

    def matched(self, now):
        if self.armed_at is None:
            return None  # the screen is off: not now
        if self.finger_at is not None and self.finger_at - self.armed_at <= PRESS_WAKE_S:
            return "unlock"  # pressed to wake, the finger still on it
        self.held_until = now + POWER_GRACE_S
        return "hold"

    def due(self, now):
        """A held match whose moment has passed with the screen on."""
        if self.held_until is not None and now >= self.held_until:
            self.held_until = None
            return True
        return False

    def paused(self):
        """duo-lock paused the helper (the screen went off)."""
        self.armed_at = None

    def retry_worth(self):
        """The helper gave up for a reason that may pass (the reader was
        busy, an error): start it again when the screen comes on."""
        return self.state == "off" and self.off_reason in ("busy", "error")

    def text(self, now):
        """(text, tone) for the line under the PIN prompt, or None."""
        if self.state == "need-pin":
            return NEED_PIN_TEXT[self.need_pin], BAD_TONE
        if self.state in ("off", "starting"):
            return None
        if self.state == "lockout" and now < self.lockout_until:
            return LOCKOUT_TEXT % int(self.lockout_until - now + 0.999), BAD_TONE
        if self.reading or self.held_until is not None or self.state == "match":
            return READING, BUSY_TONE
        if self.message is not None and now < self.message[2]:
            return self.message[0], self.message[1]
        return HINT, HINT_TONE

    def ticking(self, now):
        """The line changes by itself soon (redraw within a second)."""
        if self.state == "lockout" and now < self.lockout_until:
            return True
        if self.held_until is not None:
            return True
        return self.message is not None and now < self.message[2]
