"""The quick menu's and the app grid's motion (duoshell/slidemodel.py)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duoshell import slidemodel as sm  # noqa: E402


class Motion(unittest.TestCase):
    def test_the_edge_is_under_the_finger(self):
        self.assertEqual(sm.shown_at(0, 757), 0)
        self.assertAlmostEqual(sm.shown_at(378.5, 757), 0.5)
        self.assertEqual(sm.shown_at(900, 757), 1)
        self.assertEqual(sm.shown_at(-5, 757), 0)
        self.assertEqual(sm.shown_at(50, 0), 0)  # not laid out yet

    def test_speed_is_the_last_moments(self):
        f = sm.Finger()
        f.at(0.0, 0.0)
        self.assertEqual(f.speed(0.0), 0)
        for i in range(1, 11):
            f.at(i * 0.01, i * 0.02)
        self.assertAlmostEqual(f.speed(0.10), 2.0)
        self.assertEqual(f.speed(0.5), 0)  # it rested before it let go
        f.at(0.11, 0.15)
        f.at(0.15, 0.05)
        self.assertLess(f.speed(0.15), 0)

    def test_letting_go(self):
        self.assertTrue(sm.opens(0))  # a short pull that stops opens, as ever
        self.assertTrue(sm.opens(3))
        self.assertFalse(sm.opens(-1))
        self.assertTrue(sm.closes(0.98, -2))
        self.assertTrue(sm.closes(0.7, 0))
        self.assertFalse(sm.closes(0.95, 0))
        self.assertFalse(sm.closes(0.7, 2))  # pulled down again

    def test_whose_the_swipe_is(self):
        self.assertIsNone(sm.push(3, -8, "top", 0))
        self.assertEqual(sm.push(3, -9, "top", 0), "push")
        self.assertEqual(sm.push(3, -9, "top", 40), "leave")  # the list scrolls first
        self.assertEqual(sm.push(9, -9, "top", 0), "leave")  # sideways: a card, a slider
        self.assertEqual(sm.push(0, 30, "top", 0), "leave")
        self.assertEqual(sm.push(0, 30, "bottom", 0), "push")  # the app grid, downwards
        self.assertEqual(sm.push(0, -30, "bottom", 0), "leave")

    def test_pushed_with_the_finger(self):
        self.assertAlmostEqual(sm.pushed(1.0, 75.7, 757), 0.9)
        self.assertAlmostEqual(sm.pushed(0.5, -75.7, 757), 0.6)  # caught half way, pulled in
        self.assertEqual(sm.pushed(1.0, -50, 757), 1.0)
        self.assertEqual(sm.pushed(0.1, 200, 757), 0.0)
        self.assertEqual(sm.pushed(0.4, 10, 0), 0.4)

    def way(self, start, target, speed=0.0):
        spring, out = sm.Spring(start, target, speed), []
        for frame in range(200):
            shown, there = spring.at(frame * 1000 / 90)
            out.append(shown)
            if there:
                return out
        self.fail("never there")

    def test_the_way(self):
        for start, target in ((0, 1), (1, 0), (0.6, 1), (0.6, 0)):
            steps = self.way(start, target)
            self.assertAlmostEqual(steps[0], start)
            self.assertEqual(steps[-1], target)
            self.assertEqual(steps, sorted(steps, reverse=target < start))
            self.assertLess(len(steps), 0.45 * 90)
        self.assertLess(len(self.way(1, 0)), 0.2 * 90)

    def test_it_keeps_the_fingers_speed(self):
        for start, target, speed in ((0.7, 0, -4.0), (0.4, 1, 3.0), (0.4, 1, -0.3)):
            ahead, _there = sm.Spring(start, target, speed).at(1)
            self.assertAlmostEqual((ahead - start) * 1000, speed, delta=0.65)
        self.assertLess(len(self.way(0.9, 0, -5)), len(self.way(0.9, 0)))
        for speed in (30, -30):  # however hard the flick, never outside
            self.assertTrue(all(0 <= s <= 1 for s in self.way(0.5, 1, speed)))

    def test_already_there(self):
        self.assertEqual(sm.Spring(1.0, 1.0).at(5), (1.0, True))
        self.assertEqual(sm.Spring(0.0, 0.0).at(5), (0.0, True))


if __name__ == "__main__":
    unittest.main()
