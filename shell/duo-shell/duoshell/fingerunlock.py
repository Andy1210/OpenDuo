"""The fingerprint side of the lock screen, as root (duo-lock-helper fingerprint).

fprintd (net.reactivated.Fprint, Debian's) drives the reader through
OpenDuo's libfprint driver (fingerprint/README.md). The helper claims the
reader for the user who runs the lock screen and keeps it claimed while the
lock is up: the trusted application stays loaded with the template database
in it, so a touch is read at once (no ~1 s open). duo-lock reads what
happens from the helper's stdout, one line each:

    ready               verifying: a touch is read now
    paused              not verifying (the screen is off); still claimed
    finger              a finger is on the sensor: being read
    retry KIND          the touch was not usable: again | short | center | remove
    no-match            not one of the user's fingerprints (counted)
    lockout SECONDS     too many in a row: verifying again after that
    match               the user's fingerprint: duo-lock unlocks (or sends resume)
    need-pin WHY        the PIN is needed first: restart | timeout | lockout (exit)
    unavailable WHY     no fingerprint unlock: no-pin | no-user | no-reader |
                        no-prints | busy | error (exit)

and sends `pause` / `resume`; the end of its stdin releases the reader. The
rules (a PIN set, the PIN after a restart and after 72 h, the lockouts) are
lockstore.py's; the state file is the helper's (FpState).

Adding and removing a fingerprint is root's too, after the PIN (Enrolment,
delete_finger: `duo-lock-helper fingerprint-enrol|fingerprint-delete`):
polkit gives the GUI user only fprintd's verify (fingerprint/README.md), so
no app of the user's can enrol a finger the lock screen would then accept.
Removing the PIN removes every print (delete_all), also without the reader.
"""

import os
import shutil
import subprocess
import sys

from . import lockstore as ls

FPRINT = "net.reactivated.Fprint"
FPRINT_MANAGER = "/net/reactivated/Fprint/Manager"
FPRINT_ERROR = FPRINT + ".Error."
NO_DEVICE = "no-device"

# The reader: the kernel's fpc1020_tee and the TA the stock import copies
# (Settings' fingerprint.reader_present): without them fprintd has no device
# and is not started for nothing.
SENSOR_DEV = "/dev/fpc1020"
TA_FILE = "/opt/duo2-fingerprint-ta/fpcrel.mdt"
# fprintd's prints, a directory per user: in the first of its unit's state
# directories, which systemd orders by name, so /var/lib/duo2-fingerprint
# (libfprint's drop-in adds it) before Debian's /var/lib/fprint; both are
# looked at. The TA's template database lives in the first too
# (fingerprint/fpc_tee.c; gatekeeper's two files and the TA's own
# ta-files/ there are no prints).
TA_STORE = "/var/lib/duo2-fingerprint"
FPRINT_STORES = (TA_STORE, "/var/lib/fprint")
NOT_USERS = ("ta-files",)
# The engine's mark of a delete that found the stored database refused and
# emptied it (fingerprint/fpc_tee.c fpc_tee_delete): every finger went, also
# those fprintd still keeps records of (they would never match).
TA_DB_RESET = "templates.db.reset"
TA_DB_FILES = (
    "templates.db",
    "templates.db.prev",
    "templates.db.refused",
    ".db.tmp",
    TA_DB_RESET,
)
GUI_USER_FILE = "/etc/duo2/gui-user"
# fprintd's finger names.
FINGERS = tuple(
    "%s-%s" % (hand, finger)
    for hand in ("left", "right")
    for finger in ("thumb", "index-finger", "middle-finger", "ring-finger", "little-finger")
)
CALL_TIMEOUT_MS = 10000
MAX_ERRORS = 5  # verify errors in a row before giving up
ERROR_RETRY_S = 1

# fprintd's VerifyStatus results that ask for another touch.
RETRY_KINDS = {
    "verify-retry-scan": "again",
    "verify-swipe-too-short": "short",
    "verify-finger-not-centered": "center",
    "verify-remove-and-retry": "remove",
}


def reader_present(exists=os.path.exists):
    return exists(SENSOR_DEV) and exists(TA_FILE)


def gui_user(path=GUI_USER_FILE):
    """The phone's GUI user (written at install), or None."""
    import pwd

    try:
        with open(path) as f:
            name = f.read().strip()
        pwd.getpwnam(name)
    except (OSError, KeyError, ValueError):
        return None
    return name


def error_name(err):
    """fprintd's error name without its prefix ("AlreadyInUse"), or "error"."""
    from gi.repository import Gio

    name = Gio.DBusError.get_remote_error(err) or ""
    if name.startswith(FPRINT_ERROR):
        return name[len(FPRINT_ERROR) :]
    return name.rsplit(".", 1)[-1] or "error"


def say(*words):
    """One line to duo-lock; 0 (the exit code of a helper that ends here)."""
    print(" ".join(str(w) for w in words), flush=True)
    return ls.OK


def device():
    """fprintd's default device as a Gio.DBusProxy (root on the system
    bus), or NO_DEVICE when there is no reader; raises GLib.Error."""
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    try:
        path = bus.call_sync(
            FPRINT,
            FPRINT_MANAGER,
            FPRINT + ".Manager",
            "GetDefaultDevice",
            None,
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            CALL_TIMEOUT_MS,
            None,
        ).unpack()[0]
    except GLib.Error as e:
        message = e.message or ""
        if "NoSuchDevice" in message or "ServiceUnknown" in message:
            return NO_DEVICE
        raise
    return Gio.DBusProxy.new_sync(
        bus, Gio.DBusProxyFlags.NONE, None, FPRINT, path, FPRINT + ".Device", None
    )


def call(dev, method, args=None, timeout_ms=CALL_TIMEOUT_MS):
    from gi.repository import Gio

    return dev.call_sync(method, args, Gio.DBusCallFlags.NONE, timeout_ms, None)


def enrolled(dev, user):
    from gi.repository import GLib

    try:
        return list(call(dev, "ListEnrolledFingers", GLib.Variant("(s)", (user,))).unpack()[0])
    except GLib.Error as e:
        if "NoEnrolledPrints" in (e.message or ""):
            return []
        raise


def user_dirs(stores=None):
    """[(user, directory)] of fprintd's per-user directories holding a file."""
    out = []
    for store in stores or FPRINT_STORES:
        try:
            names = sorted(os.listdir(store))
        except OSError:
            continue
        for n in names:
            d = os.path.join(store, n)
            if n in NOT_USERS or os.path.islink(d) or not os.path.isdir(d):
                continue
            if any(files for _root, _dirs, files in os.walk(d)):
                out.append((n, d))
    return out


def users_with_prints(stores=None):
    """The users fprintd keeps prints for."""
    return sorted(set(u for u, _d in user_dirs(stores)))


def stop_fprintd():
    """fprintd ends (its device and claims with it); D-Bus starts it again."""
    try:
        subprocess.run(
            ["systemctl", "stop", "fprintd.service"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def remove_ta_database(store=None):
    """The TA's template database files: an empty one is made at the next use."""
    store = store or TA_STORE
    for name in TA_DB_FILES:
        try:
            os.unlink(os.path.join(store, name))
        except FileNotFoundError:
            pass
        except OSError as e:
            print("fingerprints: %s not removed: %s" % (name, e), file=sys.stderr)
    try:
        fd = os.open(store, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def delete_through_fprintd(user, get_device=device):
    """USER's prints through fprintd, from the reader's database too. True
    when fprintd removed them all without an error."""
    from gi.repository import GLib

    try:
        dev = get_device()
        if dev == NO_DEVICE:
            return False
        if not enrolled(dev, user):
            return True
        call(dev, "Claim", GLib.Variant("(s)", (user,)))
        try:
            call(dev, "DeleteEnrolledFingers2", None, 60000)
        finally:
            call(dev, "Release")
        return not enrolled(dev, user)
    except GLib.Error as e:
        print("fingerprints of %s not removed by fprintd: %s" % (user, e.message), file=sys.stderr)
        return False


def delete_all(users, get_device=device):
    """Remove every fingerprint: of USERS (the GUI user, the caller) and of
    anyone else fprintd keeps prints for. Through fprintd when the reader is
    there; when it is not (a boot without the driver, no TA, no fprintd), or
    fprintd cannot remove them (the TA does not load, the reader is busy),
    root removes fprintd's records itself (FPRINT_STORES/<user>). Either
    way the TA's database files go too, fprintd stopped first (an empty
    database is made at the next use): no template stays on disk, not even
    one fprintd never recorded, and the PIN can always be removed. True when
    no print is left."""
    del users  # whoever has prints loses them; the GUI user's are among them
    have = users_with_prints()
    by_hand = bool(have) and not reader_present()
    if have and not by_hand:
        for user in have:
            if not delete_through_fprintd(user, get_device):
                by_hand = True
        # fprintd lists and removes only the prints it can load from its
        # first state directory: whatever else is left (a temporary file of
        # a write cut short, a print in the other store, one it cannot
        # read) goes by hand.
        if users_with_prints():
            by_hand = True
    ta_files = any(os.path.lexists(os.path.join(TA_STORE, n)) for n in TA_DB_FILES)
    if by_hand or ta_files:
        stop_fprintd()
        if by_hand:
            for _user, d in user_dirs():
                shutil.rmtree(d, ignore_errors=True)
        remove_ta_database()
    return not users_with_prints()


def delete_finger(user, finger, get_device=device):
    """USER's print of FINGER through fprintd (and the reader's database):
    "" when removed, "all" when every print went (the TA refused the stored
    database: the engine emptied it, so fprintd's other records would never
    match and are removed too), else fprintd's error name."""
    from gi.repository import GLib

    if finger not in FINGERS:
        return "InvalidFingername"
    # a mark left by an earlier delete is not this one's (one that cannot be
    # removed tells nothing: then no other print is touched)
    mark = os.path.join(TA_STORE, TA_DB_RESET)
    try:
        os.unlink(mark)
    except FileNotFoundError:
        pass
    except OSError as e:
        print("fingerprints: %s not removed: %s" % (TA_DB_RESET, e), file=sys.stderr)
        mark = None
    try:
        dev = get_device()
        if dev == NO_DEVICE:
            return "NoSuchDevice"
        call(dev, "Claim", GLib.Variant("(s)", (user,)))
        try:
            call(dev, "DeleteEnrolledFinger", GLib.Variant("(s)", (finger,)), 60000)
        finally:
            try:
                call(dev, "Release")
            except GLib.Error as e:
                print("fingerprint release: %s" % e.message, file=sys.stderr)
    except GLib.Error as e:
        print("fingerprint not removed: %s" % e.message, file=sys.stderr)
        return error_name(e)
    if mark and os.path.lexists(mark):
        print("fingerprints: the stored database was refused: every print goes", file=sys.stderr)
        delete_all([user], get_device)
        return "all"
    return ""


class Enrolment:
    """`duo-lock-helper fingerprint-enrol FINGER`, after the PIN: root claims
    the reader for USER and enrols FINGER; on stdout, one line each:

        stages N                 the most touches fprintd counts
        finger                   a finger is on the sensor: being read
        status RESULT done|more  fprintd's EnrollStatus
        error NAME               it could not start or go on (fprintd's name)

    `cancel` on stdin (or its end) stops it; it ends after the last status,
    the reader released."""

    def __init__(self, user, finger, get_device=device):
        self.user = user
        self.finger = finger
        self.get_device = get_device
        self.dev = None
        self.loop = None
        self.enrolling = False
        self.gone = False
        self.buf = b""

    def run(self):
        from gi.repository import GLib

        if self.finger not in FINGERS:
            return say("error", "InvalidFingername")
        try:
            self.dev = self.get_device()
            if self.dev == NO_DEVICE:
                return say("error", "NoSuchDevice")
            call(self.dev, "Claim", GLib.Variant("(s)", (self.user,)))
        except GLib.Error as e:
            print("fingerprint: %s" % e.message, file=sys.stderr)
            return say("error", error_name(e))
        self.loop = GLib.MainLoop()
        self.dev.connect("g-signal", self.on_signal)
        self.dev.connect("g-properties-changed", self.on_properties)
        self.dev.connect("notify::g-name-owner", self.on_owner)
        GLib.io_add_watch(
            sys.stdin.fileno(),
            GLib.PRIORITY_DEFAULT,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self.on_stdin,
        )
        GLib.idle_add(self.start)
        try:
            self.loop.run()
        finally:
            if not self.gone:
                self.stop()
                try:
                    call(self.dev, "Release")
                except GLib.Error as e:
                    print("fingerprint release: %s" % e.message, file=sys.stderr)
        return ls.OK

    def stages(self):
        v = self.dev.get_cached_property("num-enroll-stages")
        return v.unpack() if v is not None else 0

    def start(self):
        from gi.repository import GLib

        say("stages", self.stages())
        try:
            call(self.dev, "EnrollStart", GLib.Variant("(s)", (self.finger,)))
        except GLib.Error as e:
            print("fingerprint: EnrollStart: %s" % e.message, file=sys.stderr)
            say("error", error_name(e))
            self.loop.quit()
            return False
        self.enrolling = True
        return False

    def stop(self):
        from gi.repository import GLib

        if not self.enrolling:
            return
        self.enrolling = False
        try:
            call(self.dev, "EnrollStop")
        except GLib.Error as e:
            print("fingerprint: EnrollStop: %s" % e.message, file=sys.stderr)

    def on_signal(self, _proxy, _sender, name, params):
        if name != "EnrollStatus" or not self.enrolling:
            return
        result, done = params.unpack()
        say("status", result, "done" if done else "more")
        if done:
            self.loop.quit()

    def on_properties(self, _proxy, changed, _invalidated):
        props = changed.unpack()
        if "num-enroll-stages" in props:
            say("stages", props["num-enroll-stages"])
        if props.get("finger-present") and self.enrolling:
            say("finger")

    def on_owner(self, proxy, _pspec):
        if proxy.get_name_owner() is None:
            self.gone = True  # fprintd ended: nothing is claimed any more
            say("error", "disconnected")
            self.loop.quit()

    def on_stdin(self, fd, _condition):
        try:
            data = os.read(fd, 4096)
        except OSError:
            data = b""
        if not data:
            self.loop.quit()
            return False
        self.buf += data
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if line.strip() == b"cancel":
                self.loop.quit()
                return False
        if len(self.buf) > 4096:
            self.buf = b""
        return True


class Session:
    """One lock screen's fingerprint unlock: the claim, the verify loop, the
    rules. `state` is the helper's FpState (a context manager with .state
    and .save()), `clock` its boottime, `has_pin` whether a PIN is set."""

    def __init__(self, user, state, clock, has_pin, get_device=device):
        self.user = user
        self.state = state
        self.clock = clock
        self.has_pin = has_pin
        self.get_device = get_device
        self.dev = None
        self.loop = None
        self.code = ls.OK
        self.verifying = False
        self.paused = False
        self.matched = False
        self.lockout = None  # the GLib source that ends a lockout
        self.errors = 0
        self.gone = False
        self.buf = b""

    def run(self):
        from gi.repository import GLib

        try:
            self.dev = self.get_device()
            if self.dev == NO_DEVICE:
                return say("unavailable", "no-reader")
            if not enrolled(self.dev, self.user):
                return say("unavailable", "no-prints")
            call(self.dev, "Claim", GLib.Variant("(s)", (self.user,)))
        except GLib.Error as e:
            busy = "AlreadyInUse" in (e.message or "")
            print("fingerprint: %s" % e.message, file=sys.stderr)
            return say("unavailable", "busy" if busy else "error")
        self.loop = GLib.MainLoop()
        self.dev.connect("g-signal", self.on_signal)
        self.dev.connect("g-properties-changed", self.on_properties)
        self.dev.connect("notify::g-name-owner", self.on_owner)
        GLib.io_add_watch(
            sys.stdin.fileno(),
            GLib.PRIORITY_DEFAULT,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self.on_stdin,
        )
        GLib.idle_add(self.start)
        try:
            self.loop.run()
        finally:
            if not self.gone:
                self.stop_verify()
                try:
                    call(self.dev, "Release")
                except GLib.Error as e:
                    print("fingerprint release: %s" % e.message, file=sys.stderr)
        return self.code

    def quit(self, code=ls.OK):
        self.code = code
        if self.loop is not None:
            self.loop.quit()

    # -- verifying --------------------------------------------------------------------

    def start(self):
        """Verify, unless paused, locked out or the PIN is needed first."""
        from gi.repository import GLib

        if self.verifying or self.paused or self.lockout is not None:
            return False
        if not self.has_pin():
            say("unavailable", "no-pin")
            self.quit()
            return False
        with self.state() as fs:
            now = self.clock()
            why = ls.fp_need_pin(fs.state, now)
            wait = ls.fp_wait(fs.state, now)
        if why:
            say("need-pin", why)
            self.quit()
            return False
        if wait:
            self.lock_out(wait)
            return False
        try:
            call(self.dev, "VerifyStart", GLib.Variant("(s)", ("any",)))
        except GLib.Error as e:
            return self.error(e.message)
        self.verifying = True
        self.matched = False
        say("ready")
        return False

    def stop_verify(self):
        from gi.repository import GLib

        if not self.verifying:
            return
        self.verifying = False
        try:
            call(self.dev, "VerifyStop")
        except GLib.Error as e:
            print("fingerprint: VerifyStop: %s" % e.message, file=sys.stderr)

    def lock_out(self, seconds):
        from gi.repository import GLib

        say("lockout", seconds)
        self.lockout = GLib.timeout_add_seconds(seconds, self.lockout_over)

    def lockout_over(self):
        self.lockout = None
        self.start()
        return False

    def error(self, message):
        from gi.repository import GLib

        print("fingerprint: %s" % message, file=sys.stderr)
        self.stop_verify()
        self.errors += 1
        if self.errors >= MAX_ERRORS:
            say("unavailable", "error")
            self.quit()
        else:
            GLib.timeout_add_seconds(ERROR_RETRY_S, self.start)
        return False

    # -- fprintd ----------------------------------------------------------------------

    def on_signal(self, _proxy, _sender, name, params):
        if name != "VerifyStatus" or not self.verifying:
            return
        result, done = params.unpack()
        if result in RETRY_KINDS and not done:
            say("retry", RETRY_KINDS[result])
            return
        if result == "verify-match":
            self.errors = 0
            with self.state() as fs:
                why = ls.fp_need_pin(fs.state, self.clock())
                if not why:
                    fs.state = ls.fp_matched(fs.state)
                    fs.save()
            if why:
                say("need-pin", why)
            else:
                self.matched = True
                say("match")  # first: duo-lock unlocks (or sends resume) at once
            # fprintd answers VerifyStop once the driver has stored the
            # template update the touch may have made
            self.stop_verify()
            if why:
                self.quit()
            return
        if result == "verify-no-match":
            self.errors = 0
            self.stop_verify()
            with self.state() as fs:
                fs.state, follow = ls.fp_failed(fs.state, self.clock())
                fs.save()
            say("no-match")
            if follow and follow[0] == "need-pin":
                say(*follow)
                self.quit()
            elif follow:
                self.lock_out(follow[1])
            else:
                self.start()
            return
        if result == "verify-disconnected":
            self.stop_verify()
            say("unavailable", "error")
            self.quit()
            return
        if done:
            self.error(result)

    def on_owner(self, proxy, _pspec):
        """fprintd ended (or restarted) while the lock was up: the claim and
        the verify went with it. duo-lock starts the helper again at the
        next screen-on; the PIN works meanwhile."""
        if proxy.get_name_owner() is None:
            print("fingerprint: fprintd went away", file=sys.stderr)
            self.gone = True
            self.verifying = False
            say("unavailable", "error")
            self.quit()

    def on_properties(self, _proxy, changed, _invalidated):
        if not self.verifying:
            return
        present = changed.unpack().get("finger-present")
        if present:
            say("finger")

    # -- duo-lock ---------------------------------------------------------------------

    def on_stdin(self, fd, _condition):
        try:
            data = os.read(fd, 4096)
        except OSError:
            data = b""
        if not data:
            self.quit()
            return False
        self.buf += data
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            self.command(line.decode("utf-8", "replace").strip())
        if len(self.buf) > 4096:
            self.buf = b""
        return True

    def command(self, line):
        if line == "pause":
            self.paused = True
            self.stop_verify()
            say("paused")
        elif line == "resume":
            self.paused = False
            self.start()
