"""scripts/ui-smooth.py's judgement (what the samples say, when it refuses)
and its reading of another Python's stack: python3 -m unittest discover -s
tests (from scripts/). The stack needs Python 3.13, the phone's: skipped
elsewhere."""

import importlib.util
import os
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "ui_smooth", os.path.join(os.path.dirname(HERE), "ui-smooth.py")
)
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)

HZ90 = 1 / 90
PPOLL, READ = 73, 63


class Frames(unittest.TestCase):
    def test_a_count_becomes_times(self):
        got = ui.frame_times([(0.0, 5), (0.003, 5), (0.006, 6), (0.009, 6), (0.03, 8)], HZ90)
        self.assertEqual(len(got), 3)
        self.assertAlmostEqual(got[0], 0.006)
        self.assertAlmostEqual(got[1], 0.03 - HZ90)
        self.assertAlmostEqual(got[2], 0.03)

    def sampled(self, frames, until):
        """The count as a 3 ms sampler sees frames at these times."""
        samples, t = [], 0.0
        while t < until:
            samples.append((t, sum(1 for f in frames if f <= t)))
            t += ui.TICK_S
        return samples

    def test_a_steady_picture_has_no_late_frame(self):
        frames = [0.1 + i * HZ90 for i in range(40)]
        times = ui.frame_times(self.sampled(frames, 1.0), HZ90)
        got = ui.judge(times, 0.05, 0.1 + 40 * HZ90, HZ90)
        self.assertEqual((got["frames"], got["late"]), (40, 0))
        self.assertAlmostEqual(got["first_ms"], 50, delta=4)

    def test_one_missed_refresh_is_one_late_frame(self):
        frames = [0.1 + i * HZ90 for i in range(40) if i != 20]
        times = ui.frame_times(self.sampled(frames, 1.0), HZ90)
        got = ui.judge(times, 0.05, 0.1 + 40 * HZ90, HZ90)
        self.assertEqual(got["late"], 1)
        self.assertAlmostEqual(got["gap_ms"], 2000 * HZ90, delta=4)

    def test_rest_after_the_movement_is_not_late(self):
        frames = [0.1 + i * HZ90 for i in range(10)] + [0.9]  # the clock, later
        got = ui.judge(frames, 0.0, 0.1 + 10 * HZ90, HZ90)
        self.assertEqual((got["frames"], got["late"]), (11, 0))

    def test_a_freeze_across_the_end_counts(self):
        frames = [0.1, 0.111, 0.35]
        self.assertEqual(ui.judge(frames, 0.0, 0.2, HZ90)["late"], 1)

    def test_nothing_moved(self):
        got = ui.judge([], 0.0, 1.0, HZ90)
        self.assertEqual((got["first_ms"], got["frames"], got["late"]), (None, 0, None))


class Stalls(unittest.TestCase):
    def samples(self, *stretches):
        out, t = [], 0.0
        for ms, nr, sp, where in stretches:
            for _ in range(ms // 3):
                out.append((t, nr, sp, where))
                t += 0.003
        return out

    def test_work_and_calls_in_one_stretch(self):
        s = self.samples((90, PPOLL, 100, ""), (12, None, None, "a"), (30, READ, 80, "b"))
        s += [(1.0, PPOLL, 100, "")]
        ((start, ms, where),) = ui.stalls(s, {PPOLL})
        self.assertAlmostEqual(start, 0.09)
        self.assertAlmostEqual(ms, 39, delta=0.1)
        self.assertEqual(where, "b (71 %); a (28 %)")

    def test_a_poll_elsewhere_is_a_wait_for_something(self):
        # subprocess.run() waits in ppoll too, deeper in the stack.
        s = self.samples((90, PPOLL, 100, ""), (60, PPOLL, 40, "run"), (90, PPOLL, 100, ""))
        self.assertEqual([round(ms) for _t, ms, _w in ui.stalls(s, {PPOLL})], [57])

    def test_short_work_is_none(self):
        s = self.samples((90, PPOLL, 100, ""), (12, None, None, ""), (90, PPOLL, 100, ""))
        self.assertEqual(ui.stalls(s, {PPOLL}), [])
        self.assertAlmostEqual(ui.first_work(s, {PPOLL}, 0.0), 0.09)
        self.assertIsNone(ui.first_work(s, {PPOLL}, 0.12))

    def test_cpu(self):
        got = ui.cpu_ms(
            {"1": ("duo-wc", 5_000_000), "2": ("foot", 1)},
            {"1": ("duo-wc", 9_000_000), "2": ("foot", 1), "3": ("duo-settings", 7_000_000)},
        )
        self.assertEqual(got, [("duo-settings", 7.0), ("duo-wc", 4.0)])


def output(name, x, **over):
    return {"name": name, "x": x, "y": 0, "w": 538, "h": 757, "rotation": "0", **over}


class Refusal(unittest.TestCase):
    both = [output("DSI-1", 0, crtc_active=True), output("DSI-2", 560, crtc_active=True)]

    def test_when_not_to_start(self):
        self.assertIsNone(ui.refusal({"ring": None}, self.both, 30.0))
        for state, temp, word in (
            ({}, 40.0, "40.0 C"),
            ({"locked": True}, 30.0, "locked"),
            ({"laptop": {"on": True}}, 30.0, "laptop"),
            ({"ring": "loud"}, 30.0, "call"),
            ({"overview": True}, 30.0, "overview"),
        ):
            self.assertIn(word, ui.refusal(state, self.both, temp))

    def test_a_panel_without_a_window(self):
        window = {"x": 0, "y": 34, "w": 538, "h": 723, "minimized": False}
        self.assertEqual(ui.pick_panel({"windows": []}, self.both), ("DSI-1", None))
        self.assertEqual(ui.pick_panel({"windows": [window]}, self.both), ("DSI-2", None))
        panel, why = ui.pick_panel({"windows": [window]}, self.both, "DSI-1")
        self.assertIsNone(panel)
        self.assertIn("window", why)
        window["minimized"] = True
        self.assertEqual(ui.pick_panel({"windows": [window]}, self.both)[0], "DSI-1")

    def test_a_turned_or_dark_panel(self):
        turned = [output("DSI-1", 0, crtc_active=True, rotation="90")]
        self.assertIn("turned", ui.pick_panel({}, turned)[1])
        self.assertIn("lit", ui.pick_panel({}, [output("DSI-1", 0, crtc_active=False)])[1])


class Stack(unittest.TestCase):
    def test_the_programs_own_functions(self):
        stack = [
            ("/usr/lib/python3.13/subprocess.py", "run"),
            ("/usr/local/lib/duo-shell/duoshell/volumeosd.py", "read"),
            ("/usr/local/lib/duo-shell/duoshell/volumeosd.py", "key_event"),
        ]
        self.assertEqual(ui.label(stack), "volumeosd.py:read < volumeosd.py:key_event")
        self.assertEqual(ui.label([]), "")

    @unittest.skipUnless(sys.version_info[:2] == (3, 13), "needs Python 3.13")
    def test_another_programs_stack(self):
        code = "import time\ndef inner():\n time.sleep(20)\ndef outer():\n inner()\nouter()"
        other = subprocess.Popen([sys.executable, "-I", "-c", code])
        try:
            time.sleep(1)
            stack = ui.PyStack(other.pid)
            self.assertEqual([n for _f, n in stack.read()], ["inner", "outer", "<module>"])
            stack.close()
        finally:
            other.kill()
            other.wait()

    @unittest.skipUnless(sys.version_info[:2] == (3, 13), "needs Python 3.13")
    def test_a_program_that_waits_and_works(self):
        """The whole watch on a loop that polls, then runs a slow command."""
        code = (
            "import select, subprocess, time\n"
            "def slow():\n"
            " subprocess.run(['sleep', '0.2'], capture_output=True)\n"
            "p = select.poll()\n"
            "for i in range(1000):\n"
            " p.poll(5)\n"
            " if i % 100 == 99: slow()\n"
        )
        other = subprocess.Popen([sys.executable, "-I", "-c", code])
        try:
            time.sleep(0.3)
            watch = ui.Watch("other", other.pid)
            end = time.monotonic() + 2.0
            while time.monotonic() < end:
                watch.look(time.monotonic())
                time.sleep(ui.TICK_S)
            long = [s for s in ui.stalls(watch.samples, watch.poll) if s[1] > 150]
            self.assertTrue(long, "the slow command was not seen")
            for _start, ms, _where in long:
                self.assertLess(ms, 400)
        finally:
            other.kill()
            other.wait()


if __name__ == "__main__":
    unittest.main()
