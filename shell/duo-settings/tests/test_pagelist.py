"""The list of pages (duosettings/pagelist.py)."""

import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from duosettings import pagelist as pl  # noqa: E402


def pages():
    """The names in pages.PAGES (read, not imported: no GTK here)."""
    with open(os.path.join(HERE, "..", "duosettings", "pages.py")) as f:
        block = f.read().split("\nPAGES = [", 1)[1].split("]", 1)[0]
    return [n.removesuffix("Page") for n in re.findall(r"\w+", block)]


class Groups(unittest.TestCase):
    def test_every_page_has_one_place(self):
        placed = [name for group in pl.GROUPS for name, _about, _words in group]
        self.assertEqual(sorted(placed), sorted(pages()))
        self.assertTrue(all(about for g in pl.GROUPS for _n, about, _w in g))

    def test_order_and_a_page_nobody_placed(self):
        classes = [type(n, (), {}) for n in ("AboutPage", "NewPage", "SoundPage", "WifiPage")]
        got = [(c.__name__, group) for c, group, _a, _w in pl.ordered(classes)]
        self.assertEqual(got, [("WifiPage", 0), ("SoundPage", 2), ("AboutPage", 5), ("NewPage", 6)])

    def test_ends(self):
        self.assertEqual(
            pl.ends([0, 0, 1, 2, 2, 2]),
            [(True, False), (False, True), (True, True)]
            + [(True, False), (False, False), (False, True)],
        )
        self.assertEqual(pl.ends([]), [])


class Search(unittest.TestCase):
    def test_words(self):
        self.assertTrue(pl.matches("wifi", "Wi-Fi", "Networks"))
        self.assertTrue(pl.matches("Wi-Fi net", "Wi-Fi", "Networks"))
        self.assertTrue(pl.matches("fi", "Wi-Fi"))
        self.assertFalse(pl.matches("work", "Networks"))
        self.assertTrue(pl.matches("", "anything"))
        self.assertTrue(pl.matches("ertesites", "Értesítések"))
        self.assertFalse(pl.matches("wifi pen", "Wi-Fi"))

    def test_common_words_find_their_page(self):
        for query, want in (
            ("colour", "Appearance"), ("pin", "Lock"), ("brightness", "Display"),
            ("tethering", "Hotspot"), ("ringtone", "Sound"), ("monitor", "ExternalDisplay"),
        ):  # fmt: skip
            found = [
                name
                for g in pl.GROUPS
                for name, about, words in g
                if pl.matches(query, about, words)
            ]
            self.assertIn(want, found, query)


if __name__ == "__main__":
    unittest.main()
