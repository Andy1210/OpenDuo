"""The PIN pad's pure part (duosettings/pinpad.py: PinSteps)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from duosettings import pinpad
except (ImportError, ValueError):  # no GTK 4 here: tests/run-gtk.sh has it
    pinpad = None


def pin(text):
    return text.isdigit() and 4 <= len(text) <= 12


@unittest.skipIf(pinpad is None, "no GTK 4")
class Steps(unittest.TestCase):
    def steps(self):
        return pinpad.PinSteps(
            [
                pinpad.Step("Enter your PIN", "4 to 12 digits", pin, 36),
                pinpad.Step("Enter a new PIN", "4 to 12 digits", pin, 12),
                pinpad.Step("Confirm the new PIN", "4 to 12 digits", pin, 12),
            ]
        )

    def test_one_question_at_a_time(self):
        s = self.steps()
        self.assertEqual(s.step.prompt, "Enter your PIN")
        for k in "2468":
            self.assertIsNone(s.press(k))
        self.assertEqual(s.dots(), "●" * 4)
        self.assertEqual(s.press("ok"), "next")
        self.assertEqual((s.step.prompt, s.digits), ("Enter a new PIN", ""))
        for k in "13579":
            s.press(k)
        self.assertEqual(s.press("ok"), "next")
        self.assertEqual(s.step.prompt, "Confirm the new PIN")
        for k in "13579":
            s.press(k)
        self.assertEqual(s.press("ok"), "done")
        self.assertEqual(s.texts(), ["2468", "13579", "13579"])
        s.clear()
        self.assertEqual((s.texts(), s.digits), ([], ""))

    def test_ok_only_with_an_answer(self):
        s = self.steps()
        self.assertIsNone(s.press("ok"))
        for k in "246":
            s.press(k)
        self.assertFalse(s.can_ok())
        self.assertIsNone(s.press("ok"))
        self.assertEqual(s.index, 0)
        s.press("back")
        self.assertEqual(s.digits, "24")

    def test_digits_only_and_at_most_max(self):
        s = self.steps()
        for k in ("a", "", "12", None, "٣"):
            s.press(k)
        self.assertEqual(s.digits, "")
        for _i in range(40):
            s.press("7")
        self.assertEqual(len(s.digits), 36)  # the recovery key's length
        self.assertEqual(s.dots(), "36 of 36 digits")  # counted, not dotted
        s.press("ok")  # not a PIN
        self.assertEqual(s.index, 0)


if __name__ == "__main__":
    unittest.main()
