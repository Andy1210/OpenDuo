"""Settings > Fingerprint: the phone user's fingerprints, through fprintd
(net.reactivated.Fprint on the system bus; the reader is the Surface Duo
2's power button, libfprint's fpc_duo2 driver, fingerprint/README.md).
The page lists them and runs "Touch to test" as the user; adding and
removing one is root's, after the PIN (duo-lock-helper fingerprint-enrol /
fingerprint-delete through sudo, the PIN on stdin; the enrolment's progress
comes back line by line). The enrolled fingerprints (Remove asks first), "Add
a fingerprint" (a ring that fills with each touch the reader takes and the
percentage, what the finger must do after every touch, Android's words) and
"Touch to test" ("Reading..." as soon as a finger is on the sensor). A
failure of the reader asks to try again.
A fingerprint needs a PIN (Android's rule; the lock screen's fingerprint
unlock is duo-shell's): with none the page only leads to the Lock screen
page; with one it asks for it when it is opened, and again for "Add a
fingerprint" when that was not right after. The PIN is checked by
duo-lock-helper verify, the lock screen's own door, and kept by the page
for this visit only: root checks it again for every addition and removal.
The page is listed only on a phone with the reader
(fingerprint.reader_present). The polkit rule
fingerprint/50-duo2-fprintd.rules lets the user verify without a password
(nothing else). What each result says is in fingerprint.py
(tests/test_fingerprint.py); tests/gtk_fingerprint_page.py drives the page
with stand-ins for fprintd and the helper."""

import math

from gi.repository import Adw, Gio, GLib, Gtk

from . import fingerprint as fp
from . import system
from .main import Page, _, ask, inform, pin_dialog, run_with_input


def pin_set():
    return system.lock_policy()["pin"] == "yes"


BUS_NAME = "net.reactivated.Fprint"
MANAGER_PATH = "/net/reactivated/Fprint/Manager"
MANAGER_IFACE = "net.reactivated.Fprint.Manager"
DEVICE_IFACE = "net.reactivated.Fprint.Device"
ERROR = "net.reactivated.Fprint.Error."


def error_name(err):
    """fprintd's error name without its prefix ("NoEnrolledPrints"), or ""."""
    name = Gio.DBusError.get_remote_error(err) or ""
    return name[len(ERROR) :] if name.startswith(ERROR) else name


class Fprint:
    """fprintd's default device, without blocking the window. call(method,
    args, done): done(True, the reply's values) or done(False, the error
    name). on_status(signal, result, done) for EnrollStatus / VerifyStatus,
    on_stages() when NumEnrollStages changes, on_finger(present) when a
    finger lands on the sensor or leaves it."""

    def __init__(self, on_status, on_stages, on_finger=None):
        self.on_status = on_status
        self.on_stages = on_stages
        self.on_finger = on_finger
        self.device = None

    def connect(self, done):
        """done(device name) or done(None, why)."""

        def got_device(_src, res):
            try:
                self.device = Gio.DBusProxy.new_for_bus_finish(res)
            except GLib.Error:
                done(None, "")
                return
            self.device.connect("g-signal", self._signal)
            self.device.connect("g-properties-changed", self._properties)
            name = self.device.get_cached_property("name")
            done(name.unpack() if name else _("Fingerprint reader"), "")

        def got_path(proxy, res):
            try:
                (path,) = proxy.call_finish(res).unpack()
            except GLib.Error as e:
                done(None, error_name(e))
                return
            Gio.DBusProxy.new_for_bus(
                Gio.BusType.SYSTEM,
                Gio.DBusProxyFlags.NONE,
                None,
                BUS_NAME,
                path,
                DEVICE_IFACE,
                None,
                got_device,
            )

        def got_manager(_src, res):
            try:
                manager = Gio.DBusProxy.new_for_bus_finish(res)
            except GLib.Error:
                done(None, "")
                return
            manager.call("GetDefaultDevice", None, Gio.DBusCallFlags.NONE, 30000, None, got_path)

        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SYSTEM,
            Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES,
            None,
            BUS_NAME,
            MANAGER_PATH,
            MANAGER_IFACE,
            None,
            got_manager,
        )

    def stages(self):
        v = self.device.get_cached_property("num-enroll-stages") if self.device else None
        return v.unpack() if v else 0

    def call(self, method, args=None, done=None):
        if self.device is None:
            if done:
                done(False, "NoSuchDevice")
            return

        def finish(proxy, res):
            try:
                out = proxy.call_finish(res).unpack()
            except GLib.Error as e:
                if done:
                    done(False, error_name(e))
                return
            if done:
                done(True, out)

        params = GLib.Variant("(%s)" % ("s" * len(args)), tuple(args)) if args else None
        self.device.call(method, params, Gio.DBusCallFlags.NONE, 60000, None, finish)

    def _properties(self, _proxy, changed, _invalidated):
        props = changed.unpack()
        if "num-enroll-stages" in props:
            self.on_stages()
        if "finger-present" in props and self.on_finger is not None:
            self.on_finger(bool(props["finger-present"]))

    def _signal(self, _proxy, _sender, signal, params):
        if signal in ("EnrollStatus", "VerifyStatus"):
            result, done = params.unpack()
            self.on_status(signal, result, done)


class EnrolHelper:
    """`sudo -n duo-lock-helper fingerprint-enrol FINGER`: the PIN on its
    stdin (never on a command line), then on_line(words) for each line it
    prints (stages N, finger, status RESULT done|more, error NAME) and
    on_exit(exit code) at its end. cancel() asks it to stop (EnrollStop
    and Release are root's then)."""

    def __init__(self, finger, pin, on_line, on_exit):
        self.on_line, self.on_exit = on_line, on_exit
        self.stdin = None
        try:
            self.proc = Gio.Subprocess.new(
                ["sudo", "-n", system.LOCK_HELPER, "fingerprint-enrol", finger],
                Gio.SubprocessFlags.STDIN_PIPE
                | Gio.SubprocessFlags.STDOUT_PIPE
                | Gio.SubprocessFlags.STDERR_SILENCE,
            )
            self.stdin = self.proc.get_stdin_pipe()
            self.stdin.write_all((pin + "\n").encode(), None)
        except GLib.Error:
            GLib.idle_add(lambda: on_exit(-1) or False)
            return
        self.out = Gio.DataInputStream.new(self.proc.get_stdout_pipe())
        self.out.read_line_async(GLib.PRIORITY_DEFAULT, None, self._line)

    def _line(self, stream, res):
        try:
            line, _n = stream.read_line_finish_utf8(res)
        except GLib.Error:
            line = None
        if line is None:
            self.proc.wait_async(None, self._done)
            return
        if line.split():
            self.on_line(line.split())
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self._line)

    def _done(self, proc, res):
        try:
            proc.wait_finish(res)
            code = proc.get_exit_status() if proc.get_if_exited() else -1
        except GLib.Error:
            code = -1
        self.on_exit(code)

    def cancel(self):
        if self.stdin is not None:
            try:
                self.stdin.write_all(b"cancel\n", None)
                self.stdin.close(None)
            except GLib.Error:
                pass
            self.stdin = None


class Ring(Gtk.DrawingArea):
    """The fingerprint graphic: a ring that fills as the touches are taken
    around a drawn fingerprint whose ridges light up with it (no icon: the
    picture does not depend on the icon theme)."""

    RIDGES = 7

    SIZE = 168

    def __init__(self, **kw):
        super().__init__(content_width=self.SIZE, content_height=self.SIZE, **kw)
        self.fraction = 0.0
        self.state = "touch"
        self.set_draw_func(self._draw)

    def set(self, fraction, state):
        self.fraction, self.state = fraction, state
        self.queue_draw()

    def _accent(self):
        if self.state in ("failed", "timeout"):
            return (0.88, 0.11, 0.14)
        if self.state == "done":
            return (0.18, 0.76, 0.49)
        try:
            c = Adw.StyleManager.get_default().get_accent_color_rgba()
            return (c.red, c.green, c.blue)
        except AttributeError:  # libadwaita before 1.6
            return (0.21, 0.52, 0.89)

    def _draw(self, _area, cr, width, height):
        r = min(width, height) / 2 - 8
        cx, cy = width / 2, height / 2
        accent = self._accent()
        cr.set_line_cap(1)  # round
        cr.set_line_width(8)
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        if self.fraction > 0:
            cr.set_source_rgb(*accent)
            start = -math.pi / 2
            cr.arc(cx, cy, r, start, start + 2 * math.pi * min(self.fraction, 1.0))
            cr.stroke()
        # The ridges, inner to outer: open at the bottom, each a little
        # turned, as a fingertip's whorl; lit from the centre as it fills.
        lit = round(self.fraction * self.RIDGES)
        if self.state in ("failed", "timeout"):
            lit = self.RIDGES
        cr.set_line_width(4.5)
        step = (r - 22) / self.RIDGES
        for i in range(self.RIDGES):
            ri = 9 + i * step
            a0 = math.radians(140 - i * 3 + (i % 2) * 8)
            a1 = math.radians(400 + i * 2 - (i % 3) * 6)
            if i < lit:
                cr.set_source_rgb(*accent)
            else:
                cr.set_source_rgba(1, 1, 1, 0.28)
            cr.arc(cx, cy + 4, ri, a0, a1)
            cr.stroke()


class TouchDialog(Adw.Dialog):
    """Adding a fingerprint, or the test: the ring around a fingerprint, the
    big line (the percentage, "45%"), what to do now, where the sensor is, and
    one button (Cancel while it runs, then Done / Try again)."""

    def __init__(self, title, on_button, on_closed):
        super().__init__(title=title)
        self.set_content_width(360)
        self.on_button = on_button
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, "set_margin_" + side)(18)
        self.ring = Ring(halign=Gtk.Align.CENTER)
        box.append(self.ring)
        self.big = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.big.add_css_class("title-2")
        box.append(self.big)
        self.text = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.text.set_size_request(-1, 48)
        box.append(self.text)
        hint = Gtk.Label(label=fp.SENSOR_HINT, wrap=True, justify=Gtk.Justification.CENTER)
        hint.add_css_class("dim-label")
        box.append(hint)
        self.button = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        self.button.add_css_class("pill")
        self.button.connect("clicked", lambda _b: self.on_button(self.button_role))
        self.button_role = "cancel"
        box.append(self.button)
        view.set_content(box)
        self.set_child(view)
        self.connect("closed", lambda _d: on_closed())

    def show(self, big, text, fraction, state):
        self.big.set_label(big)
        self.text.set_label(text)
        self.ring.set(fraction, state)
        if state == "done":
            self.set_button(_("Done"), "done")
        elif state in ("failed", "timeout"):
            self.set_button(_("Try again"), "again")
        else:
            self.set_button(_("Cancel"), "cancel")

    def set_button(self, label, role):
        self.button.set_label(label)
        self.button_role = role
        if role == "cancel":
            self.button.remove_css_class("suggested-action")
        else:
            self.button.add_css_class("suggested-action")


class FingerprintPage(Page):
    icon = "auth-fingerprint-symbolic"
    title = _("Fingerprint")

    @classmethod
    def available(cls):
        return fp.reader_present()

    def build(self):
        self.pin_at = None  # when the PIN was entered on this visit (monotonic s)
        self.pin = None  # that PIN: root checks it again to add or remove one
        self.gate_group = self.group()
        self.gate_row = Adw.ActionRow(use_markup=False)
        self.gate_row.add_prefix(Gtk.Image.new_from_icon_name("system-lock-screen-symbolic"))
        self.gate_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self.gate_btn.add_css_class("suggested-action")
        self.gate_btn.connect("clicked", lambda _b: self.gate_clicked())
        self.gate_row.add_suffix(self.gate_btn)
        self.gate_group.add(self.gate_row)
        self.gate_group.set_visible(False)
        self.gated = None
        self.client = None
        self.fingers = []
        self.op = None  # "enrol" or "verify" while the sensor is asked
        self.dialog = None
        self.enrolment = None
        self.helper = None  # the enrolment's root helper (EnrolHelper)
        self.idle = 0
        self.claimed = False
        self.releasing = False
        self.after_release = None  # what waits for the reader to be given back
        g = self.group(None, fp.SENSOR_HINT)
        self.reader_groups = [g]
        self.device_row = Adw.ActionRow(
            use_markup=False, title=_("Fingerprint reader"), subtitle=_("Looking…")
        )
        self.device_row.add_prefix(Gtk.Image.new_from_icon_name("auth-fingerprint-symbolic"))
        g.add(self.device_row)
        self.list_group = self.group(_("Your fingerprints"))
        self.reader_groups.append(self.list_group)
        self.rows = []
        g = self.group()
        self.reader_groups.append(g)
        self.add_row = self.action_row(
            "list-add-symbolic",
            _("Add a fingerprint"),
            _("Up to %d. You touch the sensor several times.") % fp.MAX_FINGERPRINTS,
            self.add,
        )
        g.add(self.add_row)
        self.test_row = self.action_row(
            "object-select-symbolic",
            _("Touch to test"),
            _("Check that the phone recognizes your fingerprint"),
            self.test,
        )
        g.add(self.test_row)
        self.show_fingers([], False)

    def action_row(self, icon, title, subtitle, fn):
        row = Adw.ActionRow(use_markup=False, title=title, subtitle=subtitle, activatable=True)
        row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", lambda _r: fn())
        return row

    def new_client(self):
        return Fprint(self.on_status, self.on_stages, self.on_finger)

    def new_enrol_helper(self, finger, pin, on_line, on_exit):
        return EnrolHelper(finger, pin, on_line, on_exit)

    def run_delete(self, finger, pin, done):
        """duo-lock-helper fingerprint-delete: done(exit code, its output)."""
        run_with_input(
            ["sudo", "-n", system.LOCK_HELPER, "fingerprint-delete", finger], pin + "\n", done
        )

    # -- the PIN first

    def shown(self):
        if not pin_set():
            self.gate("no-pin")
        elif self.pin_at is None:
            self.gate("pin")
            self.ask_pin(self.open_reader)
        else:
            self.open_reader()

    def gate(self, why):
        """Only the way to the PIN: `no-pin` (none is set) or `pin` (not
        entered on this visit)."""
        self.gated = why
        for g in self.reader_groups:
            g.set_visible(False)
        if why == "no-pin":
            self.gate_row.set_title(fp.NO_PIN_TITLE)
            self.gate_row.set_subtitle(fp.NO_PIN_TEXT)
            self.gate_btn.set_label(_("Set a PIN"))
        else:
            self.gate_row.set_title(fp.LOCKED_TITLE)
            self.gate_row.set_subtitle(fp.LOCKED_TEXT)
            self.gate_btn.set_label(_("Enter PIN"))
        self.gate_group.set_visible(True)

    def gate_clicked(self):
        if self.gated == "no-pin":
            self.window.open_tag("lock")
        else:
            self.shown()

    def open_reader(self):
        self.gated = None
        self.gate_group.set_visible(False)
        for g in self.reader_groups:
            g.set_visible(True)
        if self.client is None:
            self.client = self.new_client()
            self.client.connect(self.connected)
        else:
            self.refresh()

    def ask_pin(self, then):
        """The current PIN (the lock screen's, checked by root), then `then`."""

        entered_pin = []

        def entered(texts):
            entered_pin[:] = [texts[0]]
            self.check_pin(texts[0], answered)

        def answered(ok, problem):
            if ok:
                self.pin_at = GLib.get_monotonic_time() / 1e6
                self.pin = entered_pin[0]
                then()
            elif problem and problem.startswith("wait"):
                self.toast(_("Too many wrong PINs: try again in %s s") % problem.split()[1])
            elif problem == "wrong":
                self.toast(_("Wrong PIN"))
            else:
                self.toast(_("The PIN could not be checked"))

        pin_dialog(self.window, _("Fingerprint"), [fp.LOCKED_TITLE], entered)

    def check_pin(self, pin, done):
        """duo-lock-helper verify: done(ok, problem) (system.lock_answer)."""
        run_with_input(
            ["sudo", "-n", system.LOCK_HELPER, "verify"],
            pin + "\n",
            lambda code, out: done(*system.lock_answer(code, out)),
        )

    def connected(self, name, why=""):
        if name is None:
            self.client = None
            self.device_row.set_subtitle(
                _("No fingerprint reader found")
                if why in ("", "NoSuchDevice")
                else _("Not available (%s)") % why
            )
            self.show_fingers([], False)
            return
        self.device_row.set_subtitle(name)
        self.refresh()

    def refresh(self):
        if self.client is None:
            return

        def got(ok, out):
            if ok:
                self.show_fingers(list(out[0]), True)
            elif out == "NoEnrolledPrints":
                self.show_fingers([], True)
            else:
                self.show_fingers([], False)
                self.toast(_("Couldn't read the fingerprints (%s)") % out)

        self.client.call("ListEnrolledFingers", (GLib.get_user_name(),), got)

    def show_fingers(self, fingers, reader):
        self.fingers = fingers
        for row in self.rows:
            self.list_group.remove(row)
        self.rows = []
        for name in fp.sort_fingers(fingers):
            row = Adw.ActionRow(use_markup=False, title=fp.finger_label(name))
            row.add_prefix(Gtk.Image.new_from_icon_name("auth-fingerprint-symbolic"))
            remove = Gtk.Button(
                label=_("Remove"), valign=Gtk.Align.CENTER, tooltip_text=_("Remove")
            )
            remove.add_css_class("flat")
            remove.connect("clicked", lambda _b, n=name: self.remove(n))
            row.add_suffix(remove)
            self.list_group.add(row)
            self.rows.append(row)
        if not fingers:
            row = Adw.ActionRow(
                use_markup=False,
                title=_("No fingerprints yet"),
                subtitle=_("Add one to unlock the phone with a touch later."),
            )
            self.list_group.add(row)
            self.rows.append(row)
        self.add_row.set_sensitive(reader and fp.next_finger(fingers) is not None)
        self.test_row.set_sensitive(reader and bool(fingers))

    # -- claim / release: the device is fprintd's to lend, one user at a time

    def claim(self, then, fail=None):
        if self.releasing:  # one Claim after the last Release's answer
            self.after_release = lambda: self.claim(then, fail)
            return

        def got(ok, out):
            if ok:
                self.claimed = True
                then()
                return
            text = (
                _("The reader is busy. Try again.")
                if out == "AlreadyInUse"
                else (_("Not allowed (%s)") % out if out == "PermissionDenied" else fp.GENERIC_TEXT)
            )
            (fail or self.failed)(text)

        self.client.call("Claim", ("",), got)

    def release(self):
        if self.claimed and self.client is not None:
            self.claimed = False
            self.releasing = True

            def released(_ok, _out):
                self.releasing = False
                then, self.after_release = self.after_release, None
                if then:
                    then()

            self.client.call("Release", None, released)

    # -- adding a fingerprint

    def add(self):
        finger = fp.next_finger(self.fingers)
        if self.client is None or finger is None or self.op:
            return
        if not self.pin or not fp.pin_fresh(self.pin_at, GLib.get_monotonic_time() / 1e6):
            self.ask_pin(self.add)
            return
        self.op = "enrol"
        self.enrolment = fp.Enrolment(self.client.stages())
        self.dialog = TouchDialog(_("Add a fingerprint"), self.dialog_button, self.dialog_closed)
        self.show_enrolment()
        self.dialog.present(self.window)
        # Root checks the PIN again, claims the reader and enrols; its lines
        # are fprintd's signals (the page holds no claim).
        helper = self.new_enrol_helper(finger, self.pin, None, None)
        helper.on_line = lambda words: self.enrol_line(helper, words)
        helper.on_exit = lambda code: self.enrol_exit(helper, code)
        self.helper = helper
        self.keep_waiting()

    def enrol_line(self, helper, words):
        if helper is not self.helper or self.op != "enrol":
            return
        if words[0] == "stages" and len(words) == 2 and words[1].isdigit():
            self.enrolment.set_stages(int(words[1]))
            self.show_enrolment()
        elif words[0] == "finger":
            self.on_finger(True)
        elif words[0] == "status" and len(words) == 3:
            self.on_status("EnrollStatus", words[1], words[2] == "done")
        elif words[0] == "error":
            # The reader busy (the lock screen's claim), gone, refused: the
            # next try may work.
            why = words[1] if len(words) > 1 else ""
            self.failed(_("Not allowed") if why == "PermissionDenied" else fp.GENERIC_TEXT)

    def enrol_exit(self, helper, code):
        """The helper ended: before a last status only when it refused or failed."""
        if helper is not self.helper:
            return
        self.helper = None
        if self.op != "enrol":
            return
        problem = system.lock_answer(code, "")[1]
        if problem in ("wrong", "failed") or (problem or "").startswith("wait"):
            # The PIN was refused (changed meanwhile, or the back-off): ask again.
            self.pin = self.pin_at = None
            self.toast(_("Wrong PIN") if problem == "wrong" else _("The PIN could not be checked"))
        self.failed(fp.GENERIC_TEXT)

    def show_enrolment(self):
        e = self.enrolment
        if self.dialog is not None:
            self.dialog.show(e.progress_label(), e.text, e.fraction(), e.state)

    def on_finger(self, present):
        """A finger on the sensor: it is being read (the answer follows)."""
        if not present or self.dialog is None:
            return
        if self.op == "verify":
            self.dialog.show(fp.READING_TEXT, "", 0.0, "touch")
        elif self.op == "enrol" and self.enrolment is not None:
            e = self.enrolment
            self.dialog.show(e.progress_label(), fp.READING_TEXT, e.fraction(), e.state)

    def on_stages(self):
        if self.op == "enrol" and self.enrolment is not None:
            self.enrolment.set_stages(self.client.stages())
            self.show_enrolment()

    def on_status(self, signal, result, done):
        if self.op == "enrol" and signal == "EnrollStatus":
            self.enrolment.status(result, done)
            self.show_enrolment()
            if done:
                self.stop()
                self.refresh()
            else:
                self.keep_waiting()
        elif self.op == "verify" and signal == "VerifyStatus" and self.dialog is not None:
            title, text, ok = fp.verify_view(result)
            if ok is None and not done:
                self.dialog.show(_("Touch the sensor"), text, 0.0, "touch")
                self.keep_waiting()
                return
            if ok is None:  # a retry as the last word: its instruction stays
                title, ok = _("Not recognized"), False
            state = "done" if ok else "failed"
            self.dialog.show(title, text, 1.0 if ok else 0.0, state)
            self.stop()

    # -- the test

    def test(self):
        if self.client is None or not self.fingers or self.op:
            return
        self.op = "verify"
        self.dialog = TouchDialog(_("Touch to test"), self.dialog_button, self.dialog_closed)
        self.dialog.show(_("Touch the sensor"), _("Touch the sensor."), 0.0, "touch")
        self.dialog.present(self.window)

        def started(ok, out):
            if ok:
                self.keep_waiting()
            else:
                self.failed(fp.GENERIC_TEXT)

        self.claim(lambda: self.client.call("VerifyStart", ("any",), started))

    # -- the end of either, and the dialog's button

    def keep_waiting(self):
        if self.idle:
            GLib.source_remove(self.idle)
        self.idle = GLib.timeout_add_seconds(fp.IDLE_SECONDS, self.timed_out)

    def timed_out(self):
        self.idle = 0
        if self.op == "enrol":
            self.enrolment.timed_out()
            self.show_enrolment()
        elif self.op == "verify" and self.dialog is not None:
            self.dialog.show(_("Not recognized"), fp.TIMEOUT_TEXT, 0.0, "timeout")
        self.stop()
        return False

    def failed(self, text):
        if self.op == "enrol" and self.enrolment is not None:
            self.enrolment.state = "failed"
            self.enrolment.text = text
            self.show_enrolment()
        elif self.dialog is not None:
            self.dialog.show(_("Couldn't check"), text, 0.0, "failed")
        self.stop()

    def stop(self):
        """End the enrolment or the test (fprintd wants Stop after its last
        status too), then give the reader back."""
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        op, self.op = self.op, None
        if op == "enrol":
            helper, self.helper = self.helper, None
            if helper is not None:
                helper.cancel()  # root stops and releases (after a last status too)
        elif op and self.claimed:
            self.client.call("VerifyStop", None, lambda _ok, _out: self.release())
        else:
            self.release()

    def dialog_button(self, role):
        if role == "again":
            kind = "enrol" if self.dialog.get_title() == _("Add a fingerprint") else "verify"
            self.dialog.force_close()
            (self.add if kind == "enrol" else self.test)()
        else:
            self.dialog.close()

    def dialog_closed(self):
        self.dialog = None
        if self.op:
            self.stop()
        self.refresh()

    # -- removing

    def remove(self, name):
        if self.client is None or self.op:
            return

        def removed(code, out):
            words = (out or "").split()
            if code != 0:
                if code == system.LOCK_WRONG or code == system.LOCK_WAIT:
                    self.pin = self.pin_at = None
                why = words[-1] if words[:1] == ["error"] else system.lock_answer(code, out)[1]
                inform(
                    self.window, _("Not removed"), _("The fingerprint was not removed (%s).") % why
                )
            elif "removed-all" in words:
                # the reader's database was refused: every fingerprint went
                inform(
                    self.window,
                    _("All fingerprints removed"),
                    _(
                        "The phone could no longer read its stored fingerprints, so all of "
                        "them were removed. Add them again."
                    ),
                )
            self.refresh()

        def go():
            if not self.pin:
                self.ask_pin(go)
                return
            self.run_delete(name, self.pin, removed)

        ask(
            self.window,
            _("Remove %s?") % fp.finger_label(name),
            _("The phone forgets this fingerprint. You can add it again."),
            _("Remove"),
            go,
            destructive=True,
        )

    def hidden(self):
        super().hidden()
        self.pin_at = self.pin = None  # the next visit asks again
        if self.dialog is not None:
            self.dialog.force_close()
        elif self.op:
            self.stop()

    def close(self):
        self.hidden()
