"""Settings > Fingerprint, the pure parts: which finger slot a new
fingerprint takes, what each of fprintd's EnrollStatus / VerifyStatus
results tells the user (Android's words, fingerprint/README.md's table),
and the enrolment's progress. The page (fingerprintpage.py) talks to
fprintd; this module only decides (tests/test_fingerprint.py)."""

import gettext
import os

_ = gettext.gettext

# The reader: the kernel's fpc1020_tee, and the TA the stock import copies
# from the phone's own modem partition (no TA, no reader: no page).
SENSOR_DEV = "/dev/fpc1020"
TA_FILE = "/opt/duo2-fingerprint-ta/fpcrel.mdt"

# The PIN the page asked when it was opened also lets a fingerprint be added
# this soon after; later "Add a fingerprint" asks for it again.
PIN_FRESH_S = 30

READING_TEXT = _("Reading\u2026")
NO_PIN_TITLE = _("Set a PIN first")
NO_PIN_TEXT = _(
    "A fingerprint unlocks the phone only with a PIN to fall back on, and the PIN "
    "is needed after a restart. Set one on the Lock screen page."
)
LOCKED_TITLE = _("Enter your PIN")
LOCKED_TEXT = _("Your fingerprints are shown after the PIN.")

# fprintd keeps a print per finger name. Like Android, the user does not
# choose a finger: a new fingerprint takes the first free name of this list
# and is shown as "Fingerprint N" (its place in the list). The thumb of the
# right hand and the index finger of the left reach the power button.
FINGERS = (
    "right-thumb",
    "left-index-finger",
    "right-index-finger",
    "left-thumb",
    "right-middle-finger",
    "left-middle-finger",
    "right-ring-finger",
    "left-ring-finger",
    "right-little-finger",
    "left-little-finger",
)
MAX_FINGERPRINTS = 5  # as Android

# Seconds without a word from the sensor before the page stops waiting (the
# driver's own limit is longer: fprintd would only say "failed").
IDLE_SECONDS = 60

SENSOR_HINT = _("The sensor is the power button on the right edge. Touch it without pressing.")
TIMEOUT_TEXT = _("No finger detected. Timed out.")
# Any failure of the reader or its trusted application during an enrolment or
# a test (fprintd's "disconnected" / "unknown-error"): the next try loads
# everything again, so the user is asked to try again, not told the hardware
# is gone.
GENERIC_TEXT = _("Something went wrong. Try again.")

# What the finger must do, per retry result (fprintd's names after
# "enroll-" / "verify-"). retry-scan stands for several of the TA's reasons
# (fprintd has one result for them): couldn't read, dirty, move, try again.
RETRY_TEXT = {
    "remove-and-retry": _("Lift your finger, then touch the sensor."),
    "swipe-too-short": _("You removed your finger too fast. Hold it on the sensor."),
    "too-fast": _("You removed your finger too fast. Hold it on the sensor."),
    "finger-not-centered": _("Partial fingerprint detected. Center your finger."),
    "retry-scan": _(
        "Couldn't read it. Clean the sensor or move your finger slightly, and try again."
    ),
}


def reader_present(exists=os.path.exists):
    """The phone has a fingerprint reader this system can use."""
    return exists(SENSOR_DEV) and exists(TA_FILE)


def pin_fresh(entered_at, now):
    """The PIN entered at `entered_at` (monotonic seconds, or None) still
    covers adding a fingerprint."""
    return entered_at is not None and 0 <= now - entered_at <= PIN_FRESH_S


def finger_label(name):
    """The label "Fingerprint N" for a finger name of FINGERS (any other name, one
    enrolled elsewhere, keeps a readable form of its own)."""
    if name in FINGERS:
        return _("Fingerprint %d") % (FINGERS.index(name) + 1)
    return name.replace("-", " ").capitalize()


def sort_fingers(names):
    """The enrolled fingers in the order they are shown (FINGERS first)."""
    return sorted(names, key=lambda n: (FINGERS.index(n) if n in FINGERS else 99, n))


def next_finger(enrolled):
    """The finger name a new fingerprint takes, or None when there is no
    room (MAX_FINGERPRINTS of ours, or no free name)."""
    ours = [n for n in enrolled if n in FINGERS]
    if len(ours) >= MAX_FINGERPRINTS:
        return None
    for name in FINGERS:
        if name not in enrolled:
            return name
    return None


class Enrolment:
    """One "Add a fingerprint": the touches taken and how far along it is,
    the instruction and the end. The progress is a percentage of the most
    touches there can be (NumEnrollStages: the TA's own count of the touches
    it still takes at most, after each touch it took, plus fprintd's
    duplicate check; the TA ends sooner, as soon as it has enough of the
    finger, and then it jumps to 100 %). It never goes back, stays below
    100 % until fprintd says the fingerprint is stored ("completed"), and a
    refused touch (a retry) does not count.

    status(result, done) takes an EnrollStatus signal; state is "touch"
    (going on), "done" (saved), "failed" or "timeout"."""

    def __init__(self, stages):
        self.stages = max(int(stages or 0), 1)
        self.passed = 0
        self.shown = 0  # the percentage shown so far: it never goes back
        self.state = "touch"
        self.text = _("Touch the sensor.")

    def set_stages(self, stages):
        if stages and stages > 0:
            self.stages = int(stages)

    def percent(self):
        """0-99 while it goes on, 100 only once the fingerprint is stored."""
        if self.state == "done":
            return 100
        self.shown = max(self.shown, min(99, 100 * self.passed // self.stages))
        return self.shown

    def fraction(self):
        return self.percent() / 100.0

    def progress_label(self):
        """The big line: the percentage, or how it ended."""
        if self.state == "done":
            return _("Fingerprint added")
        if self.state in ("failed", "timeout"):
            return _("Fingerprint not added")
        return _("%d%%") % self.percent()

    def status(self, result, done):
        kind = result[len("enroll-") :] if result.startswith("enroll-") else result
        if kind == "stage-passed":
            self.passed += 1
            self.text = _("Keep touching the sensor. Move your finger a little each time.")
        elif kind == "completed":
            self.state = "done"
            self.passed = max(self.passed, self.stages)
            self.text = _("Fingerprint enrolled.")
        elif kind in RETRY_TEXT:
            self.text = RETRY_TEXT[kind]
        elif kind == "duplicate":
            self.text = _("This fingerprint is already added.")
        elif kind == "data-full":
            self.text = _("No room for another fingerprint.")
        elif kind == "failed":
            self.text = _("Fingerprint not saved. Try again.")
        else:  # unknown-error, disconnected (also too hot), anything new
            self.text = GENERIC_TEXT
        if done and self.state != "done":
            self.state = "failed"
        return self.state

    def timed_out(self):
        self.state = "timeout"
        self.text = TIMEOUT_TEXT


def verify_view(result):
    """(title, text, ok) for a VerifyStatus result: ok is True for a match,
    False for no match or an error, None while it goes on (a retry: the
    title is then the page's own)."""
    kind = result[len("verify-") :] if result.startswith("verify-") else result
    if kind == "match":
        return _("Recognized"), _("Fingerprint recognized."), True
    if kind == "no-match":
        return _("Not recognized"), _("Not recognized. Try again."), False
    if kind in RETRY_TEXT:
        return None, RETRY_TEXT[kind], None
    return _("Couldn't check"), GENERIC_TEXT, False
