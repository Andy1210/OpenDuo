import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from duoshell import mediamodel as m


def made(name="a", status="Playing", title="Song", **props):
    meta = {"xesam:title": title, "xesam:artist": ["Ann", "Bob"]}
    given = {"PlaybackStatus": status, "Metadata": meta, "CanPause": True, "CanGoNext": True}
    given.update(props)
    return m.player(name, {"Identity": "Player"}, given)


class Player(unittest.TestCase):
    def test_facts(self):
        p = made()
        self.assertEqual((p["title"], p["artist"]), ("Song", "Ann, Bob"))
        self.assertTrue(p["toggle"] and p["next"])
        self.assertFalse(p["previous"])

    def test_one_that_cannot_be_controlled_has_no_buttons(self):
        p = made(CanControl=False)
        self.assertFalse(p["toggle"] or p["next"] or p["previous"])

    def test_words_are_one_short_line(self):
        self.assertEqual(m.text("a\n\x1b[1m  b"), "a [1m b")
        self.assertEqual(len(m.text("x" * 500)), m.MAX_TEXT)
        self.assertEqual(m.text(5), "")
        self.assertEqual(m.text(["a", 3, " "]), "a")

    def test_only_a_file_is_a_cover(self):
        self.assertEqual(m.cover("file:///tmp/a%20b.png"), "/tmp/a b.png")
        for url in (
            "https://x.example/a.png",
            "file://host/a",
            "file:a.png",
            None,
            "file:///a%00b",
        ):
            self.assertIsNone(m.cover(url), url)

    def test_broken_metadata(self):
        p = m.player("a", {}, {"Metadata": 3, "PlaybackStatus": "Playing"})
        self.assertFalse(m.wanted(p))

    def test_a_file_without_tags_goes_by_the_apps_name(self):
        props = {"Metadata": {}, "PlaybackStatus": "Playing"}
        p = m.player("a", {"Identity": "Amberol"}, props)
        self.assertTrue(m.wanted(p))
        self.assertEqual(m.lock_message(p)["title"], "Amberol")
        props["PlaybackStatus"] = "Stopped"
        self.assertFalse(m.wanted(m.player("a", {"Identity": "Amberol"}, props)))


class Front(unittest.TestCase):
    def pick(self, *players, order=()):
        p = m.front({x["name"]: x for x in players}, order)
        return p and p["name"]

    def test_who_is_shown(self):
        a, b = made("a"), made("b")
        self.assertEqual(self.pick(a, b, order=["b", "a"]), "a")
        self.assertEqual(self.pick(a, b, order=["a", "b"]), "b")
        paused = made("b", "Paused")
        self.assertEqual(self.pick(a, paused, order=["a", "b"]), "a")
        self.assertEqual(self.pick(made("a", "Paused"), paused, order=["b", "a"]), "a")

    def test_nobody(self):
        self.assertIsNone(self.pick())
        self.assertIsNone(self.pick(made(status="Stopped")))
        self.assertIsNone(m.lock_message(None))


class Lock(unittest.TestCase):
    def test_there_and_back(self):
        line = json.dumps({"card": None, "media": m.lock_message(made())})
        told, card = m.parse_message(line)
        self.assertTrue(told)
        self.assertEqual(card["can"], ["toggle", "next"])
        self.assertTrue(card["playing"])
        self.assertEqual(m.parse_message('{"media":null}'), (True, None))
        self.assertEqual(m.parse_message('{"card":null}'), (False, None))
        self.assertEqual(m.parse_message("x"), (False, None))

    def test_only_its_buttons_come_back(self):
        self.assertEqual(m.parse_action('{"media":"next"}'), "next")
        for line in ('{"media":"Quit"}', '{"media":["next"]}', "[]", "x", '{"do":"accept"}'):
            self.assertIsNone(m.parse_action(line), line)

    def test_it_fits_and_covers_nothing(self):
        from duoshell import emergencymodel

        for w, h in ((538, 757), (757, 538)):
            for pin in (True, False):
                lay = m.lock_layout(w, h, pin)
                x, y, bw, bh = lay["box"]
                self.assertTrue(x >= 8 and x + bw <= w - 8 and y + bh <= h)
                self.assertGreater(lay["text"][1], 120)
                for _a, cx, cy, r in lay["buttons"]:
                    self.assertTrue(x < cx - r and cx + r < x + bw and y < cy - r < cy + r < y + bh)
                ecx, ecy, ew, eh = emergencymodel.button(w, h, pin)
                apart = (
                    abs(ecx - x - bw / 2) >= (ew + bw) / 2 or abs(ecy - y - bh / 2) >= (eh + bh) / 2
                )
                self.assertTrue(apart, (w, h, pin))
                if pin:
                    keys = m.keypad(w, h, lay["down"])
                    for _k, cx, cy, r in keys:
                        self.assertGreater(r, 28)
                        self.assertTrue(
                            cx + r < x or cx - r > x + bw or cy - r > y + bh, (w, h, _k)
                        )
                        self.assertTrue(
                            cy + r < ecy - eh / 2 or abs(cx - ecx) > r + ew / 2, (w, h, _k)
                        )

    def test_a_button_that_does_nothing_is_not_pressed(self):
        lay = m.lock_layout(538, 757, True)
        card = m.lock_message(made())
        at = {a: (x, y) for a, x, y, _r in lay["buttons"]}
        self.assertEqual(m.button_at(lay, card, *at["toggle"]), "toggle")
        self.assertIsNone(m.button_at(lay, card, *at["previous"]))
        self.assertIsNone(m.button_at(lay, card, 30, 30))


if __name__ == "__main__":
    unittest.main()
