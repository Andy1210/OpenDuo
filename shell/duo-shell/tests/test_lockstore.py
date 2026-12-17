import importlib.machinery
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

try:
    from gi.repository import GLib
except ImportError:  # no PyGObject: the tests that call fprintd's stand-in skip
    GLib = None

from duoshell import lockpad  # noqa: E402
from duoshell import lockstore as ls


class Policy(unittest.TestCase):
    def test_parse_and_format(self):
        self.assertEqual(ls.parse_policy(""), ls.DEFAULT_POLICY)
        p = ls.parse_policy("pin = yes\nlock_on_blank = on\nlock_on_close = off\nbad = 1\n")
        self.assertEqual(p, {"pin": "yes", "lock_on_blank": "on", "lock_on_close": "off"})
        self.assertEqual(ls.parse_policy(ls.format_policy(p)), p)
        self.assertEqual(
            ls.parse_policy("pin = sure\nlock_on_close = maybe")["lock_on_close"], "on"
        )

    def test_rules(self):
        self.assertFalse(ls.lock_on_blank({"pin": "no", "lock_on_blank": "on"}))
        self.assertTrue(ls.lock_on_blank({"pin": "yes", "lock_on_blank": "on"}))
        self.assertTrue(ls.lock_on_close({}))
        self.assertTrue(ls.weakens("lock_on_close", "off", {"lock_on_close": "on"}))
        self.assertFalse(ls.weakens("lock_on_close", "on", {"lock_on_close": "off"}))
        self.assertFalse(ls.weakens("pin", "off", {"pin": "yes"}))

    def test_back_off(self):
        self.assertEqual(
            [ls.wait_after(n) for n in range(1, 10)], [0, 0, 0, 0, 30, 60, 120, 240, 480]
        )
        self.assertEqual(ls.wait_after(40), ls.MAX_WAIT_S)
        self.assertEqual(ls.parse_tries(ls.format_tries(7, 123.5)), (7, 123.5))
        self.assertEqual(ls.parse_tries("garbage\nfailures x"), (0, 0.0))


class Fingerprint(unittest.TestCase):
    """Android's rules for fingerprint unlock."""

    def test_state_text(self):
        self.assertEqual(ls.fp_parse_state(""), {"strong": None, "failures": 0, "until": 0.0})
        st = {"strong": 12.5, "failures": 3, "until": 40.0}
        self.assertEqual(ls.fp_parse_state(ls.fp_format_state(st)), st)
        self.assertEqual(ls.fp_parse_state("failures x\nstrong -4\n")["strong"], 0.0)

    def test_pin_after_restart_and_after_72_hours(self):
        st = ls.fp_parse_state("")
        self.assertEqual(ls.fp_need_pin(st, 100), "restart")
        st = ls.fp_strong(st, 100)
        self.assertIsNone(ls.fp_need_pin(st, 100))
        self.assertIsNone(ls.fp_need_pin(st, 100 + 72 * 3600 - 1))
        self.assertEqual(ls.fp_need_pin(st, 100 + 72 * 3600), "timeout")
        self.assertIsNone(ls.fp_need_pin(ls.fp_strong(st, 100 + 72 * 3600), 100 + 72 * 3600))
        # a clock before the PIN (another boot's state): the PIN
        self.assertEqual(ls.fp_need_pin(st, 50), "restart")

    def test_five_failures_lock_out_twenty_need_the_pin(self):
        st, now = ls.fp_strong(ls.fp_parse_state(""), 0), 10.0
        for i in range(1, 5):
            st, follow = ls.fp_failed(st, now)
            self.assertIsNone(follow, i)
        st, follow = ls.fp_failed(st, now)
        self.assertEqual(follow, ("lockout", 30))
        self.assertEqual(ls.fp_wait(st, now), 30)
        self.assertEqual(ls.fp_wait(st, now + 29.5), 1)
        self.assertEqual(ls.fp_wait(st, now + 30), 0)
        for i in range(6, 20):
            st, follow = ls.fp_failed(st, now + 100 * i)
            self.assertEqual(follow, ("lockout", 30) if i % 5 == 0 else None, i)
        st, follow = ls.fp_failed(st, now + 3000)
        self.assertEqual(follow, ("need-pin", "lockout"))
        self.assertEqual(ls.fp_need_pin(st, now + 3000), "lockout")
        self.assertEqual(ls.fp_wait(st, now + 3000), 0)
        st = ls.fp_strong(st, now + 3001)
        self.assertIsNone(ls.fp_need_pin(st, now + 3001))
        self.assertEqual(st["failures"], 0)

    def test_a_match_starts_the_count_again(self):
        st = ls.fp_strong(ls.fp_parse_state(""), 0)
        for _ in range(4):
            st, _follow = ls.fp_failed(st, 1)
        st = ls.fp_matched(st)
        self.assertEqual(ls.fp_failed(st, 2)[1], None)
        self.assertEqual(st["strong"], 0)  # a fingerprint is not the PIN


def load_helper(store):
    path = os.path.join(HERE, "..", "duo-lock-helper")
    loader = importlib.machinery.SourceFileLoader("duo_lock_helper", path)
    spec = importlib.util.spec_from_loader("duo_lock_helper", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.ls.STORE = store
    module.ls.PIN_FILE = os.path.join(store, "pin")
    module.ls.POLICY_FILE = os.path.join(store, "policy")
    module.ls.TRIES_FILE = os.path.join(store, "tries")
    module.ls.FP_DIR = os.path.join(store, "run")
    module.ls.FP_STATE_FILE = os.path.join(store, "run", "fingerprint")
    module.lockpad.ROUNDS = 1000
    return module


class Helper(unittest.TestCase):
    """The helper against a store in a temporary directory."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = os.path.join(self.dir.name, "duo2-lock")
        self.h = load_helper(self.store)
        self._hash = lockpad.hash_pin
        self.h.lockpad.hash_pin = lambda pin, salt=None, rounds=1000: self._hash(pin, salt, rounds)
        # no fprintd here: removing the PIN finds no fingerprint to remove
        self._delete_all = self.h.fingerunlock.delete_all
        self.h.fingerunlock.delete_all = lambda users: True

    def tearDown(self):
        self.h.lockpad.hash_pin = self._hash
        self.h.fingerunlock.delete_all = self._delete_all
        self.dir.cleanup()

    def run_helper(self, args, stdin=""):
        with (
            mock.patch("sys.stdin", io.StringIO(stdin)),
            mock.patch("sys.stdout", io.StringIO()) as out,
        ):
            code = self.h.main(args)
        return code, out.getvalue()

    def test_write_does_not_follow_a_planted_link(self):
        """migrate writes as root into a user's directory: a link left at the
        temporary name must not carry the write elsewhere."""
        target = os.path.join(self.dir.name, "victim")
        with open(target, "w") as f:
            f.write("untouched")
        path = os.path.join(self.dir.name, "lock.conf")
        os.symlink(target, path + ".new")
        self.h.write(path, "pin=x\n", 0o600)
        with open(target) as f:
            self.assertEqual(f.read(), "untouched")
        with open(path) as f:
            self.assertEqual(f.read(), "pin=x\n")

    def test_no_pin_then_set_verify_clear(self):
        self.assertEqual(self.run_helper(["verify"], "1234\n")[0], ls.NO_PIN)
        self.assertEqual(self.run_helper(["set"], "\n12\n")[0], ls.INVALID)
        self.assertEqual(self.run_helper(["set"], "\n2468\n")[0], ls.OK)
        self.assertEqual(os.stat(os.path.join(self.store, "pin")).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.join(self.store, "policy")).st_mode & 0o777, 0o644)
        self.assertEqual(ls.read_policy(os.path.join(self.store, "policy"))["pin"], "yes")
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "1111\n")[0], ls.WRONG)
        # Changing or removing it needs the current one.
        self.assertEqual(self.run_helper(["set"], "1111\n1357\n")[0], ls.WRONG)
        self.assertEqual(self.run_helper(["clear"], "1111\n")[0], ls.WRONG)
        self.assertEqual(self.run_helper(["set"], "2468\n1357\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "1357\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["policy", "lock_on_blank", "on"])[0], ls.OK)
        self.assertEqual(self.run_helper(["clear"], "1357\n")[0], ls.OK)
        policy = ls.read_policy(os.path.join(self.store, "policy"))
        self.assertEqual((policy["pin"], policy["lock_on_blank"]), ("no", "off"))
        self.assertFalse(os.path.exists(os.path.join(self.store, "pin")))

    def fp_state(self):
        with open(os.path.join(self.store, "run", "fingerprint")) as f:
            return ls.fp_parse_state(f.read())

    def test_the_pin_lets_fingerprints_unlock(self):
        self.run_helper(["set"], "\n2468\n")
        self.assertIsNotNone(self.fp_state()["strong"])
        with open(os.path.join(self.store, "run", "fingerprint"), "w") as f:
            f.write(ls.fp_format_state({"strong": None, "failures": 20, "until": 0}))
        self.assertEqual(self.run_helper(["verify"], "1111\n")[0], ls.WRONG)
        self.assertIsNone(self.fp_state()["strong"])
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        st = self.fp_state()
        self.assertIsNotNone(st["strong"])
        self.assertEqual(st["failures"], 0)

    def test_fingerprint_needs_a_pin(self):
        with mock.patch.dict(os.environ, {"SUDO_UID": str(os.getuid() or 1000)}):
            code, out = self.run_helper(["fingerprint"])
            self.assertEqual((code, out), (ls.OK, "unavailable no-pin\n"))
            self.run_helper(["set"], "\n2468\n")
            os.unlink(os.path.join(self.store, "run", "fingerprint"))  # a restart
            code, out = self.run_helper(["fingerprint"])
            self.assertEqual(out, "need-pin restart\n")

    def test_clearing_the_pin_removes_the_fingerprints(self):
        self.run_helper(["set"], "\n2468\n")
        removed = []
        with (
            mock.patch.dict(os.environ, {"SUDO_UID": str(os.getuid() or 1000)}),
            mock.patch.object(self.h.fingerunlock, "delete_all", lambda u: removed.append(u)),
            mock.patch.object(self.h.fingerunlock, "gui_user", lambda: "duo"),
        ):
            # removal failed: the PIN stays
            code, out = self.run_helper(["clear"], "2468\n")
            self.assertEqual(code, self.h.REFUSED)
            self.assertIn("could not be removed", out)
            self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        with (
            mock.patch.dict(os.environ, {"SUDO_UID": str(os.getuid() or 1000)}),
            mock.patch.object(self.h.fingerunlock, "delete_all", lambda u: True),
        ):
            self.assertEqual(self.run_helper(["clear"], "1111\n")[0], ls.WRONG)
            self.assertEqual(self.run_helper(["clear"], "2468\n")[0], ls.OK)
        self.assertEqual(len(removed), 1)
        # the GUI user's prints, whoever asks
        self.assertEqual(removed[0][0], "duo")
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.NO_PIN)

    def test_the_first_pin_removes_prints_from_before(self):
        """Prints that exist without a PIN (an older version's clear, a
        rollback) must not unlock with the next PIN: setting the first one
        removes them, or sets none."""
        asked = []
        answer = [False]
        with mock.patch.object(
            self.h.fingerunlock, "delete_all", lambda u: asked.append(u) or answer[0]
        ):
            code, out = self.run_helper(["set"], "\n2468\n")
            self.assertEqual(code, self.h.REFUSED)
            self.assertIn("could not be removed", out)
            self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.NO_PIN)
            answer[0] = True
            self.assertEqual(self.run_helper(["set"], "\n2468\n")[0], ls.OK)
            self.assertEqual(len(asked), 2)
            # changing it later does not touch them
            self.assertEqual(self.run_helper(["set"], "2468\n1357\n")[0], ls.OK)
            self.assertEqual(len(asked), 2)

    def test_adding_or_removing_a_fingerprint_needs_the_pin(self):
        started, deleted = [], []

        class Enrolment:
            def __init__(self, user, finger):
                started.append((user, finger))

            def run(self):
                return ls.OK

        def delete_finger(user, finger):
            deleted.append((user, finger))
            return "" if finger == "right-thumb" else "NoEnrolledPrints"

        with (
            mock.patch.dict(os.environ, {"SUDO_UID": str(os.getuid() or 1000)}),
            mock.patch.object(self.h.fingerunlock, "Enrolment", Enrolment),
            mock.patch.object(self.h.fingerunlock, "delete_finger", delete_finger),
        ):
            # no PIN: none is added or removed
            code, out = self.run_helper(["fingerprint-enrol", "right-thumb"], "2468\n")
            self.assertEqual((code, out), (ls.NO_PIN, "set a PIN first\n"))
            code, _out = self.run_helper(["fingerprint-delete", "right-thumb"], "\n")
            self.assertEqual(code, ls.NO_PIN)
            self.run_helper(["set"], "\n2468\n")
            # a wrong PIN, and the back-off counts it
            self.assertEqual(
                self.run_helper(["fingerprint-enrol", "right-thumb"], "1111\n")[0], ls.WRONG
            )
            self.assertEqual(
                self.run_helper(["fingerprint-delete", "right-thumb"], "1111\n")[0], ls.WRONG
            )
            self.assertEqual((started, deleted), ([], []))
            for _i in range(3):
                self.run_helper(["verify"], "0000\n")
            self.assertEqual(
                self.run_helper(["fingerprint-enrol", "right-thumb"], "2468\n")[0], ls.WAIT
            )
            self.assertEqual(started, [])
            os.unlink(ls.TRIES_FILE)  # the back-off over
            # a finger fprintd does not know: nothing is run
            self.assertEqual(
                self.run_helper(["fingerprint-enrol", "../x"], "2468\n")[0], ls.INVALID
            )
            # the right PIN: root enrols / removes for the caller
            self.assertEqual(
                self.run_helper(["fingerprint-enrol", "right-thumb"], "2468\n")[0], ls.OK
            )
            self.assertEqual(len(started), 1)
            self.assertEqual(started[0][1], "right-thumb")
            self.assertEqual(
                self.run_helper(["fingerprint-delete", "right-thumb"], "2468\n")[0], ls.OK
            )
            code, out = self.run_helper(["fingerprint-delete", "left-thumb"], "2468\n")
            self.assertEqual((code, out), (self.h.REFUSED, "error NoEnrolledPrints\n"))
            self.assertEqual([f for _u, f in deleted], ["right-thumb", "left-thumb"])

    def test_back_off_is_the_helpers(self):
        self.run_helper(["set"], "\n2468\n")
        for _ in range(4):
            self.assertEqual(self.run_helper(["verify"], "0000\n")[0], ls.WRONG)
        code, out = self.run_helper(["verify"], "0000\n")
        self.assertEqual((code, out.split()[0]), (ls.WAIT, "wait"))
        # While waiting even the right PIN is not taken.
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.WAIT)

    def test_weakening_a_rule_needs_the_pin(self):
        self.assertEqual(self.run_helper(["policy", "lock_on_blank", "on"])[0], ls.INVALID)
        # No PIN: lock_on_close goes off freely.
        self.assertEqual(self.run_helper(["policy", "lock_on_close", "off"])[0], ls.OK)
        self.assertEqual(self.run_helper(["policy", "lock_on_close", "on"])[0], ls.OK)
        self.run_helper(["set"], "\n2468\n")
        self.assertEqual(self.run_helper(["policy", "lock_on_close", "off"], "1111\n")[0], ls.WRONG)
        self.assertEqual(self.run_helper(["policy", "lock_on_close", "off"], "2468\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["policy", "lock_on_close", "on"])[0], ls.OK)

    def test_migrate_only_takes_a_users_lock_conf(self):
        home = os.path.join(self.dir.name, "home", ".config", "duo-shell")
        os.makedirs(home)
        conf = os.path.join(home, "lock.conf")
        with open(conf, "w") as f:
            f.write("pin = %s\nlock_on_close = off\n" % self._hash("9753", None, 1000))
        if os.getuid() == 0:
            self.skipTest("run as a user (migrate refuses root's files)")
        self.assertEqual(self.run_helper(["migrate", "/etc/passwd"])[0], ls.INVALID)
        self.assertEqual(self.run_helper(["migrate", conf])[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "9753\n")[0], ls.OK)
        with open(conf) as f:
            self.assertNotIn("pin", f.read())
        self.assertEqual(ls.read_policy(os.path.join(self.store, "policy"))["lock_on_close"], "off")


class HomeEncrypted(Helper):
    """The helper with the home encrypted (homecrypt/): the key file checks
    the PIN, the recovery key works as the current PIN, the PIN cannot be
    removed, a PIN change re-wraps the key (duohomecrypt against the same
    temporary store)."""

    def setUp(self):
        super().setUp()
        h = self.h
        if h.lockside is None:
            self.skipTest("homecrypt/ is not next to duo-shell")
        self.paths = h.hs.Paths(
            store=self.store, run=os.path.join(self.dir.name, "run"), de=self.dir.name
        )
        os.makedirs(self.paths.run)
        self._saved = (h.hs.PATHS, h.hk.KDF, h.lockside.check_user_home, h.lockside.subprocess.call)
        h.hs.PATHS = self.paths
        h.hk.KDF = {"n": 1 << 12, "r": 8, "p": 1}
        h.lockside.check_user_home = lambda user, home: None
        self.started = []
        h.lockside.subprocess.call = lambda argv, **_kw: self.started.append(argv) or 0
        self.env = mock.patch.dict(os.environ, {"SUDO_UID": str(os.getuid())})
        self.env.start()
        self.supported = mock.patch(
            "duohomecrypt.fscrypt.fs_supports_encryption", lambda *a, **k: True
        )
        self.supported.start()

    def tearDown(self):
        h = self.h
        if h.lockside is not None:
            h.hs.PATHS, h.hk.KDF, h.lockside.check_user_home, h.lockside.subprocess.call = (
                self._saved
            )
            self.env.stop()
            self.supported.stop()
        super().tearDown()

    def pin_file(self):
        with open(os.path.join(self.store, "pin")) as f:
            return f.read().strip()

    def enable(self):
        self.assertEqual(self.run_helper(["set"], "\n2468\n")[0], ls.OK)
        code, out = self.run_helper(["home", "enable", "recovery"], "2468\n")
        self.assertEqual(code, ls.OK, out)
        self.assertTrue(out.startswith("recovery "))
        return out.split()[1]

    def test_enable_and_the_pin(self):
        self.assertEqual(self.run_helper(["home", "enable", "recovery"], "2468\n")[0], ls.NO_PIN)
        recovery = self.enable()
        self.assertEqual(self.pin_file(), "homekey")  # no second copy of the PIN
        self.assertEqual(self.h.hs.state()["state"], "encrypt-pending")
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "2469\n")[0], ls.WRONG)
        self.assertEqual(self.run_helper(["verify"], recovery + "\n")[0], ls.OK)
        # once only
        self.assertEqual(self.run_helper(["home", "enable", "norecovery"], "2468\n")[0], 6)
        # the PIN stays while the home is encrypted
        self.assertEqual(self.run_helper(["clear"], "2468\n")[0], self.h.ENCRYPTED)
        self.assertTrue(os.path.exists(os.path.join(self.store, "pin")))

    def test_forgotten_pin_and_the_recovery_key(self):
        recovery = self.enable()
        # the recovery key as the current PIN: a new PIN, the same key
        self.assertEqual(self.run_helper(["set"], "%s\n1357\n" % recovery)[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "1357\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.WRONG)
        self.assertEqual(self.pin_file(), "homekey")
        # a new recovery key: the old one stops working
        code, out = self.run_helper(["home", "recovery-key"], "1357\n")
        self.assertEqual(code, ls.OK)
        self.assertEqual(self.run_helper(["verify"], recovery + "\n")[0], ls.WRONG)
        self.assertEqual(self.run_helper(["verify"], out.split()[1] + "\n")[0], ls.OK)

    def test_disable_and_cancel(self):
        self.enable()
        # not encrypted yet (waits for the start): only cancel
        self.assertEqual(self.run_helper(["home", "disable"], "2468\n")[0], 6)
        s = self.h.hs.state()
        s["state"] = "encrypted"
        self.h.hs.save_state(s)
        os.unlink(self.paths.pending)
        self.assertEqual(self.run_helper(["home", "disable"], "1111\n")[0], ls.WRONG)
        self.assertEqual(self.run_helper(["home", "disable"], "2468\n")[0], ls.OK)
        self.assertEqual(self.h.hs.state()["state"], "decrypt-pending")
        self.assertTrue(self.pin_file().startswith("pbkdf2-sha256$"))  # for after it
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["home", "cancel"], "2468\n")[0], ls.OK)
        self.assertEqual(self.h.hs.state()["state"], "encrypted")
        self.assertEqual(self.pin_file(), "homekey")

    def test_cancel_before_the_start_keeps_the_pin(self):
        recovery = self.enable()
        # the pin file gets the PIN's hash back: the recovery key is not enough
        self.assertEqual(self.run_helper(["home", "cancel"], recovery + "\n")[0], ls.INVALID)
        self.assertEqual(self.run_helper(["home", "cancel"], "2468\n")[0], ls.OK)
        self.assertEqual(self.h.hs.state()["state"], "plain")
        self.assertTrue(self.pin_file().startswith("pbkdf2-sha256$"))
        self.assertFalse(os.path.exists(self.paths.key_file))
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], recovery + "\n")[0], ls.WRONG)

    def test_a_failed_try_keeps_the_pin_working(self):
        """The boot job's encryption failed: plain again, the key file stays
        and still checks the PIN (the pin file says only "homekey")."""
        self.enable()
        os.unlink(self.paths.pending)
        s = self.h.hs.state()
        s.update(state="plain", detail="Not encrypted: not enough free space")
        self.h.hs.save_state(s)
        self.assertEqual(self.pin_file(), "homekey")
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "1111\n")[0], ls.WRONG)
        # a new PIN works the same way
        self.assertEqual(self.run_helper(["set"], "2468\n1357\n")[0], ls.OK)
        self.assertEqual(self.run_helper(["verify"], "1357\n")[0], ls.OK)
        # a new try replaces the key file
        code, _out = self.run_helper(["home", "enable", "norecovery"], "1357\n")
        self.assertEqual(code, ls.OK)
        self.assertEqual(self.h.hs.state()["state"], "encrypt-pending")
        # or the PIN goes, and the key file with it
        s = self.h.hs.state()
        s["state"] = "plain"
        self.h.hs.save_state(s)
        self.assertEqual(self.run_helper(["clear"], "1357\n")[0], ls.OK)
        self.assertFalse(os.path.exists(self.paths.key_file))
        self.assertEqual(self.run_helper(["verify"], "1357\n")[0], ls.NO_PIN)

    def test_first_unlock(self):
        self.enable()
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertEqual(self.started, [])  # not locked: nothing to hand on
        self.h.hs.touch(self.paths.locked)
        self.assertEqual(self.run_helper(["verify"], "2468\n")[0], ls.OK)
        self.assertTrue(os.path.exists(self.paths.unlock_key))
        self.assertIn("duo2-home-settle.service", self.started[0])
        os.unlink(self.paths.unlock_key)
        self.assertEqual(self.run_helper(["verify"], "1111\n")[0], ls.WRONG)
        self.assertFalse(os.path.exists(self.paths.unlock_key))

    def test_status_and_usage(self):
        import json

        code, out = self.run_helper(["home", "status"])
        self.assertEqual((code, json.loads(out)["state"]), (ls.OK, "plain"))
        for argv in (["home"], ["home", "enable"], ["home", "enable", "yes"], ["home", "x"]):
            with mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(self.run_helper(argv)[0], ls.INVALID, argv)


class EntryVerify(unittest.TestCase):
    def test_entry_asks_the_helper(self):
        answers = [("wrong", 0), ("wait", 30), ("ok", 0)]
        entry = lockpad.Entry(None, verify=lambda pin: answers.pop(0))
        for k in "1234":
            entry.press(k, 0)
        self.assertIsNone(entry.press("ok", 0))
        self.assertEqual(entry.message, "wrong")
        for k in "1234":
            entry.press(k, 1)
        entry.press("ok", 1)
        self.assertEqual(entry.message, "wait")
        self.assertTrue(entry.waiting(10))
        for k in "1234":
            entry.press(k, 40)
        self.assertEqual(entry.press("ok", 40), "unlock")


class FingerprintRemoval(unittest.TestCase):
    """fingerunlock.delete_all: every print goes, by hand when fprintd cannot."""

    def setUp(self):
        from duoshell import fingerunlock

        self.fu = fingerunlock
        self.dir = tempfile.TemporaryDirectory()
        # fprintd's records in both stores (the phone's is the TA's
        # directory: systemd orders the unit's state directories by name)
        self.fprint = os.path.join(self.dir.name, "fprint")
        self.ta = os.path.join(self.dir.name, "duo2-fingerprint")
        for store, user, finger in (
            (self.ta, "duo", "6"),
            (self.ta, "duo", "7"),
            (self.fprint, "other", "1"),
        ):
            os.makedirs(os.path.join(store, user, "fpc_duo2", "fpc1020"), exist_ok=True)
            with open(os.path.join(store, user, "fpc_duo2", "fpc1020", finger), "w") as f:
                f.write("print")
        os.makedirs(os.path.join(self.fprint, "empty"))
        os.makedirs(os.path.join(self.ta, "ta-files"))
        with open(os.path.join(self.ta, "ta-files", "kept"), "w") as f:
            f.write("the TA's own")
        for name in self.fu.TA_DB_FILES + ("gatekeeper.handle", "gatekeeper.secret"):
            with open(os.path.join(self.ta, name), "w") as f:
                f.write("x")
        self.stopped = []
        self.patches = [
            mock.patch.object(self.fu, "FPRINT_STORES", (self.ta, self.fprint)),
            mock.patch.object(self.fu, "TA_STORE", self.ta),
            mock.patch.object(self.fu, "stop_fprintd", lambda: self.stopped.append(1)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    def left(self):
        return sorted(os.listdir(self.ta)), self.fu.users_with_prints()

    def test_no_reader_removes_the_files(self):
        self.assertEqual(self.fu.users_with_prints(), ["duo", "other"])
        with mock.patch.object(self.fu, "reader_present", lambda: False):
            self.assertTrue(self.fu.delete_all(["duo", None]))
        self.assertEqual(self.left(), (["gatekeeper.handle", "gatekeeper.secret", "ta-files"], []))
        self.assertEqual(self.stopped, [1])

    def test_fprintd_failing_removes_the_files(self):
        with (
            mock.patch.object(self.fu, "reader_present", lambda: True),
            mock.patch.object(self.fu, "delete_through_fprintd", lambda u, d: False),
        ):
            self.assertTrue(self.fu.delete_all(["duo"]))
        self.assertEqual(self.left(), (["gatekeeper.handle", "gatekeeper.secret", "ta-files"], []))

    def fprintd(self, asked):
        """delete_through_fprintd as fprintd does it: it lists and removes
        only the prints it can load, one-hex-digit files of its own device in
        its FIRST state directory (the TA's); True when it lists none after."""

        def through(user, _dev):
            asked.append(user)
            mine = os.path.join(self.ta, user, "fpc_duo2", "fpc1020")
            names = os.listdir(mine) if os.path.isdir(mine) else []
            for n in names:
                if len(n) == 1 and n in "0123456789abcdef":
                    os.unlink(os.path.join(mine, n))
                    # and the directories it leaves empty, up to its store
                    d = mine
                    while d != self.ta and not os.listdir(d):
                        os.rmdir(d)
                        d = os.path.dirname(d)
            left = os.listdir(mine) if os.path.isdir(mine) else []
            return not any(len(n) == 1 for n in left)

        return through

    def test_through_fprintd_every_user(self):
        asked = []
        shutil.rmtree(os.path.join(self.fprint, "other"))
        os.makedirs(os.path.join(self.ta, "other", "fpc_duo2", "fpc1020"))
        with open(os.path.join(self.ta, "other", "fpc_duo2", "fpc1020", "1"), "w") as f:
            f.write("print")
        with (
            mock.patch.object(self.fu, "reader_present", lambda: True),
            mock.patch.object(self.fu, "delete_through_fprintd", self.fprintd(asked)),
        ):
            self.assertTrue(self.fu.delete_all(["duo", "nobody"]))
        self.assertEqual(asked, ["duo", "other"])
        # the TA's database files go too (no template fprintd never recorded)
        self.assertEqual(self.stopped, [1])
        self.assertEqual(self.left(), (["gatekeeper.handle", "gatekeeper.secret", "ta-files"], []))

    def test_what_fprintd_does_not_list_goes_by_hand(self):
        """A print fprintd cannot see (Debian's store, a temporary file of a
        write cut short) would keep the PIN for ever: root removes it."""
        asked = []
        tmp = os.path.join(self.ta, "duo", "fpc_duo2", "fpc1020", "7.XA1B2C")
        with open(tmp, "w") as f:
            f.write("half a print")
        with (
            mock.patch.object(self.fu, "reader_present", lambda: True),
            mock.patch.object(self.fu, "delete_through_fprintd", self.fprintd(asked)),
        ):
            for _attempt in range(2):
                self.assertTrue(self.fu.delete_all(["duo"]))
        self.assertEqual(asked, ["duo", "other"])  # the second found nothing to ask
        self.assertEqual(self.left(), (["gatekeeper.handle", "gatekeeper.secret", "ta-files"], []))
        self.assertFalse(os.path.exists(os.path.join(self.fprint, "other")))

    @unittest.skipIf(GLib is None, "no PyGObject")
    def test_a_refused_database_takes_every_print(self):
        """Removing one finger when the TA refused the stored database: the
        engine empties it (and marks that), so fprintd's other records would
        never match: they go too ("all"). A mark from before is not this
        delete's."""
        calls = []
        engine_resets = []

        class Device:
            def call_sync(dev, method, args, *_a):
                calls.append(method)
                if method == "DeleteEnrolledFinger":
                    os.unlink(os.path.join(self.ta, "duo", "fpc_duo2", "fpc1020", "6"))
                    if engine_resets:
                        open(os.path.join(self.ta, self.fu.TA_DB_RESET), "w").close()
                return None

        mark = os.path.join(self.ta, self.fu.TA_DB_RESET)
        removed_all = []
        with (
            mock.patch.object(self.fu, "delete_all", lambda u, d: removed_all.append(u) or True),
        ):
            open(mark, "w").close()  # an earlier delete's
            self.assertEqual(self.fu.delete_finger("duo", "left-thumb", lambda: Device()), "")
            self.assertEqual(removed_all, [])
            self.assertFalse(os.path.exists(mark))
            self.assertEqual(calls, ["Claim", "DeleteEnrolledFinger", "Release"])
            os.makedirs(os.path.join(self.ta, "duo", "fpc_duo2", "fpc1020"), exist_ok=True)
            open(os.path.join(self.ta, "duo", "fpc_duo2", "fpc1020", "6"), "w").close()
            engine_resets.append(1)
            self.assertEqual(self.fu.delete_finger("duo", "left-thumb", lambda: Device()), "all")
            self.assertEqual(removed_all, [["duo"]])
        # delete_all removes the mark with the database's files
        with mock.patch.object(self.fu, "reader_present", lambda: False):
            self.assertTrue(self.fu.delete_all(["duo"]))
        self.assertFalse(os.path.exists(mark))

    def test_nothing_to_remove(self):
        shutil.rmtree(self.fprint)
        shutil.rmtree(os.path.join(self.ta, "duo"))
        for name in self.fu.TA_DB_FILES:
            os.unlink(os.path.join(self.ta, name))
        with mock.patch.object(self.fu, "reader_present", lambda: False):
            self.assertTrue(self.fu.delete_all(["duo"]))
        self.assertEqual(self.stopped, [])  # fprintd is left alone


if __name__ == "__main__":
    unittest.main()
