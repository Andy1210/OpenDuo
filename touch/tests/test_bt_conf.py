# SPDX-License-Identifier: Apache-2.0
"""duo2-bt-conf: bluetoothd's main.conf with LE privacy.  touch/tests/run.sh"""

import contextlib
import importlib.machinery
import importlib.util
import io
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "..", "..", "rootfs", "overlay", "usr", "local", "sbin", "duo2-bt-conf")
loader = importlib.machinery.SourceFileLoader("duo2_bt_conf", PATH)
spec = importlib.util.spec_from_loader("duo2_bt_conf", loader)
conf = importlib.util.module_from_spec(spec)
loader.exec_module(conf)
REAL = {name: getattr(conf, name) for name in ("MARK", "PEND")}


class WithPrivacy(unittest.TestCase):
    def test_added_to_general(self):
        out = conf.with_privacy("[General]\n#Privacy = off\nName = x\n[Policy]\nAutoEnable=true\n")
        self.assertLess(out.index("\nPrivacy = device\n"), out.index("Name = x"))
        self.assertIn("[Policy]\nAutoEnable=true\n", out)

    def test_no_general(self):
        for text in ("", "[Policy]\nAutoEnable=true\n"):
            self.assertTrue(conf.with_privacy(text).startswith(text))
            self.assertTrue(conf.with_privacy(text).endswith("Privacy = device\n"))
            self.assertIn("[General]\n", conf.with_privacy(text))

    def test_the_users_own_setting_stays(self):
        for v in ("off", "limited-device"):
            text = "[General]\nPrivacy=%s\n" % v
            self.assertEqual(conf.with_privacy(text), text)

    def test_the_identity_key(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("00:11:22:33:44:55", "00:11:22:33:44:66", "cache"):
                os.mkdir(os.path.join(d, name))
            old = os.path.join(d, "00:11:22:33:44:66", "identity")
            with open(old, "w") as f:
                f.write("kept")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(conf.make_irks(d), 1)
            new = os.path.join(d, "00:11:22:33:44:55", "identity")
            with open(new) as f:
                self.assertRegex(f.read(), r"^\[General\]\nIdentityResolvingKey=[0-9a-f]{32}\n$")
            self.assertEqual(os.stat(new).st_mode & 0o777, 0o600)
            with open(old) as f:
                self.assertEqual(f.read(), "kept")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(conf.make_irks(d), 0)

    def test_an_identity_file_without_a_key_is_told(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "00:11:22:33:44:55"))
            path = os.path.join(d, "00:11:22:33:44:55", "identity")
            for text, told in (
                ("", True),
                ("[General]\nIdentityResolvingKey=%s\n" % ("0a" * 16), False),
            ):
                with open(path, "w") as f:
                    f.write(text)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(conf.make_irks(d), 0)
                self.assertEqual("holds no key" in err.getvalue(), told)
                self.assertNotIn("0a0a", err.getvalue())
                with open(path) as f:
                    self.assertEqual(f.read(), text)


class Main(unittest.TestCase):
    """main() on made-up files."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, path in (
            ("SOURCE", "main.conf"),
            ("TARGET", "run/main.conf"),
            ("MARK", "le-privacy"),
            ("PEND", "duo2-pend"),
            ("STORAGE", "bluetooth"),
        ):
            self.addCleanup(setattr, conf, name, getattr(conf, name))
            setattr(conf, name, os.path.join(tmp.name, path))
        self.adapter = os.path.join(conf.STORAGE, "00:11:22:33:44:55")
        os.makedirs(self.adapter)
        self.write(conf.SOURCE, b"[General]\nName = x\n")
        self.write(conf.MARK, b"")
        self.write(conf.PEND, b'PRIVACY_MARK = "%s"\n' % conf.MARK.encode())

    def write(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def run_main(self):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            conf.main()
        with open(conf.TARGET, "rb") as f:
            return f.read()

    def has_key(self):
        return os.path.exists(os.path.join(self.adapter, "identity"))

    def test_with_a_pen(self):
        self.assertIn(b"\nPrivacy = device\n", self.run_main())
        self.assertTrue(self.has_key())

    def test_without_a_pen(self):
        os.unlink(conf.MARK)
        self.assertEqual(self.run_main(), b"[General]\nName = x\n")
        self.assertFalse(self.has_key())

    def test_a_rolled_back_pend_gets_no_privacy(self):
        self.write(conf.PEND, b"a duo2-pend from before LE privacy\n")
        self.assertEqual(self.run_main(), b"[General]\nName = x\n")
        self.assertFalse(self.has_key())
        os.unlink(conf.PEND)
        self.assertNotIn(b"Privacy", self.run_main())

    def test_the_installed_pend_names_the_mark(self):
        for name in ("MARK", "PEND"):
            setattr(conf, name, REAL[name])
        with open(os.path.join(os.path.dirname(PATH), "duo2-pend"), "rb") as f:
            self.assertIn(b'PRIVACY_MARK = "%s"' % conf.MARK.encode(), f.read())
        self.assertEqual(os.path.basename(conf.PEND), "duo2-pend")

    def test_no_main_conf(self):
        os.unlink(conf.SOURCE)
        self.assertIn(b"Privacy = device\n", self.run_main())
        os.unlink(conf.MARK)
        self.assertEqual(self.run_main(), b"")

    def test_a_main_conf_that_is_not_utf8(self):
        text = b"[General]\nName = caf\xe9\nPrivacy = off\n"
        self.write(conf.SOURCE, text)
        self.assertEqual(self.run_main(), text)


if __name__ == "__main__":
    unittest.main()
