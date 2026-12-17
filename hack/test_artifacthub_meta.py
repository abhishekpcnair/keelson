"""Unit tests for hack/artifacthub_meta.py. Run: python3 -m unittest hack/test_artifacthub_meta.py"""
import io
import contextlib
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

HACK = pathlib.Path(__file__).resolve().parent
ROOT = HACK.parent
sys.path.insert(0, str(HACK))
import artifacthub_meta as am  # noqa: E402

CHART = """apiVersion: v2
name: keelson
version: {version}
appVersion: "26.10.0"
keywords: [kubeflow, argocd]
annotations:
  keelson.io/upstream-manifests-ref: "26.10.0"
"""

CHANGELOG = """# Changelog

## v{version}

Intro paragraph (#1) that is skipped.

### Features

- a feature (#10)
- two issues (#11, #12)

### Fixes

- a fix with `code`: "quotes" and # hash (#13)
- no link here

### Upstream

- bump (#14)

### Docs

- a doc page
  that wraps (#15)

### Known issues

- skipped (#16)

### Not yet verified

These rows are not verified.

- skipped too (#17)

### Moved to v9.9.9

- moved (#18)
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for p in ("docs/assets/logo.svg", "docs/support-matrix.md"):
            (self.tmp / p).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / p).write_text("x")
        (self.tmp / "charts/keelson").mkdir(parents=True)
        (self.tmp / "charts/keelson/values.yaml").write_text(
            "upstream:\n  manifestsRepo: https://github.com/kubeflow/manifests\n")
        (self.tmp / "LICENSE").write_text("Apache License\nVersion 2.0, January 2004\n")
        (self.tmp / am.REPO_FILE).write_text("# comments only\n")
        self.files("0.5.0", CHANGELOG)

    def files(self, version, changelog):
        (self.tmp / am.CHART).write_text(CHART.format(version=version))
        (self.tmp / "CHANGELOG.md").write_text(changelog.format(version=version))

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = am.main(list(args) + ["--root", str(self.tmp)])
        return code, out.getvalue()

    def written(self):
        self.assertEqual(self.run_main("--write")[0], 0)
        return yaml.safe_load((self.tmp / am.CHART).read_text())


class TestChanges(Base):
    def test_kinds_links_and_skips(self):
        c = yaml.safe_load(self.written()["annotations"]["artifacthub.io/changes"])
        self.assertEqual([e["kind"] for e in c], ["added", "added", "fixed", "fixed", "changed", "changed"])
        self.assertEqual(c[0]["description"], "a feature")
        self.assertEqual(c[0]["links"], [{"name": "Issue #10", "url": am.REPO + "/issues/10"}])
        self.assertEqual([l["name"] for l in c[1]["links"]], ["Issue #11", "Issue #12"])
        self.assertNotIn("links", c[3])                     # no (#N), no links
        self.assertEqual(c[5]["description"], "a doc page that wraps")
        text = str(c)
        for skipped in ("Intro", "skipped", "moved"):     # intro, Known issues, Not yet verified, Moved to
            self.assertNotIn(skipped, text)

    def test_yaml_round_trip_with_special_characters(self):
        ann = self.written()["annotations"]
        c = yaml.safe_load(ann["artifacthub.io/changes"])
        self.assertEqual(c[2]["description"], 'a fix with `code`: "quotes" and # hash')
        self.assertEqual(len(yaml.safe_load(ann["artifacthub.io/links"])), 3)

    def test_unknown_heading_fails_by_name(self):
        self.files("0.5.0", CHANGELOG + "\n### Surprises\n\n- x\n")
        code, out = self.run_main("--write")
        self.assertEqual(code, 1)
        self.assertIn("### Surprises", out)

    def test_missing_section_fails_both_modes(self):
        self.files("0.5.0", "# Changelog\n\n## v0.4.0\n\n### Features\n- x\n")
        self.assertEqual(self.run_main("--write")[0], 1)
        self.assertEqual(self.run_main("--check")[0], 1)

    def test_prerelease(self):
        self.files("0.5.0-beta.1", CHANGELOG)
        self.assertEqual(self.written()["annotations"]["artifacthub.io/prerelease"], "true")
        self.files("0.5.0", CHANGELOG)
        self.assertEqual(self.written()["annotations"]["artifacthub.io/prerelease"], "false")


class TestChart(Base):
    def test_write_then_check_and_hand_edit(self):
        self.written()
        self.assertEqual(self.run_main("--check")[0], 0)
        p = self.tmp / am.CHART
        p.write_text(p.read_text().replace("a feature", "a hand edit"))
        code, out = self.run_main("--check")
        self.assertEqual(code, 1)
        self.assertIn("stale", out)

    def test_existing_fields_byte_for_byte_and_idempotent(self):
        before = (self.tmp / am.CHART).read_text()
        self.written()
        once = (self.tmp / am.CHART).read_text()
        self.assertTrue(once.startswith(before + am.MARKER + "\n"))
        meta = yaml.safe_load(once)
        self.assertEqual(meta["appVersion"], "26.10.0")
        self.assertEqual(meta["keywords"], ["kubeflow", "argocd"])
        self.assertEqual(meta["annotations"]["keelson.io/upstream-manifests-ref"], "26.10.0")
        self.written()
        self.assertEqual((self.tmp / am.CHART).read_text(), once)

    def test_urls_pinned_and_under_the_constant(self):
        meta = self.written()
        ann = meta["annotations"]
        urls = [meta["icon"]] + [l["url"] for l in yaml.safe_load(ann["artifacthub.io/links"])]
        urls += [l["url"] for e in yaml.safe_load(ann["artifacthub.io/changes"]) for l in e.get("links", [])]
        upstream = "https://github.com/kubeflow/manifests/tree/26.10.0"
        self.assertIn(upstream, urls)
        for u in urls:
            self.assertNotRegex(u, r"/(main|master|HEAD)/|latest")
            if u != upstream:
                self.assertTrue(u.startswith(am.REPO + "/") or u.startswith(am.RAW + "/"), u)
        self.assertIn("/v0.5.0/", meta["icon"])

    def test_linked_path_must_exist(self):
        (self.tmp / "docs/support-matrix.md").unlink()
        code, out = self.run_main("--write")
        self.assertEqual(code, 1)
        self.assertIn("docs/support-matrix.md", out)

    def test_email_fails_but_sha_pin_passes(self):
        self.files("0.5.0", CHANGELOG.replace("- no link here", "- pin actions/checkout@" + "a" * 40))
        self.assertEqual(self.run_main("--write")[0], 0)
        self.files("0.5.0", CHANGELOG.replace("- no link here", "- ask someone@example.com"))
        code, out = self.run_main("--write")
        self.assertEqual(code, 1)
        self.assertIn("email", out)
        self.files("0.5.0", CHANGELOG)
        (self.tmp / am.REPO_FILE).write_text("# contact me@example.org\n")
        self.assertEqual(self.run_main("--write")[0], 1)

    def test_repository_id(self):
        for text, want in (("repositoryID: not-a-uuid\n", 1),
                           ("repositoryID: 0b4a3e5c-1f2d-4c8b-9a6e-7d5f3c2b1a09\n", 0),
                           ("# repositoryID: later\n", 0),
                           ("owners:\n  - name: x\n", 1)):
            (self.tmp / am.REPO_FILE).write_text(text)
            self.assertEqual(self.run_main("--write")[0], want, text)

    def test_license_and_category(self):
        (self.tmp / "LICENSE").write_text("MIT License\n")
        self.assertEqual(self.run_main("--write")[0], 1)


class TestRepo(unittest.TestCase):
    def test_real_changelog_section_and_chart(self):
        """The real Chart.yaml is current, and helm reads it without the icon INFO line."""
        self.assertEqual(subprocess.run([sys.executable, str(HACK / "artifacthub_meta.py"), "--check",
                                         "--root", str(ROOT)], capture_output=True).returncode, 0)
        if not shutil.which("helm"):
            self.skipTest("helm not installed")
        show = subprocess.run(["helm", "show", "chart", str(ROOT / "charts/keelson")],
                              capture_output=True, text=True, check=True).stdout
        self.assertIn("artifacthub.io/changes", yaml.safe_load(show)["annotations"])
        lint = subprocess.run(["helm", "lint", str(ROOT / "charts/keelson")], capture_output=True, text=True)
        self.assertNotIn("icon is recommended", lint.stdout)


if __name__ == "__main__":
    unittest.main()
