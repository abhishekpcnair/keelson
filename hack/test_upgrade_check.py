"""Unit tests for hack/upgrade_check.py (#191, #236). Run: python3 -m unittest hack/test_upgrade_check.py"""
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


def obj(kind, name, uid, ns="", deleting=None, owners=(), **fields):
    return {"kind": kind, "namespace": ns, "name": name, "uid": uid, "deletionTimestamp": deleting,
            "ownerReferences": list(owners), **fields}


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
                                   "2026-01-01T00:00:00Z", ["StatefulSet/db"], volumeName="", phase="")])

    def test_pvc_workspace_and_runs(self):   # #236
        pvc = {"kind": "PersistentVolumeClaim", "metadata": {"name": "home", "namespace": "ns", "uid": "u1"},
               "spec": {"volumeName": "pv-1"}, "status": {"phase": "Bound"}}
        ws = {"kind": "Workspace", "metadata": {"name": "test", "namespace": "ns", "uid": "u2"},
              "spec": {"podTemplate": {"volumes": {"home": "home"}}}}
        runs = {"runs": [{"run_id": "r1", "display_name": "v2-test-run", "state": "SUCCEEDED"}], "total_size": 1}
        got = u.snapshot([{"items": [pvc, ws]}], [("ns", runs), ("empty", {})])
        self.assertEqual(got, [obj("PersistentVolumeClaim", "home", "u1", "ns", volumeName="pv-1", phase="Bound"),
                               obj("PipelineRun", "r1", "r1", "ns", state="SUCCEEDED", displayName="v2-test-run"),
                               obj("Workspace", "test", "u2", "ns", home="home")])

    def test_run_without_id(self):
        with self.assertRaises(ValueError):
            u.snapshot([], [("ns", {"runs": [{"id": "r1", "state": "SUCCEEDED"}]})])


class Notes(unittest.TestCase):
    def test_sections(self):
        self.assertEqual(u.noted_removals(NOTES, "v0.1.0"), {"foo", "next"})
        self.assertEqual(u.noted_removals(NOTES, "v0.1.0-alpha.1"), {"old-step", "foo", "next"})
        self.assertEqual(u.noted_removals(NOTES, "v0.2.0"), {"next"})


class Compare(unittest.TestCase):
    def run_compare(self, before, after, notes=NOTES, frm="v0.1.0", require=()):
        fails, infos, _ = u.compare(before, after, frm, notes, require)
        return fails, infos

    def test_seeded_kinds_are_kept(self):   # #236
        self.assertLessEqual({"Workspace", "PipelineRun"}, set(u.KEPT))

    def test_changed_fields_fail(self):   # #236
        for before, after, field in [
                (obj("PersistentVolumeClaim", "home", "1", "ns", volumeName="pv-1"),
                 obj("PersistentVolumeClaim", "home", "1", "ns", volumeName="pv-2"), "volumeName"),
                (obj("Workspace", "test", "1", "ns", home="home"),
                 obj("Workspace", "test", "1", "ns", home="other"), "home"),
                (obj("PipelineRun", "r1", "r1", "ns", state="SUCCEEDED"),
                 obj("PipelineRun", "r1", "r1", "ns", state="FAILED"), "state")]:
            with self.subTest(field=field):
                fails, _ = self.run_compare([before], [after])
                self.assertEqual(fails, [f"{before['kind']} ns/{before['name']}: {field} changed from "
                                         f"{before[field]} to {after[field]}"])

    def test_unset_or_unfinished_field_is_not_a_failure(self):
        fails, infos = self.run_compare(
            [obj("PersistentVolumeClaim", "home", "1", "ns", volumeName=""),
             obj("PipelineRun", "r1", "r1", "ns", state="RUNNING")],
            [obj("PersistentVolumeClaim", "home", "1", "ns", volumeName="pv-1"),
             obj("PipelineRun", "r1", "r1", "ns", state="SUCCEEDED")])
        self.assertEqual(fails, [])
        self.assertEqual(infos, ["PipelineRun ns/r1: state changed from RUNNING to SUCCEEDED"])

    def test_require(self):
        run = obj("PipelineRun", "r1", "r1", "ns", state="SUCCEEDED")
        fails, _ = self.run_compare([run], [run], require=["PipelineRun/ns/r1"])
        self.assertEqual(fails, [])
        fails, _ = self.run_compare([], [], require=["Workspace/ns/test"])
        self.assertEqual(fails, ["Workspace ns/test: required, but not in before.json (not seeded)"])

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
        rc, out, _ = self.main("compare", before, before, "--from", "v0.1.0", "--require", "Workspace/ns/test")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL Workspace ns/test: required", out)
        rc, _, err = self.main("compare", before, before, "--from", "v0.1.0", "--require", "Workspace/test")
        self.assertEqual(rc, 1)
        self.assertIn("not <kind>/<namespace>/<name>", err)

    def test_flux(self):   # #448: delivery objects, --keep, --images and --deleted-by-test
        def flux(kind, name, uid):
            return obj(kind, name, uid, "flux-system", apiVersion="x.toolkit.fluxcd.io/v1", partOf="keelson")
        before = [flux("Kustomization", "dex", "1"), flux("HelmRelease", "p", "2"), flux("GitRepository", "old", "3"),
                  obj("Deployment", "d", "4", "ns", images=["a:1"]), obj("Deployment", "e", "5", "ns", images=["a:1"]),
                  obj("StatefulSet", "s", "6", "ns", owners=["Workspace/test"]), obj("Workspace", "test", "7", "ns")]
        after = [flux("Kustomization", "dex", "1"), flux("GitRepository", "new", "8"),
                 obj("Deployment", "d", "9", "ns", images=["a:1"]), obj("Deployment", "e", "5", "ns", images=["a:2"])]
        opts = dict(keep=["Deployment", "StatefulSet", "Namespace"], deleted=["Workspace/ns/test"])
        fails, infos, _ = u.compare(before, after, "v0.6.0", NOTES, images="same", **opts)
        self.assertEqual(fails, ["before.json has no Namespace, so nothing shows that the upgrade keeps them",
                                 "Deployment ns/d: re-created (new UID)",
                                 "Deployment ns/e: images changed from ['a:1'] to ['a:2']",
                                 "HelmRelease flux-system/p: gone, and no 'Removed Application' note for it"])
        for line in ("GitRepository flux-system/old: gone", "GitRepository flux-system/new: new",
                     "StatefulSet ns/s: gone; the smoke tests delete it, or its owner",
                     "Workspace ns/test: gone; the smoke tests delete it, or its owner"):
            self.assertIn(line, infos)
        fails, infos, _ = u.compare(before, after, "v0.6.0", NOTES, images="changed", **opts)
        self.assertEqual(len(fails), 3)   # the changed image is what this upgrade must show
        self.assertIn("Deployment ns/e: images changed from ['a:1'] to ['a:2']", infos)
        self.assertIn("no Deployment runs another image, so the upgrade did not change the upstream tag",
                      u.compare(before, before, "v0.6.0", NOTES, images="changed")[0])
        # An empty snapshot can't pass: every kind that must be kept must be there before the upgrade.
        self.assertEqual(len(u.compare([], [], "v0.6.0", NOTES, keep=["Deployment", "Kustomization"])[0]), 2)
        rc, out, _ = self.main("snapshot", self.write({"kind": "Deployment", "metadata": {"name": "d"}, "spec": {"template": {
            "spec": {"initContainers": [{"image": "i:1"}], "containers": [{"image": "c:1"}]}}}}))
        self.assertEqual((rc, json.loads(out)[0]["images"]), (0, ["i:1", "c:1"]))
        empty = self.write([])
        self.assertEqual(self.main("compare", empty, empty, "--from", "v0.6.0", "--keep", "Namespace")[0], 1)

    def test_snapshot_runs(self):
        runs = self.write({"runs": [{"run_id": "r1", "state": "SUCCEEDED"}]})
        rc, out, _ = self.main("snapshot", self.write({"items": []}), "--runs", f"ns={runs}")
        self.assertEqual(rc, 0)
        self.assertEqual([o["name"] for o in json.loads(out)], ["r1"])
        rc, _, err = self.main("snapshot", self.write({"items": []}), "--runs", "ns=" + self.write({"runs": [{}]}))
        self.assertEqual(rc, 1)
        self.assertIn("run_id", err)
        rc, _, err = self.main("snapshot", self.write({"items": []}), "--runs",
                               "ns=" + self.write({"runs": [], "next_page_token": "t"}))
        self.assertEqual(rc, 1)
        self.assertIn("page", err)
        rc, _, err = self.main("snapshot", self.write({"items": []}), "--runs", runs)
        self.assertEqual(rc, 1)
        self.assertIn("<namespace>=<file>", err)


if __name__ == "__main__":
    unittest.main()
