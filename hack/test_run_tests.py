"""Unit tests for hack/run_tests.py. Run: python3 -m unittest hack/test_run_tests.py"""
import pathlib
import subprocess
import sys
import tempfile
import unittest

RUNNER = pathlib.Path(__file__).resolve().parent / "run_tests.py"
PASS = "import unittest\nclass T(unittest.TestCase):\n    def test(self): pass\n"
FAIL = PASS.replace("pass", "self.fail()")


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = pathlib.Path(tmp.name)
        self.write("Makefile", "verify: mid ## all\nverify: $(VERIFY_EXTRA)\nmid: other\n\nother: dep ## x\n\t@python3 -m unittest hack/test_slow.py\n\nempty:\n\t# hack/test_slow.py\n")
        self.write("hack/tests_run_elsewhere.txt", "# comment\nhack/test_slow.py other\n")
        self.write("hack/test_slow.py", FAIL)
        self.write("hack/test_a.py", PASS)

    def write(self, name, text, mode=0o644):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)

    def run_it(self):
        r = subprocess.run([sys.executable, RUNNER, "--repo", self.repo], capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def test_new_files_run_and_listed_file_is_skipped(self):
        self.write("tests/e2e/test_new.py", PASS)
        self.write("tests/e2e/test_new.sh", "#!/bin/sh\necho shell-ran\n", 0o755)
        code, out, err = self.run_it()
        self.assertEqual(code, 0, err)
        for text in ("== hack/test_a.py", "== tests/e2e/test_new.py", "shell-ran", "ran 3 test files, 1 run by other targets"):
            self.assertIn(text, out)
        self.assertNotIn("test_slow", out)

    def test_failure_fails_and_the_rest_still_runs(self):
        self.write("hack/test_a.py", FAIL)
        self.write("hack/test_b.sh", "#!/bin/sh\nexit 3\n", 0o755)
        self.write("hack/test_c.sh", "#!/bin/sh\n")  # not executable
        self.write("hack/test_d.sh", "#!/bin/sh\necho d-ran\n", 0o755)
        code, out, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("d-ran", out)
        for name in ("a.py", "b.sh", "c.sh"):
            self.assertIn(f"FAILED hack/test_{name}", err)

    def test_bad_list_lines_fail(self):
        for line, want in (("hack/test_gone.py other", "does not exist"),
                           ("hack/test_a.py other", "does not run hack/test_a.py"),
                           ("hack/test_slow.py empty", "does not run"),
                           ("hack/test_slow.py nope", "does not run"),
                           ("hack/test_slow.py", "want '<file> <target>'")):
            with self.subTest(line=line):
                self.write("hack/tests_run_elsewhere.txt", line + "\n")
                code, _, err = self.run_it()
                self.assertEqual(code, 1)
                self.assertIn(want, err)

    def test_target_in_hack_mk_counts(self):
        self.write("hack/mk/gate.mk", "VERIFY_EXTRA += gate\ngate:\n\tpython3 -m unittest hack/test_a.py\n")
        self.write("hack/test_b.py", PASS)
        self.write("hack/tests_run_elsewhere.txt", "hack/test_slow.py other\nhack/test_a.py gate\n")
        code, out, err = self.run_it()
        self.assertEqual(code, 0, err)
        self.assertIn("ran 1 test files, 2 run by other targets", out)

    def test_target_that_verify_does_not_reach_fails(self):
        self.write("hack/tests_run_elsewhere.txt", "hack/test_slow.py other\nhack/test_a.py gate\n")
        self.write("hack/test_b.py", PASS)
        gate = "gate:\n\tpython3 -m unittest hack/test_a.py\n"
        for extra in ("", "# VERIFY_EXTRA += gate\n", "VERIFY_EXTRA += gate2 # gate\n"):
            with self.subTest(extra=extra):
                self.write("hack/mk/gate.mk", extra + gate)
                code, _, err = self.run_it()
                self.assertEqual(code, 1)
                self.assertIn("make verify does not reach target 'gate', so hack/test_a.py never runs", err)
                self.assertNotIn("'other'", err)  # reached through the prerequisite mid

    def test_verify_extra_counts_only_when_verify_uses_it(self):
        self.write("hack/mk/gate.mk", "VERIFY_EXTRA += gate\ngate:\n\tpython3 -m unittest hack/test_slow.py\n")
        self.write("hack/tests_run_elsewhere.txt", "hack/test_slow.py gate\n")
        self.assertEqual(self.run_it()[0], 0)
        makefile = self.repo / "Makefile"
        makefile.write_text(makefile.read_text().replace("verify: $(VERIFY_EXTRA)\n", ""))
        self.assertEqual(self.run_it()[0], 1)

    def test_verify_extra_may_only_be_appended_to(self):  # #389
        for line in ("VERIFY_EXTRA := gate", "VERIFY_EXTRA = gate", "VERIFY_EXTRA ?= gate", "override VERIFY_EXTRA = gate",
                     "verify: VERIFY_EXTRA = gate", "VERIFY_EXTRA := $(VERIFY_EXTRA) gate"):
            with self.subTest(line=line):
                self.write("hack/mk/gate.mk", f"# VERIFY_EXTRA := x\n{line}\ngate:\n\ttrue\n")
                code, _, err = self.run_it()
                self.assertEqual(code, 1)
                self.assertIn(f"hack/mk/gate.mk:2: want 'VERIFY_EXTRA += <target>', got '{line}'", err)
        self.write("hack/mk/gate.mk", "VERIFY_EXTRA+=gate\ngate:\n\techo VERIFY_EXTRA = x\nshow: $(VERIFY_EXTRA)\n")
        self.assertEqual(self.run_it()[0], 0)

    def test_no_tests_fails(self):
        (self.repo / "hack/test_a.py").unlink()
        self.assertEqual(self.run_it()[0], 1)


if __name__ == "__main__":
    unittest.main()
