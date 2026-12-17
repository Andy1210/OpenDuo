import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from duoshell import fingermodel as fm  # noqa: E402


class View(unittest.TestCase):
    def test_hint_reading_and_not_recognized(self):
        v = fm.FingerView()
        self.assertIsNone(v.text(0))  # nothing until the helper is ready
        v.feed("ready", 0)
        self.assertEqual(v.text(0), (fm.HINT, fm.HINT_TONE))
        v.feed("finger", 1)
        self.assertEqual(v.text(1), (fm.READING, fm.BUSY_TONE))
        v.feed("no-match", 1.2)
        self.assertEqual(v.text(1.3), (fm.NOT_RECOGNIZED, fm.BAD_TONE))
        self.assertTrue(v.ticking(1.3))
        v.feed("ready", 1.25)
        self.assertEqual(v.text(1.3)[0], fm.NOT_RECOGNIZED)  # still shown a moment
        self.assertEqual(v.text(1.2 + fm.MESSAGE_S + 0.1), (fm.HINT, fm.HINT_TONE))

    def test_retry_texts(self):
        v = fm.FingerView()
        v.feed("ready", 0)
        for kind, text in fm.RETRY_TEXT.items():
            v.feed("retry %s" % kind, 5)
            self.assertEqual(v.text(5), (text, fm.BAD_TONE))
        v.feed("retry odd", 5)
        self.assertEqual(v.text(5)[0], fm.RETRY_TEXT["again"])

    def test_lockout_counts_down(self):
        v = fm.FingerView()
        v.feed("ready", 0)
        v.feed("no-match", 10)
        v.feed("lockout 30", 10)
        self.assertEqual(v.text(10), (fm.LOCKOUT_TEXT % 30, fm.BAD_TONE))
        self.assertEqual(v.text(25.5)[0], fm.LOCKOUT_TEXT % 15)
        self.assertTrue(v.ticking(25.5))
        v.feed("ready", 40)
        self.assertEqual(v.text(41)[0], fm.HINT)

    def test_need_pin_and_unavailable(self):
        for why in ("restart", "timeout", "lockout"):
            v = fm.FingerView()
            v.feed("need-pin %s" % why, 0)
            self.assertEqual(v.text(0), (fm.NEED_PIN_TEXT[why], fm.BAD_TONE))
            self.assertFalse(v.running)
        v = fm.FingerView()
        v.feed("unavailable no-prints", 0)
        self.assertIsNone(v.text(0))
        self.assertFalse(v.retry_worth())
        v.feed("unavailable busy", 0)
        self.assertTrue(v.retry_worth())


class Unlock(unittest.TestCase):
    """The power button: a press to wake unlocks at once, a press to sleep
    never unlocks."""

    def test_press_to_wake_unlocks_at_once(self):
        v = fm.FingerView()
        v.resumed(100.0)  # the screen came on with the finger on the button
        v.feed("ready", 100.05)
        v.feed("finger", 100.1)
        self.assertEqual(v.feed("match", 100.3), "unlock")

    def test_touch_on_a_lit_lock_screen_waits_for_a_blank(self):
        v = fm.FingerView()
        v.resumed(100.0)
        v.feed("ready", 100.0)
        v.feed("finger", 105.0)
        self.assertEqual(v.feed("match", 105.2), "hold")
        self.assertEqual(v.text(105.2), (fm.READING, fm.BUSY_TONE))
        self.assertFalse(v.due(105.3))
        self.assertTrue(v.due(105.2 + fm.POWER_GRACE_S))
        self.assertFalse(v.due(106))  # once

    def test_press_to_sleep_drops_the_match(self):
        v = fm.FingerView()
        v.resumed(100.0)
        v.feed("finger", 105.0)
        self.assertEqual(v.feed("match", 105.2), "hold")
        self.assertTrue(v.screen_off())
        v.paused()
        self.assertFalse(v.due(110))
        # the next screen-on starts again
        v.resumed(200.0)
        self.assertEqual(v.state, "ready")

    def test_match_with_the_screen_off_does_not_unlock(self):
        v = fm.FingerView()
        v.feed("finger", 5)
        self.assertIsNone(v.feed("match", 5.2))
        self.assertFalse(v.due(10))


if __name__ == "__main__":
    unittest.main()
