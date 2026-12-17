"""The Fingerprint page under GTK 4 + libadwaita (tests/run-gtk.sh
tests/gtk_fingerprint_page.py), against stand-ins for fprintd and for the
root helper (no D-Bus, no sudo): laid out at one panel's size (538 x 757);
with no PIN only the way to the Lock screen page; the PIN asked when the
page opens (a wrong one keeps it closed); no reader; the reader and no
fingerprint; "Add a fingerprint" through root's helper with the PIN (the
page itself never claims or enrols), fprintd's own duplicate check, every
retry's instruction (not counted), the ring and "Touch N of up to M", the
TA ending before its maximum, the helper told to stop after it; Cancel
while waiting; the page's own timeout; a failed enrolment ("Something went
wrong") with Try again; the reader busy; a PIN root refuses; "Touch to
test" with a retry, "Reading..." when the finger lands, and a match, and
with an error; "Add a fingerprint" a while after the PIN asks for it again;
Remove (asked first, root's helper with the PIN). Pictures to $OUT."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)  # gtk_battery_page's helpers (python3 -I adds no script directory)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402
from gtk_battery_page import render, spin, texts  # noqa: E402

OUT = os.environ.get("OUT", "/tmp")


class FakeFprint:
    """fprintd as the page sees it: calls answer at once (on the main loop),
    the test plays the signals."""

    def __init__(self, page, device="Surface Duo 2 fingerprint reader", fingers=()):
        self.page = page
        self.device = device
        self.fingers = list(fingers)
        self.n_stages = 25  # the TA's 24 at most + fprintd's duplicate check
        self.calls = []
        self.fail = {}

    def connect(self, done):
        GLib.idle_add(lambda: done(self.device, "NoSuchDevice" if not self.device else "") or False)

    def stages(self):
        return self.n_stages

    def call(self, method, args=None, done=None):
        self.calls.append((method,) + tuple(args or ()))
        if method in self.fail:
            out = (False, self.fail[method])
        elif method == "ListEnrolledFingers":
            out = (True, [list(self.fingers)]) if self.fingers else (False, "NoEnrolledPrints")
        elif method == "DeleteEnrolledFinger":
            self.fingers.remove(args[0])
            out = (True, ())
        else:
            out = (True, ())
        if done:
            GLib.idle_add(lambda: done(*out) or False)

    def enroll(self, result, done=False):
        """fprintd's EnrollStatus, as root's helper relays it."""
        self.page.helper.on_line(["status", result, "done" if done else "more"])
        spin(50)

    def verify(self, result, done=False):
        self.page.on_status("VerifyStatus", result, done)
        spin(50)

    def methods(self):
        return [c[0] for c in self.calls]


class FakeHelper:
    """duo-lock-helper fingerprint-enrol: what the page started it with; the
    test plays its lines (FakeFprint.enroll) and its end."""

    def __init__(self, finger, pin, on_line, on_exit):
        self.finger, self.pin = finger, pin
        self.on_line, self.on_exit = on_line, on_exit
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def end(self, code):
        self.on_exit(code)
        spin(100)


def answer_pin(win, pin, failures):
    """The page's PIN dialog, answered with `pin`."""
    d = win.get_visible_dialog()
    spin(200)
    if d is None or "PIN" not in (d.get_heading() or ""):
        failures.append("no PIN dialog")
        return
    entry = d.get_extra_child().get_first_child()
    entry.set_text(pin)
    spin(100)
    d.emit("response", "ok")
    d.force_close()
    spin(300)


def main():
    from duosettings import fingerprint, fingerprintpage, system
    from duosettings import main as dmain

    app = Adw.Application(
        application_id="org.duo2os.SettingsTest", flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    failures = []
    st = {"fake": None}

    def make_client(page):
        fake = FakeFprint(page, **st.get("fake_args", {}))
        st["fake"] = fake
        return fake

    fingerprintpage.FingerprintPage.new_client = make_client
    helpers, deletes = [], []

    def make_helper(_page, finger, pin_text, on_line, on_exit):
        helpers.append(FakeHelper(finger, pin_text, on_line, on_exit))
        return helpers[-1]

    def run_delete(_page, finger, pin_text, done):
        deletes.append((finger, pin_text))
        st["fake"].fingers.remove(finger)
        out = ""
        if st.get("refused"):  # the reader's database was refused: all went
            st["fake"].fingers[:] = []
            out = "removed-all\n"
        GLib.idle_add(lambda: done(0, out) or False)

    fingerprintpage.FingerprintPage.new_enrol_helper = make_helper
    fingerprintpage.FingerprintPage.run_delete = run_delete
    # the page is listed on a phone with the reader; the PIN is the lock's
    fingerprintpage.FingerprintPage.available = classmethod(lambda cls: True)
    pin = {"set": False, "checked": []}
    fingerprintpage.pin_set = lambda: pin["set"]
    system.home_state = lambda *a, **k: {"state": "plain"}

    def check_pin(_page, text, done):
        pin["checked"].append(text)
        GLib.idle_add(lambda: done(*((True, None) if text == "2468" else (False, "wrong"))))

    fingerprintpage.FingerprintPage.check_pin = check_pin

    def activate(a):
        css = Gtk.CssProvider()
        css.load_from_string(dmain.CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        win = dmain.Window(a)
        win.set_default_size(538, 757)
        win.present()
        st["win"] = win

    def want(texts_now, *wanted):
        for w in wanted:
            if not any(w in (s or "") for s in texts_now):
                failures.append("missing: %r" % w)

    app.connect("activate", activate)
    app.register(None)
    app.activate()
    spin(800)
    win = st["win"]

    # No PIN: only the way to one (no reader is asked).
    st["fake_args"] = {"device": None}
    if not win.open_tag("fingerprint"):
        failures.append("duo-settings fingerprint does not open the page")
    page = win.current
    spin(300)
    want(texts(win), fingerprint.NO_PIN_TITLE, "Set a PIN")
    if st["fake"] is not None or page.list_group.get_visible():
        failures.append("the reader is shown without a PIN")
    render(win, os.path.join(OUT, "fingerprint-no-pin.png"))
    page.gate_clicked()
    spin(300)
    if win.current is page or win.current.get_tag() != "LockPage":
        failures.append("Set a PIN does not lead to the Lock screen page")
    win.open(page)
    spin(300)

    # A PIN: asked first; a wrong one keeps the page closed.
    pin["set"] = True
    page.hidden()
    page.shown()
    answer_pin(win, "1111", failures)
    if pin["checked"][-1:] != ["1111"] or page.list_group.get_visible():
        failures.append("a wrong PIN opened the page: %r" % pin["checked"])
    want(texts(win), fingerprint.LOCKED_TITLE, "Enter PIN")
    page.gate_clicked()
    answer_pin(win, "2468", failures)

    # No reader: the page says so and offers nothing.
    want(texts(win), "Fingerprint reader", "No fingerprint reader found", fingerprint.SENSOR_HINT)
    if page.add_row.get_sensitive() or page.test_row.get_sensitive():
        failures.append("add / test offered without a reader")
    page.hidden()

    # The reader, no fingerprint yet.
    st["fake_args"] = {}
    page.client = None
    page.shown()  # a new visit: the PIN again
    answer_pin(win, "2468", failures)
    spin(300)
    fake = st["fake"]
    want(texts(win), "Surface Duo 2 fingerprint reader", "No fingerprints yet", "Add a fingerprint")
    if not page.add_row.get_sensitive() or page.test_row.get_sensitive():
        failures.append("add should be offered, the test not")
    render(win, os.path.join(OUT, "fingerprint-page-empty.png"))

    # Add a fingerprint: root's helper with the PIN (the page claims nothing).
    n_calls = len(fake.calls)
    page.add()
    spin(300)
    d = page.dialog
    h = helpers[-1] if helpers else None
    if h is None or (h.finger, h.pin) != ("right-thumb", "2468"):
        failures.append("enrol helper: %r" % ((h.finger, h.pin) if h else None,))
    if any(c[0] in ("Claim", "EnrollStart") for c in fake.calls[n_calls:]):
        failures.append("the page enrols itself: %r" % fake.calls[n_calls:])
    if d.big.get_label() != "Touch 1 of up to 25" or d.text.get_label() != "Touch the sensor.":
        failures.append("start: %r %r" % (d.big.get_label(), d.text.get_label()))
    render(d, os.path.join(OUT, "fingerprint-add-start.png"))
    fake.enroll("enroll-stage-passed")  # fprintd's duplicate check
    page.on_stages()  # the total stays
    if d.big.get_label() != "Touch 2 of up to 25":
        failures.append("after the check: %r" % d.big.get_label())
    for result in (
        "enroll-remove-and-retry",
        "enroll-swipe-too-short",
        "enroll-finger-not-centered",
        "enroll-retry-scan",
    ):
        fake.enroll(result)
        word = fingerprint.RETRY_TEXT[result[len("enroll-") :]]
        if d.text.get_label() != word:
            failures.append("%s: %r" % (result, d.text.get_label()))
    if d.big.get_label() != "Touch 2 of up to 25":
        failures.append("a retry counted as a touch: %r" % d.big.get_label())
    for _i in range(11):
        fake.enroll("enroll-stage-passed")
    if d.big.get_label() != "Touch 13 of up to 25" or abs(d.ring.fraction - 12 / 25) > 0.01:
        failures.append("progress: %r %r" % (d.big.get_label(), d.ring.fraction))
    if not d.text.get_label().startswith("Keep touching the sensor."):
        failures.append("after a touch: %r" % d.text.get_label())
    render(d, os.path.join(OUT, "fingerprint-add-progress.png"))
    fake.fingers = ["right-thumb"]
    fake.enroll("enroll-stage-passed")
    fake.enroll("enroll-completed", True)  # the TA had enough: 13 of its 24
    spin(300)
    if d.big.get_label() != "Fingerprint added" or d.button_role != "done":
        failures.append("done: %r %r" % (d.big.get_label(), d.button_role))
    if not h.cancelled or page.helper is not None:
        failures.append("the helper not told to stop after done")
    h.end(0)
    render(d, os.path.join(OUT, "fingerprint-add-done.png"))
    d.close()
    spin(300)
    want(texts(win), "Fingerprint 1", "Touch to test")
    if not page.test_row.get_sensitive():
        failures.append("the test is not offered with a fingerprint")
    render(win, os.path.join(OUT, "fingerprint-page-one.png"))

    # Cancel while waiting: the helper stops (root's EnrollStop and Release).
    page.add()
    spin(300)
    if helpers[-1].finger != "left-index-finger":
        failures.append("second finger: %r" % helpers[-1].finger)
    page.dialog.on_button("cancel")
    spin(300)
    if page.dialog is not None or not helpers[-1].cancelled:
        failures.append("cancel: the dialog stayed or the helper was not told")

    # The reader busy (the lock screen's claim): Try again.
    page.add()
    spin(300)
    helpers[-1].on_line(["error", "AlreadyInUse"])
    spin(200)
    if (
        page.dialog.text.get_label() != fingerprint.GENERIC_TEXT
        or page.dialog.button_role != "again"
        or not helpers[-1].cancelled
    ):
        failures.append("busy: %r" % page.dialog.text.get_label())
    page.dialog.close()
    spin(300)

    # Root refuses the PIN (changed meanwhile): the page asks for it again.
    page.add()
    spin(300)
    helpers[-1].end(1)
    if page.dialog.button_role != "again" or page.pin is not None:
        failures.append("refused PIN: %r %r" % (page.dialog.button_role, page.pin))
    page.dialog.close()
    spin(300)
    page.ask_pin(lambda: None)
    answer_pin(win, "2468", failures)

    # The page's own timeout, then a failure and Try again.
    page.add()
    spin(300)
    page.timed_out()
    spin(200)
    d = page.dialog
    if d.text.get_label() != fingerprint.TIMEOUT_TEXT or d.button_role != "again":
        failures.append("timeout: %r %r" % (d.text.get_label(), d.button_role))
    render(d, os.path.join(OUT, "fingerprint-add-timeout.png"))
    d.on_button("again")
    spin(400)
    if page.op != "enrol" or helpers[-1].finger != "left-index-finger" or helpers[-1].cancelled:
        failures.append("try again: %r %r" % (page.op, helpers[-1].finger))
    fake.enroll("enroll-unknown-error", True)
    spin(200)
    d = page.dialog
    if (
        d.text.get_label() != "Something went wrong. Try again."
        or d.big.get_label() != "Fingerprint not added"
        or d.button_role != "again"
    ):
        failures.append("failed: %r %r %r" % (d.big.get_label(), d.text.get_label(), d.button_role))
    render(d, os.path.join(OUT, "fingerprint-add-error.png"))
    page.dialog.close()
    spin(300)

    # Touch to test: a retry, then a match.
    page.test()
    spin(300)
    d = page.dialog
    if fake.calls[-1] != ("VerifyStart", "any"):
        failures.append("verify: %r" % (fake.calls[-1],))
    fake.verify("verify-retry-scan")
    if d.text.get_label() != fingerprint.RETRY_TEXT["retry-scan"]:
        failures.append("verify retry: %r" % d.text.get_label())
    page.on_finger(True)  # fprintd's finger-present
    if d.big.get_label() != fingerprint.READING_TEXT:
        failures.append("no Reading when the finger lands: %r" % d.big.get_label())
    render(d, os.path.join(OUT, "fingerprint-test-reading.png"))
    fake.verify("verify-match", True)
    spin(300)
    if d.big.get_label() != "Recognized" or fake.methods()[-2:] != ["VerifyStop", "Release"]:
        failures.append("match: %r %r" % (d.big.get_label(), fake.methods()[-2:]))
    render(d, os.path.join(OUT, "fingerprint-test-match.png"))
    d.close()
    spin(300)

    # Touch to test: an error asks to try again.
    page.test()
    spin(300)
    d = page.dialog
    fake.verify("verify-disconnected", True)
    spin(300)
    if (
        d.big.get_label() != "Couldn't check"
        or d.text.get_label() != "Something went wrong. Try again."
        or d.button_role != "again"
    ):
        failures.append(
            "verify error: %r %r %r" % (d.big.get_label(), d.text.get_label(), d.button_role)
        )
    d.close()
    spin(300)

    # A while after the PIN, adding asks for it again.
    page.pin_at -= fingerprint.PIN_FRESH_S + 1
    n_checked = len(pin["checked"])
    page.add()
    spin(300)
    if page.op is not None:
        failures.append("added without the PIN a while after it")
    answer_pin(win, "2468", failures)
    if len(pin["checked"]) != n_checked + 1 or page.op != "enrol":
        failures.append("the PIN did not lead to the enrolment: %r" % page.op)
    else:
        page.dialog.close()
        spin(300)

    # Remove: asked first, then root's helper with the PIN; the list again.
    n_calls = len(fake.calls)
    page.remove("right-thumb")
    spin(300)
    dialog = win.get_visible_dialog()
    if dialog is None or "Remove Fingerprint 1?" not in dialog.get_heading():
        failures.append("remove is not asked first")
    else:
        dmain.respond(dialog, "ok")
    spin(400)
    if deletes[-1:] != [("right-thumb", "2468")] or fake.methods()[-1:] != ["ListEnrolledFingers"]:
        failures.append("remove: %r %r" % (deletes, fake.calls[n_calls:]))
    if any(c[0] in ("Claim", "DeleteEnrolledFinger") for c in fake.calls[n_calls:]):
        failures.append("the page removes itself: %r" % fake.calls[n_calls:])
    want(texts(win), "No fingerprints yet")

    # A delete that found the database refused: every fingerprint went, and
    # the page says so (none stays listed that would never match).
    fake.fingers[:] = ["right-thumb", "left-thumb"]
    st["refused"] = True
    page.refresh()
    spin(300)
    page.remove("right-thumb")
    spin(300)
    dialog = win.get_visible_dialog()
    if dialog is not None and "Remove" in dialog.get_heading():
        dmain.respond(dialog, "ok")
    spin(400)
    dialog = win.get_visible_dialog()
    if dialog is None or dialog.get_heading() != "All fingerprints removed":
        failures.append("removed-all is not told: %r" % (dialog and dialog.get_heading()))
    else:
        dmain.respond(dialog, "ok")
        spin(300)
    want(texts(win), "No fingerprints yet")
    page.hidden()
    for f in failures:
        print("FAIL", f)
    print("fingerprint page: %s" % ("ok" if not failures else "%d failures" % len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
