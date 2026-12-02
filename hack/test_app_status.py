#!/usr/bin/env python3
"""Offline tests for hack/app_status.py (#213) with the Application fixtures in tests/status/."""
import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import app_status  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "status"


def load(name):
    return json.loads((FIXTURES / name).read_text())["items"]


def by_name(items):
    return {a["metadata"]["name"]: a for a in items}


class Classify(unittest.TestCase):
    def setUp(self):
        self.apps = by_name(load("mixed.json"))

    def state(self, name):
        return app_status.classify(self.apps[name])

    def test_synced_and_healthy_is_ok(self):
        self.assertEqual(self.state("cert-manager"), ("ok", ""))

    def test_running_sync_is_in_progress(self):
        self.assertEqual(self.state("istio"), ("progress", ""))

    def test_no_status_yet_is_in_progress(self):
        self.assertEqual(self.state("keelson-profiles"), ("progress", ""))

    def test_error_condition_wins_and_names_its_type(self):
        state, detail = self.state("dex")
        self.assertEqual(state, "error")
        self.assertTrue(detail.startswith("ComparisonError: Failed to load target state"), detail)

    def test_sync_error_after_a_failed_sync_is_sync_failed(self):
        # ArgoCD v3.6.2 (controller/appcontroller.go, autoSync) adds a SyncError condition "Failed last sync
        # attempt to ..." once a sync to that revision failed; pipelines in mixed.json carries one.
        self.assertTrue(any(c["type"] == "SyncError" for c in self.apps["pipelines"]["status"]["conditions"]))
        self.assertEqual(self.state("pipelines")[0], "sync-failed")

    def test_sync_error_without_a_failed_sync_is_still_an_error(self):
        app = {"metadata": {"name": "x"}, "status": {"sync": {"status": "OutOfSync"}, "health": {"status": "Healthy"},
                                                      "conditions": [{"type": "SyncError", "message": "boom"}]}}
        self.assertEqual(app_status.classify(app), ("error", "SyncError: boom"))

    def test_stale_failed_sync_on_a_synced_healthy_app_is_ok(self):
        app = {"metadata": {"name": "x"}, "status": {"sync": {"status": "Synced"}, "health": {"status": "Healthy"},
                                                      "operationState": {"phase": "Failed", "message": "old"}}}
        self.assertEqual(app_status.classify(app), ("ok", ""))

    def test_null_metadata_fields_do_not_crash(self):
        app = {"metadata": {"name": "x", "annotations": None}}
        self.assertEqual(app_status.wave(app), (0, "0"))
        self.assertEqual(app_status.report([{"metadata": None}])[-1], "S\t0\t1\t0")

    def test_failed_sync_comes_before_out_of_sync_and_is_one_line(self):
        state, detail = self.state("pipelines")
        self.assertEqual(state, "sync-failed")
        self.assertIn('last sync Failed: one or more objects failed to apply, reason: admission webhook "validation', detail)
        self.assertNotIn("\n", detail)

    def test_degraded_names_the_degraded_child_only(self):
        state, detail = self.state("workspaces")
        self.assertEqual(state, "degraded")
        self.assertIn("Deployment/workspaces-controller (kubeflow-workspaces): Deployment", detail)
        self.assertNotIn("workspaces-webhook", detail)

    def test_out_of_sync_names_the_drifted_resource(self):
        state, detail = self.state("dashboard")
        self.assertEqual(state, "out-of-sync")
        self.assertEqual(detail, "OutOfSync/Healthy, no sync running; not synced: ClusterRole/poddefaults-webhook-kubeflow-poddefaults-edit")

    def test_degraded_without_children_uses_the_health_message(self):
        app = {"metadata": {"name": "x"}, "status": {"sync": {"status": "Synced"},
                                                      "health": {"status": "Degraded", "message": "child dex is Degraded"}}}
        self.assertEqual(app_status.classify(app), ("degraded", "Degraded: child dex is Degraded"))

    def test_long_lists_and_details_are_cut(self):
        res = [{"kind": "ConfigMap", "name": f"cm-{i}", "status": "OutOfSync"} for i in range(5)]
        app = {"metadata": {"name": "x"}, "status": {"sync": {"status": "OutOfSync"},
                                                      "health": {"status": "Healthy"}, "resources": res}}
        self.assertTrue(app_status.classify(app)[1].endswith("ConfigMap/cm-2 (+2 more)"))
        long = {"metadata": {"name": "x"}, "status": {"operationState": {"phase": "Error", "message": "y" * 500}}}
        detail = app_status.classify(long)[1]
        self.assertEqual(len(detail), app_status.MAX_DETAIL)
        self.assertTrue(detail.endswith("..."))


class Report(unittest.TestCase):
    def test_table_by_wave_then_name_with_problems_and_counts(self):
        lines = app_status.report(load("mixed.json"))
        table = [ln[2:] for ln in lines if ln.startswith("T\t")]
        self.assertEqual(table[0].split(), ["WAVE", "NAME", "SYNC", "HEALTH", "OPERATION", "NOTE"])
        self.assertEqual([row.split()[1] for row in table[1:]],
                         ["cert-manager", "istio", "dex", "dashboard", "keelson-profiles", "pipelines", "workspaces"])
        self.assertEqual(table[1], "-100  cert-manager      Synced     Healthy      Succeeded  ok")
        self.assertEqual(table[5], "  10  keelson-profiles  Unknown    Unknown      -          in progress")
        problems = [ln.split("\t")[1:3] for ln in lines if ln.startswith("P\t")]
        self.assertEqual(problems, [["error", "dex"], ["out-of-sync", "dashboard"],
                                    ["sync-failed", "pipelines"], ["degraded", "workspaces"]])
        self.assertEqual(lines[-1], "S\t1\t2\t4")
        self.assertTrue(all(ln.count("\t") == 3 for ln in lines if ln.startswith("P\t")))

    def test_bad_wave_sorts_as_zero_and_shows_as_is(self):
        app = {"metadata": {"name": "x", "annotations": {app_status.WAVE: "soon"}}}
        self.assertEqual(app_status.wave(app), (0, "soon"))


class Main(unittest.TestCase):
    def run_main(self, stdin):
        return subprocess.run([sys.executable, str(ROOT / "hack" / "app_status.py")], input=stdin,
                              capture_output=True, text=True)

    def test_empty_list(self):
        out = self.run_main((FIXTURES / "empty.json").read_text())
        self.assertEqual((out.returncode, out.stdout), (0, "S\t0\t0\t0\n"))

    def test_not_an_application_list(self):
        for bad in ("", "not json", '{"kind": "Status"}', '{"items": 3}'):
            out = self.run_main(bad)
            self.assertEqual(out.returncode, 2, bad)
            self.assertIn("not an Application list", out.stderr)


if __name__ == "__main__":
    unittest.main()
