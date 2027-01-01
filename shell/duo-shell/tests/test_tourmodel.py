"""duoshell/tourmodel.py"""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duoshell import tourmodel as m  # noqa: E402


class Tour(unittest.TestCase):
    def test_once(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, XDG_STATE_HOME=d):
            self.assertTrue(m.wanted())
            m.remember()
            self.assertFalse(m.wanted())

    def test_not_over_anything(self):
        st = {"lit": ["DSI-1"], "locked": False}
        self.assertTrue(m.may_show(st, False))
        self.assertFalse(m.may_show(st, True))
        for more in ({"locked": True}, {"lit": []}, {"overview": True}, {"laptop": {"on": True}}):
            self.assertFalse(m.may_show(dict(st, **more), False), more)
        self.assertFalse(m.may_show(None, False))

    def test_its_own_gesture_only(self):
        self.assertTrue(m.did("home", "bottom", "home"))
        self.assertTrue(m.did("home", "bottom", "long"))
        self.assertFalse(m.did("home", "bottom", "short"))
        self.assertTrue(m.did("recent", "bottom", "hold"))
        self.assertTrue(m.did("back", "right", "back"))
        self.assertTrue(m.did("quick", "top", "down"))
        self.assertFalse(m.did("move", "bottom", "home"))

    def test_the_pictures_never_jump(self):
        def numbers(scene):
            for key in ("cards", "sheet", "menu", "arrow", "apps"):
                yield scene[key]
            yield from scene["finger"]

        for page in m.PAGES:
            before = None
            for i in range(261):  # a pass at 100 pictures a second; the shortest fade takes 150 ms
                now = list(numbers(m.scene(page, i / 260)))
                self.assertTrue(all(0 <= v <= 1.6 for v in now), (page, i, now))
                if before:
                    step = max(abs(a - b) for a, b in zip(before, now))
                    self.assertLess(step, 0.1, (page, i))
                before = now


if __name__ == "__main__":
    unittest.main()
