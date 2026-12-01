"""Unit tests for hack/upgrade_check.py (#191). Run: python3 -m unittest hack/test_upgrade_check.py"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import upgrade_check as u  # noqa: E402

NOTES = """# Upgrade Keelson

Removed Application `outside-notes`: not under Notes per release.

## Notes per release

### v0.1.0-alpha.1 to v0.1.0

- Removed Application `old-step` (#1)

### v0.1 to v0.2

- Removed Application `foo`: replaced by `bar` (#123)

### Unreleased

- Removed Application `next` (#2)

## After an upgrade

- Removed Application `after-notes`
"""


def obj(kind, name, uid, ns="", deleting=None, owners=()):
    return {"kind": kind, "namespace": ns, "name": name, "uid": uid, "deletionTimestamp": deleting,
            "ownerReferences": list(owners)}


class FromTag(unittest.TestCase):
    TAGS = ["v0.1.0-alpha.1", "v0.1.0", "v0.2.0", "v0.2.1", "v0.3.0-rc.1", "v0.10.0", "notes", "0.2.5"]

    def test_newest_not_above_chart(self):
        self.assertEqual(u.from_tag(self.TAGS, "0.2.1"), "v0.2.1")
        self.assertEqual(u.from_tag(self.TAGS, "0.3.0"), "v0.2.1")
        self.assertEqual(u.from_tag(self.TAGS, "0.10.0"), "v0.10.0")   # numeric, not text order

    def test_prerelease_skipped(self):
        self.assertEqual(u.from_tag(self.TAGS, "0.4.0"), "v0.2.1")   # not v0.3.0-rc.1
        self.assertIsNone(u.from_tag(["v0.1.0-alpha.1"], "0.1.0"))

    def test_tag_above_chart_skipped(self):
        self.assertEqual(u.from_tag(self.TAGS, "0.2.0-alpha.1"), "v0.1.0")
        self.assertIsNone(u.from_tag(["v0.2.0"], "0.1.0"))

    def test_no_tag(self):
        self.assertIsNone(u.from_tag([], "0.1.0"))
        with self.assertRaises(ValueError):
            u.from_tag(self.TAGS, "main")


class Snapshot(unittest.TestCase):
    def test_list_and_object(self):
        pvc = {"kind": "PersistentVolumeClaim", "metadata": {
            "name": "data", "namespace": "kubeflow", "uid": "u1", "deletionTimestamp": "2026-01-01T00:00:00Z",
            "ownerReferences": [{"kind": "StatefulSet", "name": "db"}]}}
        crd = {"kind": "CustomResourceDefinition", "metadata": {"name": "profiles.kubeflow.org", "uid": "u2"}}
        got = u.snapshot([{"kind": "List", "items": [pvc]}, crd, {"kind": "ProfileList", "items": []}])
        self.assertEqual(got, [obj("CustomResourceDefinition", "profiles.kubeflow.org", "u2"),
                               obj("PersistentVolumeClaim", "data", "u1", "kubeflow",
                                   "2026-01-01T00:00:00Z", ["StatefulSet/db"])])


class Notes(unittest.TestCase):
    def test_sections(self):
        self.assertEqual(u.noted_removals(NOTES, "v0.1.0"), {"foo", "next"})
        self.assertEqual(u.noted_removals(NOTES, "v0.1.0-alpha.1"), {"old-step", "foo", "next"})
        self.assertEqual(u.noted_removals(NOTES, "v0.2.0"), {"next"})


class Compare(unittest.TestCase):
    def run_compare(self, before, after, notes=NOTES, frm="v0.1.0"):
        fails, infos, _ = u.compare(before, after, frm, notes)
        return fails, infos

    def test_unchanged_passes(self):
        objs = [obj(k, "x", k) for k in u.KEPT + ("Application",)]
        self.assertEqual(self.run_compare(objs, objs), ([], []))

    def test_each_kept_kind_gone_or_new_uid(self):
        for kind in u.KEPT:
            with self.subTest(kind=kind):
                fails, _ = self.run_compare([obj(kind, "x", "1", "ns")], [])
                self.assertEqual(fails, [f"{kind} ns/x: gone"])
                fails, _ = self.run_compare([obj(kind, "x", "1", "ns")], [obj(kind, "x", "2", "ns")])
                self.assertEqual(fails, [f"{kind} ns/x: re-created (new UID)"])

    def test_pvc_already_deleting_is_info(self):
        fails, infos = self.run_compare(
            [obj("PersistentVolumeClaim", "ws", "1", "kubeflow-user", "2026-01-01T00:00:00Z", ["Notebook/nb"])], [])
        self.assertEqual(fails, [])
        self.assertIn("already being deleted", infos[0])
        self.assertIn("Notebook/nb", infos[0])

    def test_deleting_profile_still_fails(self):
        fails, _ = self.run_compare([obj("Profile", "p", "1", deleting="2026-01-01T00:00:00Z")], [])
        self.assertEqual(fails, ["Profile p: gone"])

    def test_application_notes(self):
        apps = [obj("Application", n, n, "argocd") for n in ("foo", "next", "old-step", "outside-notes", "plain")]
        fails, infos = self.run_compare(apps, [])
        self.assertEqual(sorted(fails), [
            "Application argocd/old-step: gone, and no 'Removed Application' note for it",
            "Application argocd/outside-notes: gone, and no 'Removed Application' note for it",
            "Application argocd/plain: gone, and no 'Removed Application' note for it"])
        self.assertEqual(len(infos), 2)

    def test_application_no_notes_file(self):
        fails, _ = self.run_compare([obj("Application", "foo", "1", "argocd")], [], notes=None)
        self.assertEqual(fails, ["Application argocd/foo: gone, and docs/upgrade.md not found"])

    def test_new_objects_are_info(self):
        fails, infos = self.run_compare([], [obj("Application", "new", "1", "argocd"),
                                             obj("PersistentVolumeClaim", "p", "2", "ns")])
        self.assertEqual(fails, [])
        self.assertEqual(infos, ["Application argocd/new: new", "PersistentVolumeClaim ns/p: new"])


class Main(unittest.TestCase):
    def main(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = u.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def write(self, data):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(data, f)
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_from_tag(self):
        self.assertEqual(self.main("from-tag", "--chart-version", "0.2.0", stdin="v0.1.0\nv0.2.0\n")[:2],
                         (0, "v0.2.0\n"))
        rc, _, err = self.main("from-tag", "--chart-version", "0.1.0", stdin="v0.1.0-alpha.1\n")
        self.assertEqual(rc, 1)
        self.assertIn("no earlier release tag", err)
        self.assertIn("set E2E_UPGRADE_FROM", err)

    def test_compare_exit_and_table(self):
        before = self.write([obj("PersistentVolumeClaim", "p", "1", "ns")])
        after = self.write([obj("PersistentVolumeClaim", "p", "2", "ns")])
        rc, out, _ = self.main("compare", before, after, "--from", "v0.1.0", "--notes", "/nonexistent")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL PersistentVolumeClaim ns/p: re-created (new UID)", out)
        self.assertIn("/nonexistent not found", out)
        self.assertRegex(out, r"PersistentVolumeClaim\s+1\s+1\s+0\s+1\s+0")
        rc, out, _ = self.main("compare", before, before, "--from", "v0.1.0")
        self.assertEqual(rc, 0)
        self.assertIn("PASS", out)


if __name__ == "__main__":
    unittest.main()
