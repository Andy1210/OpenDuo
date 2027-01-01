"""duoshell/pairmodel.py and a pair's app menu."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duoshell import appmenumodel, pairmodel  # noqa: E402

A, B = "org.a.Files.desktop", "b.desktop"
DUAL = {"lit": ["DSI-1", "DSI-2"], "pose": "dual", "windows": []}


def menu(desktop_id, state=DUAL, here="DSI-1", **more):
    entries = appmenumodel.build(
        appmenumodel.Facts(desktop_id, "X", [("new", "New")]), state, {}, here, **more
    )
    return [e.kind for group in appmenumodel.GROUPS for e in entries[group]]


class Pairs(unittest.TestCase):
    def test_the_file(self):
        text = pairmodel.desktop_file((A, B), ("Files", "Text\nEditor"), "/x/p.png", "Opens both")
        lines = dict(line.split("=", 1) for line in text.splitlines()[1:])
        self.assertEqual(lines["Name"], "Files + Text Editor")
        self.assertEqual(pairmodel.members(lines[pairmodel.APPS]), (A, B))
        self.assertEqual(lines["Icon"], "/x/p.png")

    def test_what_is_no_pair(self):
        for value in (None, "", A, "%s;%s" % (A, A), "a;b;c"):
            self.assertIsNone(pairmodel.members(value), value)
        self.assertFalse(pairmodel.can_pair(None))
        self.assertFalse(pairmodel.can_pair(pairmodel.PREFIX + "1.desktop"))

    def test_the_held_app_stays_on_its_display(self):
        self.assertEqual(pairmodel.arranged(A, B, "DSI-1", "DSI-1"), (A, B))
        self.assertEqual(pairmodel.arranged(A, B, "DSI-2", "DSI-1"), (B, A))

    def test_the_menu(self):
        self.assertIn("pair", menu(A))
        self.assertNotIn("pair", menu(A, dict(DUAL, pose="single-left", lit=["DSI-1"])))
        self.assertNotIn("pair", menu(A, here="DP-1"))
        self.assertNotIn("pair", menu(None))
        own = menu(pairmodel.PREFIX + "1.desktop", extra=("add-home",))
        self.assertEqual(own, ["swap-pair", "add-home", "pin", "delete-pair"])

    def test_both_windows_are_awaited(self):
        spreads, index = appmenumodel.Spreads(), {A: (None, "files"), B: (None, "b")}
        for desktop_id, how in ((A, "DSI-1"), (B, "DSI-2")):
            spreads.add(appmenumodel.Spread(desktop_id, DUAL, index, 0, 10, how))
        win = {"app_id": "b", "id": 7, "placement": {"output": "DSI-1"}}
        self.assertEqual(spreads.arrived(dict(DUAL, windows=[win]), index, 1), [(7, "DSI-2")])
        self.assertEqual(spreads.arrived(dict(DUAL, windows=[win]), index, 2), [])
        self.assertEqual(len(spreads.waiting), 1)
        self.assertEqual(spreads.arrived(DUAL, index, 11), [])
        self.assertFalse(spreads.waiting)


if __name__ == "__main__":
    unittest.main()
