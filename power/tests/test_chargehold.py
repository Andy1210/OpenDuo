"""duo2-charge-hold: status, on / off, apply against a made-up sysfs file
(python3 -m unittest discover -s tests, from power/)."""

import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "duo2-charge-hold")


class Tree:
    def __init__(self, types="[Standard] Long_Life", remembered=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.types = os.path.join(self.tmp.name, "charge_types")
        self.file = os.path.join(self.tmp.name, "charge-hold")
        if types is not None:
            with open(self.types, "w") as f:
                f.write(types + "\n")
        if remembered is not None:
            with open(self.file, "w") as f:
                f.write(remembered + "\n")

    def run(self, *args):
        env = dict(os.environ, DUO2_CHARGE_TYPES=self.types, DUO2_CHARGE_HOLD_FILE=self.file)
        r = subprocess.run(["sh", SCRIPT, *args], env=env, capture_output=True, text=True)
        return r.returncode, r.stdout.strip()

    def kernel(self, text):
        with open(self.types, "w") as f:
            f.write(text + "\n")

    def remembered(self):
        with open(self.file) as f:
            return f.read().strip()


class ChargeHoldTest(unittest.TestCase):
    def test_status_spellings(self):
        t = Tree()
        for text, want in (
            ("[Standard] Long_Life", "off"),
            ("Standard [Long_Life]", "on"),
            ("Standard [Long Life]", "on"),
            ("[Standard] Long Life", "off"),
            ("[Fast]", "unsupported"),
        ):
            t.kernel(text)
            self.assertEqual(t.run("status"), (0, want), text)
        self.assertEqual(Tree(types=None).run("status"), (0, "unsupported"))

    def test_on_off_remembered(self):
        t = Tree()
        self.assertEqual(t.run("on")[0], 0)
        with open(t.types) as f:
            self.assertEqual(f.read().strip(), "Long_Life")
        self.assertEqual(t.remembered(), "on")
        t.kernel("Standard [Long_Life]")
        self.assertEqual(t.run("off")[0], 0)  # (a plain file does not re-render the list)
        with open(t.types) as f:
            self.assertEqual(f.read().strip(), "Standard")
        self.assertEqual(t.remembered(), "off")

    def test_apply_reapplies_remembered(self):
        t = Tree(remembered="on")
        self.assertEqual(t.run("apply")[0], 0)
        with open(t.types) as f:
            self.assertEqual(f.read().strip(), "Long_Life")
        t = Tree()  # nothing remembered: nothing written
        t.kernel("[Standard] Long_Life")
        self.assertEqual(t.run("apply")[0], 0)
        with open(t.types) as f:
            self.assertEqual(f.read().strip(), "[Standard] Long_Life")
        self.assertEqual(Tree(remembered="junk").run("apply")[0], 0)

    def test_usage(self):
        self.assertEqual(Tree().run("frobnicate")[0], 2)


if __name__ == "__main__":
    unittest.main()
