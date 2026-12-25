"""Settings > Bluetooth's error sentences (python3 -m unittest discover -s tests)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duosettings import bterrors as be  # noqa: E402


def bluez(name, message=""):
    return be.parse("GDBus.Error:org.bluez.Error.%s: %s" % (name, message))


class Sentences(unittest.TestCase):
    def text(self, name, message="", action="pair", paired=False):
        return be.error_text(bluez(name, message), "Buds", action, paired)

    def test_not_in_pairing_mode(self):
        self.assertEqual(
            self.text("AuthenticationRejected", "Authentication Rejected"),
            "Buds did not accept the pairing. Put it in pairing mode and try again.",
        )

    def test_not_reachable(self):
        want = self.text("ConnectionAttemptFailed", "Page Timeout")
        self.assertIn("not connected to another device", want)
        for reason in (
            "br-connection-page-timeout",
            "br-connection-timeout",
            "Host is down",
            "Connection timed out",
        ):
            self.assertEqual(self.text("Failed", reason, "connect", True), want)
        self.assertEqual(be.error_text(be.TIMED_OUT, "Buds", "connect"), want)
        no_reply = be.parse("GDBus.Error:org.freedesktop.DBus.Error.NoReply: x")
        self.assertEqual(be.error_text(no_reply, "Buds"), want)

    def test_a_lost_bond_is_made_anew(self):
        for err in (
            ("AuthenticationFailed", "Authentication Failed"),
            ("Failed", "br-connection-key-missing"),
            ("Failed", "Permission denied"),
        ):
            text = self.text(*err, action="connect", paired=True)
            self.assertIn("Forget it here and pair it again", text)
        self.assertIn("pairing mode", self.text("AuthenticationFailed"))

    def test_nothing_to_tell(self):
        self.assertIsNone(be.error_text(be.REFUSED_HERE, "Buds"))
        self.assertIsNone(self.text("AlreadyConnected", action="connect"))
        self.assertIsNone(self.text("NotConnected", action="disconnect"))
        self.assertIsNone(self.text("DoesNotExist", action="forget"))

    def test_the_others(self):
        for name, message, part in (
            ("AuthenticationCanceled", "", "interrupted"),
            ("AuthenticationTimeout", "", "did not answer in time"),
            ("AlreadyExists", "Already Exists", "already paired"),
            ("InProgress", "In Progress", "still busy"),
            ("Failed", "br-connection-busy", "still busy"),
            ("NotReady", "Resource Not Ready", "Bluetooth is off"),
            ("Failed", "br-connection-adapter-not-powered", "Bluetooth is off"),
            ("Failed", "br-connection-refused", "refused"),
            ("Failed", "br-connection-profile-unavailable", "offers nothing"),
            ("DoesNotExist", "", "no longer in range"),
        ):
            self.assertIn(part, self.text(name, message), (name, message))
        gone = be.parse("GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: x")
        self.assertIn("Restart the phone", be.error_text(gone, "Buds"))

    def test_unknown_errors_and_every_sentence(self):
        self.assertIn("could not be paired", self.text("Strange", "0x42"))
        self.assertIn("could not be connected", self.text("Strange", "0x42", "connect"))
        self.assertIsNotNone(be.error_text(be.parse(""), "Buds"))
        names = sorted(be.NAMES) + ["Strange"]
        for action in be.HEADINGS:
            for paired in (False, True):
                for name in names:
                    text = be.error_text(
                        be.Failure(name, "br-tech-word"), "50 % Buds", action, paired
                    )
                    if text is None:
                        continue
                    self.assertTrue(text.endswith("."), text)
                    self.assertTrue(text.isascii(), text)  # no em-dash, no emoji
                    for technical in ("bluez", "Error", "br-", name):
                        self.assertNotIn(technical, text)

    def test_the_log_keeps_the_name_but_no_address(self):
        err = bluez("AuthenticationRejected", "Authentication Rejected")
        self.assertEqual(
            be.log_text(err), "org.bluez.Error.AuthenticationRejected: Authentication Rejected"
        )
        err = bluez("Failed", "/org/bluez/hci0/dev_C0_11_22_33_44_55 c0:11:22:33:44:55")
        self.assertEqual(be.log_text(err), "org.bluez.Error.Failed: /org/bluez/hci0/dev_XX XX")


if __name__ == "__main__":
    unittest.main()
