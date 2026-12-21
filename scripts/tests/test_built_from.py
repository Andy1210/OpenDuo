"""scripts/lib/built-from.sh (what a built part was built from) in a small made-up
repository, and scripts/lib/stage-components.sh's use of it and of
scripts/lib/withheld.list: python3 -m unittest discover -s tests (from scripts/)."""

import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
LIB = os.path.join(REPO, "scripts", "lib")


def git(repo, *args):
    subprocess.run(
        ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
        check=True,
        capture_output=True,
    )


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(data)


def withheld():
    out = []
    with open(os.path.join(LIB, "withheld.list")) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(line)
    return out


class BuiltFrom(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.r = self.tmp.name
        os.makedirs(os.path.join(r, "scripts", "lib"))
        shutil.copy2(os.path.join(LIB, "built-from.sh"), os.path.join(r, "scripts", "lib"))
        write(os.path.join(r, ".gitignore"), "out/\n")
        for f in ("duo2-touchd.cpp", "autobond.h", "liblog-stderr.c", "build-touchd.sh"):
            write(os.path.join(r, "touch", f), f + "\n")
        write(os.path.join(r, "touch", "README.md"), "not a source\n")
        write(os.path.join(r, "sensors", "Dockerfile"), "FROM x\n")
        write(os.path.join(r, "sensors", "patches", "a.patch"), "a\n")
        write(os.path.join(r, "scripts", "build-sensors.sh"), "#!/bin/sh\n")
        git(r, "init", "-q")
        git(r, "add", "-A")
        git(r, "commit", "-q", "-m", "one")

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *args, release=False):
        env = dict(os.environ)
        env.pop("OPENDUO_RELEASE", None)
        if release:
            env["OPENDUO_RELEASE"] = "1"
        return subprocess.run(
            [os.path.join(self.r, "scripts", "lib", "built-from.sh"), *args],
            capture_output=True,
            text=True,
            env=env,
        )

    def build(self, part="touchd"):
        """What a build script does: the record first, the outputs, then write."""
        rec = self.run_tool("sources", part)
        self.assertEqual(rec.returncode, 0, rec.stderr)
        if part == "touchd":
            write(os.path.join(self.r, "out", "touchd", "duo2-touchd"), "binary\n")
            write(os.path.join(self.r, "out", "touchd", "liblog-stderr.so"), "shim\n")
        else:
            write(os.path.join(self.r, "out", "duo2-sensors-bin", "usr", "bin", "x"), "x\n")
        w = self.run_tool("write", part, rec.stdout.rstrip("\n"))
        self.assertEqual(w.returncode, 0, w.stderr)

    def check(self, part="touchd", release=False):
        return self.run_tool("check", part, release=release)

    def test_a_fresh_build_matches(self):
        self.build()
        self.assertEqual(self.check().returncode, 0)
        self.assertEqual(self.check(release=True).returncode, 0)
        with open(os.path.join(self.r, "out", "touchd", "duo2-touchd.built-from")) as f:
            rec = f.read()
        self.assertIn("dirty no\n", rec)
        self.assertRegex(rec, r"(?m)^outputs [0-9a-f]{64}$")

    def test_a_missing_or_unrecorded_part(self):
        c = self.check()
        self.assertEqual(c.returncode, 1)
        self.assertIn("touch/build-touchd.sh", c.stderr)
        write(os.path.join(self.r, "out", "touchd", "duo2-touchd"), "binary\n")
        write(os.path.join(self.r, "out", "touchd", "liblog-stderr.so"), "shim\n")
        c = self.check()
        self.assertEqual(c.returncode, 1)
        self.assertIn("no record", c.stderr)

    def test_changed_sources_make_it_stale(self):
        self.build()
        write(os.path.join(self.r, "touch", "autobond.h"), "changed\n")
        c = self.check()
        self.assertEqual(c.returncode, 1)
        self.assertIn("other sources", c.stderr)
        # committed: still not what the binary was built from
        git(self.r, "commit", "-q", "-a", "-m", "two")
        self.assertEqual(self.check().returncode, 1)
        self.build()
        self.assertEqual(self.check(release=True).returncode, 0)

    def test_a_new_untracked_source_counts(self):
        self.build()
        write(os.path.join(self.r, "touch", "new.h"), "new\n")
        self.assertEqual(self.check().returncode, 1)

    def test_other_files_do_not(self):
        self.build()
        write(os.path.join(self.r, "touch", "README.md"), "changed\n")
        write(os.path.join(self.r, "touch", "tests", "t.h"), "a test, not a source\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", "docs")
        self.assertEqual(self.check().returncode, 0)

    def test_an_output_copied_over_the_build(self):
        self.build()
        write(os.path.join(self.r, "out", "touchd", "duo2-touchd"), "another binary\n")
        c = self.check()
        self.assertEqual(c.returncode, 1)
        self.assertIn("not the build its record names", c.stderr)

    def test_uncommitted_sources_are_no_release(self):
        write(os.path.join(self.r, "touch", "autobond.h"), "work in progress\n")
        self.build()
        self.assertEqual(self.check().returncode, 0)
        c = self.check(release=True)
        self.assertEqual(c.returncode, 1)
        self.assertIn("uncommitted", c.stderr)

    def test_a_tree_output_and_its_record_beside_it(self):
        self.build("sensors")
        self.assertTrue(os.path.exists(os.path.join(self.r, "out", "duo2-sensors-bin.built-from")))
        self.assertEqual(self.check("sensors").returncode, 0)
        write(os.path.join(self.r, "out", "duo2-sensors-bin", "usr", "bin", "x"), "y\n")
        self.assertEqual(self.check("sensors").returncode, 1)

    def test_a_record_of_another_part_is_refused(self):
        rec = self.run_tool("sources", "touchd").stdout
        self.assertEqual(self.run_tool("write", "sensors", rec).returncode, 2)
        self.assertEqual(self.run_tool("check", "nothing").returncode, 2)


class Staging(unittest.TestCase):
    """stage-components.sh: withheld files are never staged; ALLOW_STALE is for test
    builds only."""

    def stage(self, out, *components, **env):
        e = dict(os.environ)
        e.pop("OPENDUO_RELEASE", None)
        e.pop("ALLOW_STALE", None)
        e.update(env)
        return subprocess.run(
            [os.path.join(LIB, "stage-components.sh"), out, *components],
            capture_output=True,
            text=True,
            env=e,
        )

    def test_withheld_files_are_not_staged(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.stage(d, "touch", "devmode", ALLOW_STALE="1")
            self.assertEqual(p.returncode, 0, p.stderr)
            staged = {
                "touch/tools/": os.path.join(d, "touch", "tools"),
                "devmode/": os.path.join(d, "devmode"),
            }
            checked = 0
            for path in withheld():
                for prefix, dest in staged.items():
                    if path.startswith(prefix):
                        checked += 1
                        self.assertFalse(
                            os.path.exists(os.path.join(dest, path[len(prefix) :])), path
                        )
            self.assertGreater(checked, 0)
            # the tools the export keeps are staged
            self.assertTrue(os.path.exists(os.path.join(d, "touch", "tools", "pen-test.py")))
            self.assertTrue(os.path.exists(os.path.join(d, "devmode", "devtools.list")))

    def test_allow_stale_is_no_release(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.stage(d, "devmode", ALLOW_STALE="1", OPENDUO_RELEASE="1")
            self.assertEqual(p.returncode, 2)
            self.assertIn("release", p.stderr)

    def test_every_withheld_path_is_in_the_repository(self):
        """A stale line would hide nothing and say nothing (the public export has none of
        them: nothing to check there)."""
        there = [p for p in withheld() if os.path.exists(os.path.join(REPO, p))]
        if not there:
            self.skipTest("the public export: no withheld file")
        self.assertEqual(there, withheld())


if __name__ == "__main__":
    unittest.main()
