import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from duoshell import appmenumodel as m  # noqa: E402

INDEX = {
    "foot.desktop": (None, "foot"),
    "org.example.Editor.desktop": (None, "editor"),
    "waydroid.com.example.app.desktop": (None, "waydroid"),
}
EDITOR = "org.example.Editor.desktop"


def window(i, app, title="", on="DSI-1", **more):
    placement = "span" if on == "span" else {"output": on}
    return dict(id=i, app_id=app, title=title, placement=placement, minimized=False, **more)


def state(*windows, lit=("DSI-1", "DSI-2"), pose="dual", **more):
    return dict(windows=list(windows), lit=list(lit), pose=pose, **more)


def kinds(menu):
    return [e.kind for group in m.GROUPS for e in menu[group]]


class Windows(unittest.TestCase):
    def test_front_first_and_matched_by_desktop_file(self):
        ws = [window(1, "org.example.Editor"), window(2, "foot"), window(3, "editor")]
        found = m.windows_of(ws, EDITOR, None, INDEX)
        self.assertEqual([w["id"] for w in found], [3, 1])

    def test_without_a_desktop_file_by_app_id(self):
        ws = [window(1, "odd"), window(2, None), window(3, "foot")]
        self.assertEqual([w["id"] for w in m.windows_of(ws, None, "odd", INDEX)], [1])
        self.assertEqual(m.windows_of(ws, None, None, INDEX), [])

    def test_rows_keep_their_places(self):
        ws = [window(3, "foot"), window(1, "foot"), window(2, "foot")]
        self.assertEqual([w["id"] for w in m.keep_order(ws, [1, 2])], [1, 2, 3])


class NewWindow(unittest.TestCase):
    def test_the_desktop_files_own_action(self):
        for name in ("new-window", "NewWindow", "new_window"):
            facts = m.Facts("a.desktop", "A", [("quit", "Quit"), (name, "New Window")])
            self.assertEqual(m.new_window_action(facts), name)
        facts = m.Facts("a.desktop", "A", [("new-private-window", "x")])
        self.assertIsNone(m.new_window_action(facts))

    def test_started_again_only_when_known(self):
        self.assertFalse(m.starts_again(m.Facts("a.desktop")))  # silence is no
        self.assertFalse(m.starts_again(m.Facts("a.desktop", single=True)))
        self.assertTrue(m.starts_again(m.Facts("a.desktop", single=False)))
        self.assertFalse(m.starts_again(m.Facts("a.desktop", dbus=True)))
        self.assertTrue(m.starts_again(m.Facts("a.desktop", terminal=True)))
        self.assertFalse(m.starts_again(m.Facts("a.desktop", terminal=True, single=True)))
        self.assertTrue(m.starts_again(m.Facts("foot.desktop")))
        android = m.Facts("waydroid.com.example.app.desktop", single=False)
        self.assertFalse(m.starts_again(android))


class Displays(unittest.TestCase):
    def test_other(self):
        self.assertEqual(m.other_display(state(), "DSI-1"), "DSI-2")
        self.assertIsNone(m.other_display(state(lit=["DSI-1"]), "DSI-1"))
        three = state(lit=["DP-1", "DSI-1", "DSI-2"])
        self.assertEqual(m.other_display(three, "DSI-2"), "DSI-1")
        self.assertEqual(m.other_display(three, "DP-1"), "DSI-1")
        self.assertEqual(m.other_display(state(lit=["DSI-1", "DP-1"]), "DSI-1"), "DP-1")

    def test_neither_a_keyboard_nor_a_mirror(self):
        laptop = state(laptop={"on": True, "desk": "DSI-1", "keys": "DSI-2"})
        self.assertIsNone(m.other_display(laptop, "DSI-1"))
        self.assertFalse(m.can_span(laptop))
        mirror = state(
            lit=["DSI-1", "DP-1"], displays={"connected": [{"output": "DP-1", "use": "mirror"}]}
        )
        self.assertIsNone(m.other_display(mirror, "DSI-1"))

    def test_span_needs_both_panels(self):
        self.assertTrue(m.can_span(state()))
        self.assertFalse(m.can_span(state(lit=["DSI-1", "DP-1"])))
        self.assertFalse(m.can_span(state(pose="single DSI-1")))


class Menu(unittest.TestCase):
    def facts(self, **more):
        actions = [("new-window", "New Window"), ("private", "Private")]
        return m.Facts(EDITOR, "Editor", actions, **more)

    def test_full_screen_and_out_of_it(self):
        front = window(1, "org.example.Editor")
        menu = m.build(self.facts(), state(front), INDEX, "DSI-1")
        self.assertIn(m.Entry("full-screen"), menu["open"])
        front["fullscreen"] = True
        menu = m.build(self.facts(), state(front), INDEX, "DSI-1")
        self.assertIn(m.Entry("leave-full"), menu["open"])

    def test_order_of_everything(self):
        st = state(window(1, "editor", "One"), window(2, "editor", "Two"))
        menu = m.build(self.facts(), st, INDEX, "DSI-1", extra=("edit-home",), pinned=True)
        self.assertEqual(
            kinds(menu),
            ["window", "window", "new-window", "other-display", "span", "small-window",
                "full-screen", "pair",
             "action", "edit-home", "unpin", "close-all"],
        )  # fmt: skip
        self.assertEqual([e.text for e in menu["windows"]], ["Two", "One"])
        self.assertEqual(menu["open"][0].arg, "new-window")

    def test_small_or_full_size(self):
        self.assertIn("small-window", kinds(m.build(self.facts(), state(), INDEX, "DSI-1")))
        small = window(1, "editor")
        small["small"] = True
        menu = kinds(m.build(self.facts(), state(small), INDEX, "DSI-1"))
        self.assertIn("full-size", menu)
        self.assertNotIn("small-window", menu)
        # A desk's windows float anyway; Android has one size.
        desk = dict(state(), laptop={"on": True, "desk": "DSI-1", "keys": "DSI-2"})
        self.assertFalse(m.can_be_small(desk, self.facts(), "DSI-1"))
        self.assertFalse(m.can_be_small(state(), self.facts(), "DP-1"))
        android = m.Facts("waydroid.org.example.desktop", "X", [])
        self.assertFalse(m.can_be_small(state(), android, "DSI-1"))

    def test_not_running(self):
        menu = m.build(self.facts(), state(), INDEX, "DSI-2")
        self.assertEqual(
            kinds(menu), ["other-display", "span", "small-window", "pair", "action", "pin"]
        )
        self.assertEqual(menu["open"][0].arg, "DSI-1")

    def test_seen_from_where_the_window_is(self):
        there = state(window(1, "editor", on="DSI-2"))
        menu = m.build(self.facts(), there, INDEX, "DSI-1")
        self.assertEqual(menu["open"][1], m.Entry("bring-here", "DSI-1"))
        across = state(window(1, "editor", on="span"))
        menu = m.build(self.facts(), across, INDEX, "DSI-1")
        self.assertEqual(
            menu["open"][1:],
            [
                m.Entry("other-display", "DSI-2"),
                m.Entry("small-window"),
                m.Entry("full-screen"),
                m.Entry("pair"),
            ],
        )

    def test_one_window_has_its_own_button_only(self):
        menu = m.build(self.facts(), state(window(1, "editor")), INDEX, "DSI-1")
        self.assertEqual(menu["close"], [])
        self.assertEqual(menu["windows"][0].text, "Editor")  # no title: the app's name

    def test_a_window_without_a_desktop_file(self):
        st = state(window(1, "odd", "Odd one"))
        menu = m.build(m.Facts(None, "odd"), st, INDEX, "DSI-1", "odd", extra=("edit-home",))
        self.assertEqual(
            kinds(menu),
            ["window", "other-display", "span", "small-window", "full-screen", "edit-home"],
        )
        gone = m.build(m.Facts(None, "odd"), state(), INDEX, "DSI-1", "odd")
        self.assertEqual(kinds(gone), [])

    def test_android(self):
        name = "waydroid.com.example.app"
        facts = m.Facts(name + ".desktop", "App", [("app-settings", "App Settings")])
        menu = m.build(facts, state(window(1, name, "App")), INDEX, "DSI-1")
        self.assertEqual(kinds(menu), ["window", "other-display", "span", "pair", "action", "pin"])

    def test_nothing_in_the_state(self):
        self.assertEqual(kinds(m.build(self.facts(), None, INDEX, "DSI-1")), ["action", "pin"])


class SpreadOverBoth(unittest.TestCase):
    def test_only_a_new_window_of_that_app(self):
        s = m.Spread(EDITOR, state(window(1, "editor")), INDEX, 100.0, 10)
        self.assertIsNone(s.arrived(state(window(1, "editor"), window(2, "foot")), INDEX))
        self.assertEqual(s.arrived(state(window(1, "editor"), window(3, "editor")), INDEX), 3)
        self.assertFalse(s.over(109.9))
        self.assertTrue(s.over(110.0))


class Place(unittest.TestCase):
    ROOM = (538, 709)

    def test_above_the_dock_and_centred(self):
        x, y, above = m.place((230, 620, 62, 74), (300, 400), self.ROOM)
        self.assertEqual((x, y, above), (111, 620 - m.GAP - 400, True))

    def test_never_over_an_edge_or_the_hinge(self):
        for ax in (0, 200, 480):
            for ay in range(0, 700, 50):
                for size in ((300, 100), (300, 400), (300, 681)):
                    x, y, _above = m.place((ax, ay, 60, 60), size, self.ROOM)
                    self.assertGreaterEqual(min(x, y), m.MARGIN)
                    self.assertLessEqual(x + size[0], 538 - m.MARGIN)
                    self.assertLessEqual(y + size[1], 709 - m.MARGIN)

    def test_below_an_icon_at_the_top(self):
        _x, y, above = m.place((20, 40, 112, 104), (300, 300), self.ROOM)
        self.assertEqual((y, above), (40 + 104 + m.GAP, False))

    def test_more_windows_than_fit_scroll(self):
        self.assertEqual(m.list_height(5, 100, 709), 5 * m.ROW)
        self.assertEqual(m.list_height(9, 100, 709), int(5.5 * m.ROW))
        self.assertEqual(m.list_height(9, 500, 490), int(2.5 * m.ROW))
        self.assertEqual(m.list_height(1, 500, 490), m.ROW)


if __name__ == "__main__":
    unittest.main()
