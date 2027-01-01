import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from duoshell import shotsmodel as m

BESIDE = {"DSI-1": (0, 0, 538, 757), "DSI-2": (564, 0, 538, 757)}
STACKED = {"DSI-1": (0, 564, 757, 538), "DSI-2": (0, 0, 757, 538)}


def window(placement, **more):
    return dict({"placement": placement, "minimized": False, "small": False}, **more)


ON = {"output": "DSI-1"}


class Files(unittest.TestCase):
    def test_named_and_never_over_another(self):
        os.environ["TZ"] = "UTC"
        time.tzset()
        taken = set()
        first = m.screenshot_path("/p", now=0, exists=taken.__contains__)
        self.assertEqual(first, "/p/Screenshot from 1970-01-01 00-00-00.png")
        taken.add(first)
        second = m.screenshot_path("/p", now=0, exists=taken.__contains__)
        self.assertEqual(second, "/p/Screenshot from 1970-01-01 00-00-00 (2).png")
        film = m.recording_path("/p", now=0, exists=taken.__contains__)
        self.assertEqual(film, "/p/Recording from 1970-01-01 00-00-00.mp4")

    def test_places(self):
        self.assertEqual(m.screenshot_dir("/home/x"), "/home/x/Pictures/Screenshots")
        path = os.path.join(m.recording_dir("/home/x"), "a.mp4")
        self.assertEqual(m.place(path, "/home/x"), "Videos/Screen recordings/a.mp4")


class Panels(unittest.TestCase):
    def of(self, windows, layout=BESIDE, output="DSI-1"):
        return m.outputs({"windows": windows}, output, layout)

    def test_one_panel(self):
        self.assertEqual(self.of([]), (["DSI-1"], False))
        self.assertEqual(self.of([window("span"), window(ON)]), (["DSI-1"], False))
        self.assertEqual(self.of([window("span", minimized=True)]), (["DSI-1"], False))
        self.assertEqual(m.outputs(None, "DSI-2", {}), (["DSI-2"], False))
        self.assertEqual(self.of([window("span")], output="DP-1"), (["DP-1"], False))

    def test_both_under_a_window_over_both(self):
        small = window(ON, small=True)
        self.assertEqual(self.of([window(ON), window("span"), small]), (["DSI-1", "DSI-2"], True))
        self.assertEqual(self.of([window("span")], STACKED), (["DSI-2", "DSI-1"], False))

    def test_the_question(self):
        ask = {"id": 4, "app_id": "org.duo2os.ScreencastChooser"}
        self.assertEqual(m.questions({"windows": [{"id": 3, "app_id": "foot"}, ask]}), [4])
        self.assertEqual(m.questions(None), [])

    def test_joined(self):
        self.assertEqual(m.joined([(10, 20), (12, 18)], True), ((22, 20), [(0, 0), (10, 0)]))
        self.assertEqual(m.joined([(10, 20), (12, 18)], False), ((12, 38), [(0, 0), (0, 20)]))


class Recorder(unittest.TestCase):
    def test_what_it_said(self):
        self.assertEqual(m.verdict("saved"), ("saved", ""))
        self.assertEqual(m.verdict("cancelled"), ("cancelled", ""))
        self.assertEqual(m.verdict("failed no encoder"), ("failed", "no encoder"))
        self.assertEqual(m.verdict(None)[0], "failed")
        # Ended while it asked which display: nothing to complain about.
        self.assertEqual(m.verdict(None, dropped=True), ("cancelled", ""))
        self.assertEqual(m.verdict("saved", dropped=True), ("saved", ""))

    def test_clock(self):
        self.assertEqual([m.clock(s) for s in (0, 65, 3723)], ["0:00", "1:05", "1:02:03"])


if __name__ == "__main__":
    unittest.main()
