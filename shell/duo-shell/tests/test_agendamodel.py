"""The home screen's next event (duoshell/agendamodel.py)."""

import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duoshell import agendamodel as am  # noqa: E402


def at(day, hour=0, minute=0):
    return datetime.datetime(2026, 5, day, hour, minute).timestamp()


def event(title, start, minutes=60, all_day=False):
    return {"title": title, "start": start, "end": start + minutes * 60, "all_day": all_day}


class Next(unittest.TestCase):
    NOW = at(12, 9, 0)

    def pick(self, *events):
        found = am.next_event(events, self.NOW)
        return found and found["title"]

    def test_the_next_to_begin(self):
        self.assertEqual(self.pick(event("b", at(12, 15)), event("a", at(12, 10))), "a")
        self.assertIsNone(self.pick())

    def test_one_that_just_began(self):
        later = event("later", at(12, 11))
        self.assertEqual(self.pick(event("now", at(12, 8, 50)), later), "now")
        self.assertEqual(self.pick(event("long", at(12, 8, 30)), later), "later")
        self.assertIsNone(self.pick(event("over", at(12, 8, 50), 5)))

    def test_whole_days(self):
        day = event("day", at(12), 24 * 60, True)
        self.assertEqual(self.pick(day), "day")
        self.assertEqual(self.pick(day, event("timed", at(12, 18))), "timed")
        self.assertEqual(self.pick(day, event("tomorrow", at(13, 8))), "day")
        # the second day of a longer one is no news
        self.assertIsNone(self.pick(event("trip", at(11), 3 * 24 * 60, True)))

    def test_not_too_far(self):
        self.assertIsNone(self.pick(event("far", at(25))))

    def test_the_day(self):
        for start, want in ((at(12, 23), "today"), (at(13), "tomorrow"), (at(14), "later")):
            self.assertEqual(am.day_of(event("x", start), self.NOW), want)


if __name__ == "__main__":
    unittest.main()
