import unittest

from duoshell import barmodel as m

BESIDE = {"DSI-1": (0, 0, 538, 757), "DSI-2": (604, 0, 538, 757)}
STACKED = {"DSI-1": (0, 604, 757, 538), "DSI-2": (0, 0, 757, 538)}
BOTH = {"lit": ["DSI-1", "DSI-2"]}
P = ("DSI-1", "DSI-2")


class Parts(unittest.TestCase):
    def of(self, mode, state=BOTH, layout=BESIDE, panels=P):
        got = m.parts(mode, state, layout, panels)
        return tuple(got[p] for p in panels)

    def test_split_is_one_long_bar(self):
        self.assertEqual(self.of("split"), ("left", "right"))
        turned = {"DSI-1": BESIDE["DSI-2"], "DSI-2": BESIDE["DSI-1"]}
        self.assertEqual(self.of("split", layout=turned), ("right", "left"))

    def test_stacked_the_upper_one_has_it_all(self):
        self.assertEqual(self.of("split", layout=STACKED), ("buttons", "whole"))
        self.assertEqual(self.of("left", layout=STACKED), (None, "whole"))
        self.assertEqual(self.of("right", layout=STACKED), ("whole", None))

    def test_same_is_everything_on_both(self):
        for layout in (BESIDE, STACKED, {}):
            self.assertEqual(self.of("same", layout=layout), ("whole", "whole"))

    def test_only_one(self):
        self.assertEqual(self.of("left"), ("whole", None))
        self.assertEqual(self.of("right"), (None, "whole"))

    def test_alone_in_view_a_panel_has_everything(self):
        for mode in ("split", "left", "right"):
            self.assertEqual(self.of(mode, {"lit": ["DSI-2"]}), ("whole", "whole"), mode)
            keys = dict(BOTH, laptop={"on": True, "keys": "DSI-2", "desk": "DSI-1"})
            self.assertEqual(self.of(mode, keys), ("whole", "whole"), mode)
            self.assertEqual(self.of(mode, panels=("DSI-1",)), ("whole",), mode)

    def test_dark_nothing_changes(self):
        self.assertEqual(self.of("split", {"lit": []}), ("left", "right"))
        self.assertEqual(self.of("split", None), ("left", "right"))

    def test_beside_a_video_the_other_has_everything(self):
        video = dict(BOTH, fullscreen=["DSI-1"])
        self.assertEqual(self.of("split", video), ("whole", "whole"))
        # The app on the panel without a bar does not get one because of it.
        self.assertEqual(self.of("left", video), ("whole", None))

    def test_a_monitor_is_not_touched(self):
        got = m.parts("split", BOTH, BESIDE, P + ("DP-1",))
        self.assertEqual(got["DP-1"], "whole")

    def test_every_part_is_shown_once_in_split(self):
        for layout in (BESIDE, STACKED):
            got = self.of("split", layout=layout)
            self.assertEqual(sum(p in m.STATUS for p in got), 1)
            self.assertEqual(sum(p in m.CLOCK for p in got), 1)


if __name__ == "__main__":
    unittest.main()
