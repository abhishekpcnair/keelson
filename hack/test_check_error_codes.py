"""Unit tests for hack/check_error_codes.py (#212). Run: python3 -m unittest hack/test_check_error_codes.py"""
import os
import pathlib
import platform
import subprocess
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HACK))
from check_error_codes import check, parse_catalogue, scan_file  # noqa: E402


def section(code, title="Something broke", body=None):
    body = "**Cause.** c.\n\n**Check.** k.\n\n**Fix.** f.\n" if body is None else body
    return f"## {code}: {title}\n\n{body}\n"


GOOD = "# Error codes\n\nIntro, with a placeholder KSN-NNN.\n\n" + section("KSN-001") + section("KSN-002")


class Catalogue(unittest.TestCase):
    def test_good(self):
        sections, errors = parse_catalogue(GOOD)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(sections), ["KSN-001", "KSN-002"])
        self.assertFalse(sections["KSN-001"]["retired"])

    def test_missing_fix(self):
        _, errors = parse_catalogue(section("KSN-001", body="**Cause.** c.\n**Check.** k.\n"))
        self.assertEqual(len(errors), 1)
        self.assertIn("E5", errors[0])
        self.assertIn("**Fix.**", errors[0])

    def test_retired_needs_no_cause_check_fix(self):
        sections, errors = parse_catalogue(section("KSN-001", body="**Retired.** Replaced by KSN-002.\n"))
        self.assertEqual(errors, [])
        self.assertTrue(sections["KSN-001"]["retired"])

    def test_retired_only_at_the_start(self):
        # A section that only mentions **Retired.** is not retired, and still needs Cause/Check/Fix.
        body = "**Cause.** c. Not **Retired.** yet.\n\n**Check.** k.\n\n**Fix.** f.\n"
        sections, errors = parse_catalogue(section("KSN-001", body=body))
        self.assertEqual(errors, [])
        self.assertFalse(sections["KSN-001"]["retired"])
        _, errors = parse_catalogue(section("KSN-001", body="Replaced. **Retired.**\n"))
        self.assertTrue(any("E5" in e for e in errors), errors)

    def test_duplicate(self):
        _, errors = parse_catalogue(section("KSN-001") + section("KSN-001", "again"))
        self.assertTrue(any("E6" in e and "two sections" in e for e in errors), errors)

    def test_order(self):
        _, errors = parse_catalogue(section("KSN-002") + section("KSN-001"))
        self.assertTrue(any("ascending" in e for e in errors), errors)

    def test_malformed_heading(self):
        for heading in ("## KSN-01: short", "## KSN-0001: long", "## KSN-abc: letters", "## KSN 001: space"):
            with self.subTest(heading=heading):
                _, errors = parse_catalogue(heading + "\n\n**Cause.** c. **Check.** k. **Fix.** f.\n")
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("E6", errors[0])

    def test_other_headings_are_ignored(self):
        sections, errors = parse_catalogue("## How to read a code\n\ntext\n" + section("KSN-001"))
        self.assertEqual(errors, [])
        self.assertEqual(list(sections), ["KSN-001"])


class Scan(unittest.TestCase):
    def test_call(self):
        uses, errors = scan_file("x.sh", 'die "$(ksn KSN-004 "timed out")"\n  fail "$(ksn \'KSN-005\' x)"\n')
        self.assertEqual(errors, [])
        self.assertEqual(uses, [("KSN-004", 1), ("KSN-005", 2)])

    def test_stray_code(self):
        uses, errors = scan_file("x.sh", 'echo "KSN-004: timed out"\n')
        self.assertEqual(uses, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("E7", errors[0])

    def test_comment_is_not_a_use(self):
        uses, errors = scan_file("x.sh", "# KSN-004 is printed below\n  # ksn KSN-NNN \"<message>\": the helper\n")
        self.assertEqual((uses, errors), ([], []))

    def test_malformed_call(self):
        uses, errors = scan_file("x.sh", 'die "$(ksn KSN-04 x)"\n')
        self.assertEqual(uses, [])
        self.assertTrue(any("E6" in e for e in errors), errors)


class Repo(unittest.TestCase):
    def make_repo(self, catalogue=GOOD, scripts=None, docs=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        files = {"docs/troubleshooting/codes.md": catalogue}
        files.update(scripts if scripts is not None else {
            "hack/kind-up.sh": 'die "$(ksn KSN-001 "inotify")"\n',
            "tests/e2e/run.sh": 'fail "$(ksn KSN-002 "timeout")"\n',
        })
        files.update(docs or {})
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        return root

    def test_good(self):
        self.assertEqual(check(self.make_repo()), [])

    def test_used_but_not_documented(self):
        root = self.make_repo(scripts={
            "hack/kind-up.sh": 'die "$(ksn KSN-001 a)"\ndie "$(ksn KSN-003 b)"\n',
            "tests/e2e/run.sh": 'fail "$(ksn KSN-002 c)"\n',
        })
        errors = check(root)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E1 KSN-003 is used (hack/kind-up.sh:2)", errors[0])

    def test_documented_but_not_used(self):
        errors = check(self.make_repo(scripts={"hack/kind-up.sh": 'die "$(ksn KSN-001 a)"\n'}))
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E2", errors[0])
        self.assertIn("KSN-002", errors[0])

    def test_retired_unused_is_fine_and_retired_used_fails(self):
        cat = GOOD + section("KSN-003", body="**Retired.** Not printed since v0.2.\n")
        self.assertEqual(check(self.make_repo(catalogue=cat)), [])
        root = self.make_repo(catalogue=cat, scripts={
            "hack/kind-up.sh": 'die "$(ksn KSN-001 a)"\ndie "$(ksn KSN-003 b)"\n',
            "tests/e2e/run.sh": 'fail "$(ksn KSN-002 c)"\n',
        })
        errors = check(root)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E3 KSN-003 is retired", errors[0])

    def test_smoke_test_may_not_use_codes(self):
        root = self.make_repo(scripts={
            "hack/kind-up.sh": 'die "$(ksn KSN-001 a)"\n',
            "tests/e2e/run.sh": 'fail "$(ksn KSN-002 c)"\n',
            "tests/e2e/pipelines.sh": 'fail "$(ksn KSN-002 c)"\n',
        })
        errors = check(root)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E4 tests/e2e/pipelines.sh:1", errors[0])

    def test_golden_and_checker_files_are_not_scanned(self):
        root = self.make_repo(scripts={
            "hack/kind-up.sh": 'die "$(ksn KSN-001 a)"\n',
            "tests/e2e/run.sh": 'fail "$(ksn KSN-002 c)"\n',
            "tests/golden/x/expected.yaml": "KSN-009\n",
            "hack/check_error_codes.py": 'x = "KSN-009"\n',
        })
        self.assertEqual(check(root), [])

    def test_docs_name_only_documented_codes(self):
        root = self.make_repo(docs={
            "docs/quickstart-kind.md": "See KSN-001 and the placeholder KSN-NNN.\n",
            "README.md": "Also KSN-007.\n",
        })
        errors = check(root)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E8 README.md:1: KSN-007", errors[0])

    def test_more_docs_are_scanned(self):
        for rel in ("CONTRIBUTING.md", "CHANGELOG.md", "changes/212.md"):
            with self.subTest(rel=rel):
                errors = check(self.make_repo(docs={rel: "feature: KSN-001 to KSN-007\n"}))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f"E8 {rel}:1: KSN-007", errors[0])

    def test_catalogue_cross_references_outside_code_blocks(self):
        cat = GOOD + "## Add a code\n\nSee KSN-002 and KSN-008.\n\n```sh\ndie \"$(ksn KSN-009 x)\"\n```\n"
        errors = check(self.make_repo(catalogue=cat))
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E8 docs/troubleshooting/codes.md:", errors[0])
        self.assertIn("KSN-008", errors[0])

    def test_makefile_is_scanned(self):
        root = self.make_repo(scripts={
            "hack/kind-up.sh": 'die "$(ksn KSN-001 a)"\n',
            "tests/e2e/run.sh": 'fail "$(ksn KSN-002 c)"\n',
            "Makefile": 'status:\n\t@echo "KSN-001: x"\n',
        })
        errors = check(root)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E7 Makefile:2", errors[0])

    def test_hack_mk_files_are_scanned(self):
        root = self.make_repo(docs={"hack/mk/gate.mk": 'gate:\n\t@echo "KSN-001: x"\n'})
        errors = check(root)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("E7 hack/mk/gate.mk:2", errors[0])

    def test_no_catalogue(self):
        root = self.make_repo()
        (root / "docs/troubleshooting/codes.md").unlink()
        self.assertEqual(len(check(root)), 1)


class Helper(unittest.TestCase):
    def test_ksn_prints_code_message_and_docs_anchor(self):
        out = subprocess.run(
            ["bash", "-c", 'source "$1"; ksn KSN-004 "timed out after 30s"', "_", str(HACK / "lib" / "ksn.sh")],
            check=True, capture_output=True, text=True).stdout
        self.assertEqual(out, "KSN-004: timed out after 30s (docs: docs/troubleshooting/codes.md#ksn-004)")

    @unittest.skipUnless(platform.system() == "Linux", "kind-up checks inotify only on Linux")
    def test_kind_up_prints_ksn_001_for_low_inotify(self):
        # Stub tools on PATH: sysctl reports upstream's #182 values; curl lists --retry-all-errors
        # for kind-up's curl version check (#208); the rest only need to exist.
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = pathlib.Path(tmp)
            stubs = {"sysctl": 'case "$2" in *instances) echo 128 ;; *) echo 524288 ;; esac',
                     "kind": "exit 0", "kubectl": "exit 0", "curl": "echo ' --retry-all-errors'",
                     "docker": "exit 0"}
            for name, body in stubs.items():
                (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
                (bin_dir / name).chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k != "KIND_UP_ALLOW_LOW_INOTIFY"}
            env.update(PATH=f"{bin_dir}:{os.environ['PATH']}", KIND_EXPERIMENTAL_PROVIDER="docker")
            r = subprocess.run([str(HACK / "kind-up.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("error: KSN-001: inotify limits are too low (instances=128, watches=524288)", r.stderr)
        self.assertTrue(r.stderr.rstrip().endswith(
            "create the cluster anyway. (docs: docs/troubleshooting/codes.md#ksn-001)"), r.stderr)


if __name__ == "__main__":
    unittest.main()
