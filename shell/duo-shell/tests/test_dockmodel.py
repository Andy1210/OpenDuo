import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from duoshell import dockmodel as dm  # noqa: E402

INDEX = {
    "foot.desktop": ("foot", "foot"),
    "org.gnome.TextEditor.desktop": (None, "gnome-text-editor"),
    "firefox-esr.desktop": ("firefox-esr", "firefox-esr"),
    "weird.desktop": (None, "weird-bin"),
}


class Match(unittest.TestCase):
    def test_by_id_class_or_executable(self):
        self.assertEqual(dm.match_app("foot", INDEX), "foot.desktop")
        self.assertEqual(
            dm.match_app("org.gnome.TextEditor", INDEX), "org.gnome.TextEditor.desktop"
        )
        self.assertEqual(dm.match_app("Firefox-ESR", INDEX), "firefox-esr.desktop")
        self.assertEqual(dm.match_app("weird-bin", INDEX), "weird.desktop")
        self.assertIsNone(dm.match_app("unknown", INDEX))
        self.assertIsNone(dm.match_app(None, INDEX))


class Signature(unittest.TestCase):
    def test_titles_and_order_of_one_apps_windows_do_not_count(self):
        a = [{"app_id": "foot", "title": "one"}, {"app_id": "foot", "title": "two"}]
        b = [{"app_id": "foot", "title": "three"}, {"app_id": "foot", "title": "one"}]
        pinned = ["foot.desktop"]
        self.assertEqual(
            dm.signature(dm.items(pinned, a, INDEX)), dm.signature(dm.items(pinned, b, INDEX))
        )

    def test_a_new_app_or_a_pin_counts(self):
        a = [{"app_id": "foot"}]
        b = [{"app_id": "foot"}, {"app_id": "org.gnome.TextEditor"}]
        self.assertNotEqual(
            dm.signature(dm.items([], a, INDEX)), dm.signature(dm.items([], b, INDEX))
        )
        self.assertNotEqual(
            dm.signature(dm.items([], a, INDEX)), dm.signature(dm.items(["foot.desktop"], a, INDEX))
        )


class Items(unittest.TestCase):
    def test_pinned_then_running(self):
        windows = [
            {"app_id": "foot"},
            {"app_id": "unknown"},
            {"app_id": "foot"},
            {"app_id": "org.gnome.TextEditor"},
        ]
        items = dm.items(["foot.desktop", "firefox-esr.desktop"], windows, INDEX)
        self.assertEqual(
            [(i.key(), i.pinned, i.running) for i in items],
            [
                ("foot.desktop", True, True),
                ("firefox-esr.desktop", True, False),
                # Running, newest window first, each app once.
                ("org.gnome.TextEditor.desktop", False, True),
                ("app:unknown", False, True),
            ],
        )
        self.assertEqual(items[0].app_id, "foot")

    def test_nothing_running(self):
        items = dm.items(["foot.desktop"], None, INDEX)
        self.assertEqual([(i.desktop_id, i.running) for i in items], [("foot.desktop", False)])


class Pinned(unittest.TestCase):
    def test_defaults_and_toggle(self):
        available = {"foot.desktop", "org.gnome.TextEditor.desktop", "x.desktop"}
        self.assertEqual(
            dm.default_pinned(available), ["foot.desktop", "org.gnome.TextEditor.desktop"]
        )
        self.assertEqual(dm.toggle_pin(["a", "b"], "a"), ["b"])
        self.assertEqual(dm.toggle_pin(["a"], "b"), ["a", "b"])

    def test_saved_lists_survive_and_hide_removed_apps(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "duo-shell", "dock.json")
            available = {"foot.desktop", "x.desktop"}
            self.assertEqual(dm.load_lists(path, available).same, ["foot.desktop"])
            dm.save_lists(path, dm.Lists(["x.desktop", "gone.desktop"]))
            lists = dm.load_lists(path, available)
            self.assertEqual(lists.of("same", "DSI-1", available), ["x.desktop"])
            # installed again, it is where it was
            self.assertEqual(lists.of("same", "DSI-1"), ["x.desktop", "gone.desktop"])
            # An empty saved list stays empty (the user unpinned everything).
            dm.save_lists(path, dm.Lists([]))
            self.assertEqual(dm.load_lists(path, available).same, [])

    def test_an_older_file_and_a_broken_one(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dock.json")
            available = {"foot.desktop"}
            with open(path, "w") as f:
                f.write('{"pinned": ["b", "a"]}')
            for mode in ("same", "separate", "shared", "left", "right"):
                for panel in dm.PANELS:
                    self.assertEqual(dm.load_lists(path, available).of(mode, panel), ["b", "a"])
            for text in ("", "[1]", "{", '{"pinned": 3, "separate": [], "shared": {"a": 1}}'):
                with open(path, "w") as f:
                    f.write(text)
                lists = dm.load_lists(path, available)
                self.assertEqual(lists.of("shared", "DSI-1"), ["foot.desktop"])


class Modes(unittest.TestCase):
    PORTRAIT = {"DSI-1": (0, 0, 538, 757), "DSI-2": (564, 0, 538, 757)}
    STACKED = {"DSI-1": (0, 0, 757, 538), "DSI-2": (0, 564, 757, 538)}
    HOME = {"DSI-1": "home", "DSI-2": "home"}

    def test_each_mode_keeps_its_own_arrangement(self):
        lists = dm.Lists(["a", "b"])
        self.assertTrue(lists.toggle("separate", "DSI-2", "c"))
        self.assertEqual(lists.of("separate", "DSI-1"), ["a", "b"])
        self.assertEqual(lists.of("separate", "DSI-2"), ["a", "b", "c"])
        self.assertFalse(lists.toggle("shared", "DSI-1", "a"))
        self.assertEqual(lists.of("shared", "DSI-2"), ["b"])
        lists.toggle("same", "DSI-1", "b")
        self.assertEqual(lists.of("same", "DSI-2"), ["a"])
        self.assertEqual(lists.of("separate", "DSI-1"), ["a", "b"])
        self.assertEqual(lists.of("shared", "DSI-1"), ["b"])

    def test_they_survive_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dock.json")
            lists = dm.Lists(["a"])
            lists.toggle("separate", "DSI-2", "b")
            lists.toggle("shared", "DSI-2", "c")
            dm.save_lists(path, lists)
            again = dm.load_lists(path, set())
            self.assertEqual(vars(again), vars(lists))

    def test_a_desk_has_the_same_list(self):
        lists = dm.Lists(["a"], {"DSI-1": ["b"]}, ["c"])
        for mode in ("same", "separate", "shared", "left", "right"):
            self.assertEqual(lists.of(mode, "DP-1"), ["a"])

    def test_same_and_separate_are_whole_docks(self):
        for mode in ("same", "separate"):
            self.assertEqual(
                dm.place(mode, self.HOME, self.PORTRAIT, "DSI-1"),
                {"DSI-1": "whole", "DSI-2": "whole"},
            )

    def test_a_dock_on_one_display_only(self):
        both = {"DSI-1": "whole", "DSI-2": "whole"}
        for layout, first, second in (
            (self.PORTRAIT, "DSI-1", "DSI-2"),
            ({}, "DSI-1", "DSI-2"),
        ):
            left = dm.place("left", self.HOME, layout, "DSI-1")
            self.assertEqual(left, {first: "whole", second: None})
            right = dm.place("right", self.HOME, layout, "DSI-1")
            self.assertEqual(right, {first: None, second: "whole"})
        # A window on the left one: still none on the right one.
        wants = {"DSI-1": None, "DSI-2": "home"}
        got = dm.place("left", wants, self.PORTRAIT, "DSI-1")
        self.assertEqual(got, {"DSI-1": None, "DSI-2": None})
        # Alone in view, a panel has its dock.
        self.assertEqual(dm.place("left", self.HOME, self.PORTRAIT, "DSI-2", ["DSI-2"]), both)

    def test_the_panels_in_view(self):
        self.assertEqual(dm.in_view({"lit": ["DSI-2"]}), ["DSI-2"])
        self.assertEqual(dm.in_view({"lit": []}), ["DSI-1", "DSI-2"])
        keys = {"lit": ["DSI-1", "DSI-2"], "laptop": {"on": True, "keys": "DSI-2"}}
        self.assertEqual(dm.in_view(keys), ["DSI-1"])

    def test_one_sided_docks_pin_the_same_list(self):
        lists = dm.Lists(["a"], {"DSI-1": ["x"]}, ["y"])
        self.assertTrue(lists.toggle("right", "DSI-2", "b"))
        self.assertEqual(lists.of("same", "DSI-1"), ["a", "b"])
        self.assertEqual(lists.of("left", "DSI-1"), ["a", "b"])
        self.assertEqual(lists.of("separate", "DSI-1"), ["x"])

    def test_shared_over_both(self):
        self.assertEqual(
            dm.place("shared", self.HOME, self.PORTRAIT, "DSI-1"),
            {"DSI-1": "left", "DSI-2": "right"},
        )
        swapped = {"DSI-1": (564, 0, 538, 757), "DSI-2": (0, 0, 538, 757)}
        self.assertEqual(
            dm.place("shared", self.HOME, swapped, "DSI-1"), {"DSI-1": "right", "DSI-2": "left"}
        )

    def test_shared_on_one(self):
        # a window on the other panel, or the phone folded to one
        self.assertEqual(
            dm.place("shared", {"DSI-1": None, "DSI-2": "home"}, self.PORTRAIT, "DSI-1"),
            {"DSI-1": None, "DSI-2": "whole"},
        )
        self.assertEqual(
            dm.place("shared", {"DSI-1": "home"}, {"DSI-1": (0, 0, 538, 757)}, "DSI-1"),
            {"DSI-1": "whole"},
        )
        # one above the other: on the panel in use
        for use, other in (("DSI-1", "DSI-2"), ("DSI-2", "DSI-1")):
            self.assertEqual(
                dm.place("shared", self.HOME, self.STACKED, use), {use: "whole", other: None}
            )
        for use in (None, "DP-1"):
            sides = dm.place("shared", self.HOME, self.STACKED, use)
            self.assertEqual(sorted(sides.values(), key=str), [None, "whole"])

    def test_a_layout_nobody_knows_loses_no_dock(self):
        self.assertEqual(
            dm.place("shared", self.HOME, {}, "DSI-1"), {"DSI-1": "whole", "DSI-2": "whole"}
        )

    def test_a_desk_is_no_part_of_it(self):
        sides = dm.place("shared", {"DSI-1": "home", "DP-1": "taskbar"}, self.PORTRAIT, "DP-1")
        self.assertEqual(sides, {"DSI-1": "whole", "DP-1": "whole"})

    def test_the_halves_have_every_app_once(self):
        for n in range(12):
            entries = list(range(n))
            left, right = dm.part(entries, "left"), dm.part(entries, "right")
            self.assertEqual(left + right, entries)
            self.assertIn(len(left) - len(right), (0, 1, 2))
            self.assertEqual(dm.part(entries, "whole"), entries)


if __name__ == "__main__":
    unittest.main()


class DesktopTaskbarTest(unittest.TestCase):
    def test_a_taskbar_stands_on_a_lit_external_display(self):
        st = {"pose": "single DSI-1", "lit": ["DSI-1", "DP-1"], "overview": True}
        self.assertEqual(dm.wanted(st, "DP-1"), "taskbar")
        self.assertEqual(dm.wanted(st, "DSI-1"), "overview")
        self.assertIsNone(dm.wanted({"lit": ["DSI-1"]}, "DP-1"))
        self.assertIsNone(dm.wanted({"lit": ["DP-1"], "locked": True}, "DP-1"))
        self.assertIsNone(dm.wanted({"lit": ["DP-1"], "fullscreen": ["DP-1"]}, "DP-1"))

    def test_the_taskbar_lists_its_display_s_windows(self):
        windows = [
            {"app_id": "foot", "placement": {"output": "DP-1"}},
            {"app_id": "org.gnome.TextEditor", "placement": {"output": "DSI-2"}},
            {"app_id": "firefox-esr", "placement": "span"},
        ]
        self.assertEqual([w["app_id"] for w in dm.windows_on(windows, "DP-1")], ["foot"])
        self.assertEqual(len(dm.windows_on(windows, "DSI-1")), 3)
        self.assertEqual(dm.windows_on(None, "DP-1"), [])

    def test_a_question_is_no_app(self):
        windows = [{"app_id": "org.duo2os.ScreencastChooser"}, {"app_id": "foot"}]
        self.assertEqual([w["app_id"] for w in dm.windows_on(windows, "DSI-1")], ["foot"])
        self.assertTrue(dm.is_external("HDMI-A-1") and not dm.is_external("DSI-2"))

    def test_laptop_mode_has_a_taskbar_on_its_desk_and_no_dock_on_its_keys(self):
        laptop = {"on": True, "desk": "DSI-1", "keys": "DSI-2"}
        st = {"pose": "dual", "lit": ["DSI-1", "DSI-2"], "laptop": laptop, "home": ["DSI-2"]}
        self.assertEqual(dm.wanted(st, "DSI-1"), "taskbar")
        self.assertIsNone(dm.wanted(st, "DSI-2"))
        self.assertFalse(dm.may_peek(st, "DSI-2"))
        self.assertTrue(dm.may_peek(st, "DSI-1"))
        self.assertTrue(
            dm.is_desk(st, "DSI-1") and dm.is_desk(st, "DP-1") and not dm.is_desk(st, "DSI-2")
        )
        # Not over a fullscreen window, not while locked.
        self.assertIsNone(dm.wanted(dict(st, fullscreen=["DSI-1"]), "DSI-1"))
        self.assertIsNone(dm.wanted(dict(st, locked=True), "DSI-1"))
        windows = [
            {"app_id": "foot", "placement": {"output": "DSI-1"}},
            {"app_id": "mpv", "placement": {"output": "DP-1"}},
        ]
        self.assertEqual([w["app_id"] for w in dm.windows_on(windows, "DSI-1", st)], ["foot"])
        # Off: the panels are panels again.
        off = dict(st, laptop={"on": False, "desk": None, "keys": None})
        self.assertIsNone(dm.wanted(off, "DSI-1"))
        self.assertEqual(dm.wanted(off, "DSI-2"), "home")
        self.assertEqual(len(dm.windows_on(windows, "DSI-1", off)), 2)


def _window(i, app, place, minimized=False):
    return {"id": i, "app_id": app, "placement": place, "minimized": minimized}


class TargetTest(unittest.TestCase):
    L, R = {"output": "DSI-1"}, {"output": "DSI-2"}

    def state(self, *windows, lit=("DSI-1", "DSI-2")):
        return {"lit": list(lit), "windows": list(windows)}

    def test_the_display_tapped_with_a_dock_on_both(self):
        st = self.state(_window(1, "a", self.L))
        for dock in ("same", "separate"):
            self.assertEqual(dm.target("auto", dock, "DSI-2", st, "a"), "DSI-2")
            self.assertEqual(dm.target("auto", dock, "DSI-2", st, None, "DSI-1"), "DSI-2")

    def test_one_long_dock_takes_the_free_display(self):
        st = self.state(_window(1, "a", self.L), _window(2, "b", self.R, minimized=True))
        self.assertEqual(dm.target("auto", "shared", "DSI-1", st, None, "DSI-1"), "DSI-2")
        self.assertIsNone(dm.target("auto", "shared", "DSI-2", st, "a"))  # where it is
        for st in (self.state(), self.state(_window(1, "a", "span"))):
            self.assertEqual(dm.target("free", "same", "DSI-1", st, None, "DSI-2"), "DSI-2")
            self.assertEqual(dm.target("free", "same", "DSI-1", st, None), "DSI-1")

    def test_where_it_was_last(self):
        places = dm.remember({}, self.state(_window(1, "a", self.R)))
        places = dm.remember(places, self.state(_window(1, "a", "span"), _window(2, None, self.L)))
        self.assertEqual(places, {"a": "DSI-2"})
        self.assertEqual(dm.target("last", "same", "DSI-1", self.state(), None, "DSI-2"), "DSI-2")

    def test_one_display_in_use(self):
        st = self.state(_window(1, "a", self.L), lit=("DSI-2",))
        for choice in ("auto", "free", "last", "tapped"):
            self.assertEqual(dm.target(choice, "shared", "DSI-2", st, "a", "DSI-1"), "DSI-2")

    def test_the_window_that_comes(self):
        st = self.state(_window(1, "a", self.L), _window(2, "a", self.L), _window(3, "b", "span"))
        self.assertEqual(dm.window_for(st, "a", "DSI-1"), (2, False))
        self.assertEqual(dm.window_for(st, "a", "DSI-2"), (2, True))
        self.assertEqual(dm.window_for(st, "b", "DSI-2"), (3, False))
        self.assertEqual(dm.window_for(st, "c", "DSI-2"), (None, False))


class DockShowsTest(unittest.TestCase):
    def test_no_standing_taskbar_in_span(self):
        st = {"pose": "span", "lit": ["DSI-1", "DSI-2"], "overview": False}
        self.assertIsNone(dm.wanted(st, "DSI-1"))
        self.assertTrue(dm.may_peek(st, "DSI-1"))

    def test_with_the_overview_on_lit_panels(self):
        st = {"pose": "dual", "lit": ["DSI-2"], "overview": True}
        self.assertEqual(dm.wanted(st, "DSI-2"), "overview")
        self.assertIsNone(dm.wanted(st, "DSI-1"))

    def test_never_over_a_fullscreen_window(self):
        st = {"pose": "span", "lit": ["DSI-1", "DSI-2"], "fullscreen": ["DSI-1", "DSI-2"]}
        self.assertFalse(dm.may_peek(st, "DSI-1"))
        st = {"pose": "dual", "lit": ["DSI-1", "DSI-2"], "fullscreen": ["DSI-2"]}
        self.assertTrue(dm.may_peek(st, "DSI-1"))
        self.assertFalse(dm.may_peek(st, "DSI-2"))
        self.assertFalse(dm.may_peek({"lit": []}, "DSI-1"))
        self.assertFalse(dm.may_peek(None, "DSI-1"))
