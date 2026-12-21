"""scripts/check-patches: which patches count as changed, and whose findings."""

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(os.path.dirname(HERE), "check-patches")
loader = importlib.machinery.SourceFileLoader("check_patches", PATH)
spec = importlib.util.spec_from_loader("check_patches", loader)
cp = importlib.util.module_from_spec(spec)
loader.exec_module(cp)


def patch(n="1/2", sha="a", title="x: Fix y", at="1,2 +1,3", added="int a;"):
    return (
        f"From {sha * 40} Mon Sep 17 00:00:00 2001\nFrom: A <a@example.org>\n"
        f"Subject: [PATCH {n}] {title}\n\nWhy.\n---\n x.c | 1 +\n\n"
        f"diff --git a/x.c b/x.c\nindex {sha * 7}..{sha * 7} 100644\n--- a/x.c\n+++ b/x.c\n"
        f"@@ -{at} @@ f()\n \n+{added}\n \n-- \n2.4{len(n)}.0\n\n"
    )


class Changed(unittest.TestCase):
    def test_reexport_is_no_change(self):
        new = {"0002-x.patch": patch("002/184", "b", at="9,2 +9,3")}
        self.assertEqual(cp.changed({"0001-x.patch": patch()}, new), [])

    def test_edit_and_new(self):
        old = {"0001-x.patch": patch()}
        edited, new = patch("2/3", added="int b;"), patch("3/3", title="z: New")
        got = cp.changed(old, {"0002-x.patch": edited, "0003-z.patch": new})
        want = [("0002-x.patch", edited, patch()), ("0003-z.patch", new, None)]
        self.assertEqual(got, want)

    def test_message_edit_counts(self):
        new = patch().replace("Why.", "Because.")
        self.assertEqual(len(cp.changed({"a.patch": patch()}, {"a.patch": new})), 1)

    def test_folded_subject(self):
        self.assertEqual(cp.subject(patch(title="x: Fix\n y")), "x: Fix y")


class Findings(unittest.TestCase):
    def test_only_new_ones(self):
        before = [(3, "CHECK:A: a"), (9, "ERROR:B: b")]
        found = [(4, "CHECK:A: a"), (5, "CHECK:A: a"), (9, "ERROR:B: b")]
        self.assertEqual(cp.new_findings(found, before), [(5, "CHECK:A: a")])

    def run_stub(self, body):
        with tempfile.TemporaryDirectory() as d:
            stub = os.path.join(d, "checkpatch.pl")
            with open(stub, "w") as f:
                f.write(body)
            return cp.findings(stub, patch())

    def test_parses_and_runs_outside_the_repository(self):
        got = self.run_stub(
            'die "in git" if -e ".git" || `git ls-files patch 2>/dev/null`;\n'
            'print "patch:7: ERROR:SPACING: a: b\\n";\n'
            'print "total: 1 errors, 0 warnings, 0 checks, 9 lines checked\\n"; exit 1;\n'
        )
        self.assertEqual(got, [(7, "ERROR:SPACING: a: b")])

    def test_a_clean_patch_prints_nothing(self):
        self.assertEqual(self.run_stub("exit 0;\n"), [])

    def test_a_checkpatch_that_dies_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.run_stub('die "broken";\n')


if __name__ == "__main__":
    unittest.main()
