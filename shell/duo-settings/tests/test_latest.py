"""A slider's writes (duosettings/latest.py): one at a time, the newest next."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duosettings.latest import Latest  # noqa: E402


class LatestTest(unittest.TestCase):
    def setUp(self):
        self.started = []
        self.dones = []
        self.latest = Latest(self.start)

    def start(self, value, done):
        self.started.append(value)
        self.dones.append(done)

    def test_the_first_goes_at_once(self):
        self.latest.set(10)
        self.assertEqual(self.started, [10])
        self.assertTrue(self.latest.busy)

    def test_one_at_a_time_and_only_the_newest_next(self):
        for v in (10, 11, 12, 13):
            self.latest.set(v)
        self.assertEqual(self.started, [10])
        self.dones[0]()
        self.assertEqual(self.started, [10, 13])
        self.dones[1]()
        self.assertEqual(self.started, [10, 13])
        self.assertFalse(self.latest.busy)

    def test_the_last_value_is_always_written(self):
        self.latest.set(10)
        self.latest.set(0)
        self.dones[0]()
        self.assertEqual(self.started[-1], 0)

    def test_a_start_that_ends_at_once(self):
        # A command that cannot be started calls done() before it returns.
        seen = []
        latest = Latest(lambda v, done: (seen.append(v), done()))
        latest.set(1)
        latest.set(2)
        self.assertEqual(seen, [1, 2])
        self.assertFalse(latest.busy)


if __name__ == "__main__":
    unittest.main()
