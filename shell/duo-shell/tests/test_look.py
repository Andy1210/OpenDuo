"""The look's file, its palettes and its icon shapes (duoshell/look.py)."""

import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from duoshell import look  # noqa: E402

STYLE = os.path.join(os.path.dirname(HERE), "duoshell", "style.css")
SETTINGS_COPY = os.path.join(os.path.dirname(HERE), "..", "duo-settings", "duosettings", "look.py")


class File(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "duo2", "look.conf")

    def test_missing_or_broken_is_the_default(self):
        self.assertEqual(look.load(self.path), look.DEFAULT)
        for text in ("", "palette", "= green", "palette = pink\nicons=\x00\n", "\xff\xfe{]"):
            self.assertEqual(look.parse(text), look.DEFAULT)
        os.makedirs(self.path)  # a directory where the file should be
        self.assertEqual(look.load(self.path), look.DEFAULT)

    def test_bytes_that_are_no_text(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as f:
            f.write(b"\xff\xfe\x00palette\nicons = square\n")
        self.assertEqual(look.load(self.path)["icons"], "square")

    def test_the_style(self):
        os.makedirs(os.path.dirname(self.path))
        scheme = os.path.join(os.path.dirname(self.path), "scheme")
        self.assertFalse(look.is_light(scheme))
        for text, light in (("light\n", True), ("dark\n", False), ("", False), ("lights", False)):
            with open(scheme, "w") as f:
                f.write(text)
            self.assertEqual(look.is_light(scheme), light)

    def test_one_bad_line_spoils_only_itself(self):
        got = look.parse("palette = nosuch\nicons = squircle  # mine\ndock = Shared\n")
        self.assertEqual(
            got,
            {
                "palette": "green",
                "icons": "squircle",
                "dock": "shared",
                "bar": "split",
                "open": "auto",
                "text": "normal",
                "motion": "full",
            },
        )

    def test_a_change_keeps_the_others(self):
        look.save({"palette": "amber"}, self.path)
        look.save({"icons": "none"}, self.path)
        self.assertEqual(
            look.load(self.path),
            {
                "palette": "amber",
                "icons": "none",
                "dock": "same",
                "bar": "split",
                "open": "auto",
                "text": "normal",
                "motion": "full",
            },
        )
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["look.conf"])
        with self.assertRaises(ValueError):
            look.save({"palette": "pink"}, self.path)


class Palettes(unittest.TestCase):
    def test_every_palette_has_every_role(self):
        for table in (look.DARK, look.LIGHT):
            self.assertEqual(tuple(table), look.PALETTES)
            for roles in table.values():
                self.assertEqual(tuple(roles), look.ROLES)
                for value in roles.values():
                    self.assertRegex(value, r"^#[0-9a-f]{6}$")

    def test_text_reads_in_each_palette(self):
        surfaces = ("bg", "sheet", "card", "card_raised", "dock")
        pairs = [(t, s) for t in ("text", "dim", "faint", "danger_text") for s in surfaces]
        pairs += [
            ("text", "card_pressed"),
            ("dim", "card_pressed"),
            ("accent", "bg"),
            ("accent", "card"),
            ("accent", "card_raised"),
            ("on_accent", "accent"),
            ("on_accent_dim", "accent"),
            ("on_danger", "danger"),
        ]
        for name, table in (("dark", look.DARK), ("light", look.LIGHT)):
            for palette, roles in table.items():
                for front, back in pairs:
                    ratio = look.contrast(roles[front], roles[back])
                    self.assertGreaterEqual(
                        ratio, 4.5, "%s %s: %s on %s" % (name, palette, front, back)
                    )

    def test_contrast_is_wcags(self):
        self.assertAlmostEqual(look.contrast("#000000", "#ffffff"), 21.0)
        self.assertAlmostEqual(look.contrast("#777777", "#ffffff"), 4.48, places=2)

    def test_the_stylesheet_names_only_roles(self):
        with open(STYLE) as f:
            style = f.read()
        used = set(re.findall(r"@sd_([a-z_]+)", style))
        self.assertLessEqual(used, set(look.ROLES) | {"wall_text", "wall_edge"})
        for palette in look.PALETTES:
            css = look.css(palette) + look.wall_css(palette)
            for role in used:
                self.assertIn("@define-color sd_%s " % role, css)

    def test_the_compositor_has_the_same_colours(self):
        with open(
            os.path.join(HERE, "..", "..", "..", "compositor", "duo-wc", "src", "look.rs")
        ) as f:
            source = f.read()
        for table, light in ((look.DARK, "false"), (look.LIGHT, "true")):
            for palette, roles in table.items():
                for role in ("accent", "bg"):
                    arm = "(Palette::%s, %s) => 0x%s," % (palette.title(), light, roles[role][1:])
                    self.assertIn(arm, source)

    def test_the_words_on_the_wallpaper(self):
        for palette in look.PALETTES:
            self.assertIn(look.DARK[palette]["text"], look.wall_css(palette))
            self.assertIn(look.LIGHT[palette]["text"], look.wall_css(palette, True))

    def test_an_unknown_palette_is_the_default(self):
        self.assertEqual(look.colours("pink"), look.DARK["green"])


class Shapes(unittest.TestCase):
    def test_the_icon_stays_on_its_plate(self):
        for size in (36, 40, 52, 62, 130, 155):
            for shape in look.SHAPES:
                inner = look.icon_size(shape, size)
                self.assertEqual((size - inner) % 2, 0)
                self.assertLess(inner, size)
            # the bare icon is the largest
            self.assertEqual(max(look.SHAPES, key=lambda s: look.icon_size(s, size)), "none")
        # A square icon's corner is inside the circle.
        self.assertLess(look.ICON_SHARE["circle"], 2**-0.5)

    def test_a_squircle_is_a_superellipse(self):
        pts = look.superellipse(100)
        for x, y in pts:
            self.assertAlmostEqual(abs(x / 50 - 1) ** 4 + abs(y / 50 - 1) ** 4, 1.0, places=6)
        # It touches the middle of each side and bulges past the circle.
        self.assertAlmostEqual(max(p[0] for p in pts), 100)
        self.assertAlmostEqual(min(p[1] for p in pts), 0)
        far = max(((x - 50) ** 2 + (y - 50) ** 2) ** 0.5 for x, y in pts)
        self.assertGreater(far, 58)
        self.assertLess(far, 50 * 2**0.5)

    def test_corners(self):
        self.assertEqual(look.corner("circle", 60), 30)
        self.assertEqual(look.corner("square", 60), 0)
        self.assertTrue(0 < look.corner("rounded", 60) < 30)
        self.assertIsNone(look.corner("squircle", 60))
        self.assertIsNone(look.corner("none", 60))


class Copies(unittest.TestCase):
    def test_the_text_size(self):
        rules = ".a { font-size: 14px; }\n.b { font-size: 60px; min-height: 40px; }"
        self.assertEqual(look.scaled(rules, "normal"), rules)
        larger = look.scaled(rules, "larger")
        self.assertIn("font-size: 18.2px", larger)
        self.assertIn("font-size: 65.4px; min-height: 40px", larger)

    def test_settings_has_the_same_files(self):
        for name in ("look.py", "plate.py"):
            mine = os.path.join(os.path.dirname(HERE), "duoshell", name)
            theirs = os.path.join(os.path.dirname(SETTINGS_COPY), name)
            with open(mine, "rb") as a, open(theirs, "rb") as b:
                self.assertEqual(a.read(), b.read(), "%s differs from Settings'" % name)


if __name__ == "__main__":
    unittest.main()
