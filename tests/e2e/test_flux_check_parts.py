"""Offline tests (#427) of two parts of the Flux checks, cut out of the scripts and run against a stub kubectl:
`track` of flux/90-data-safety.sh and the reads of flux/40-upgrade-order.sh. Needs no cluster.
Run: python3 -m unittest tests/e2e/test_flux_check_parts.py"""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

E2E = pathlib.Path(__file__).resolve().parent
TRACK = re.search(r"(?ms)^TRACK_PY='(.*?)'$", (E2E / "flux/90-data-safety.sh").read_text())[1]
READS = "\n".join(re.findall(r"(?ms)^(?:has_label|has_binding|one_controller)\(\) \{$.*?^\}$", (E2E / "flux/40-upgrade-order.sh").read_text()))
STUB = """#!/usr/bin/env python3
import json, os, sys
a = [x for x in sys.argv[1:] if not x.startswith("--request-timeout")]
answers = json.load(open(os.environ["ANSWERS"]))
resource = a[a.index("get") + 1]
if answers.get(resource) is None and resource in answers:
    sys.exit("stub: connection refused")
print(answers.get(resource, ""), end="")
"""


class Stubbed(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name)
        (self.tmp / "kubectl").write_text(STUB)
        (self.tmp / "kubectl").chmod(0o755)

    def run_with(self, answers, *cmd):
        (self.tmp / "answers").write_text(json.dumps(answers))
        env = {**os.environ, "PATH": f"{self.tmp}:{os.environ['PATH']}", "ANSWERS": str(self.tmp / "answers")}
        return subprocess.run(cmd, capture_output=True, text=True, env=env)


class Track(Stubbed):
    RENAMED = "ConfigMap ns/params-"

    def track(self, configmaps, *expected, pvc="u1", live=None, owner=True, deployments=()):
        """One `track` of Kustomization `app`. configmaps, deployments: the names in its inventory. live: the
        ConfigMaps in the cluster, when they differ. owner=False: the Kustomization itself is gone."""
        ids = [f"ns_{c}__ConfigMap" for c in configmaps] + [f"ns_{d}_apps_Deployment" for d in deployments]
        ks = {"items": [{"metadata": {"name": "app"}, "status": {"inventory": {"entries": [{"id": i, "v": "v1"} for i in ids]}}}] if owner else []}
        return self.run_with({"kustomizations.kustomize.toolkit.fluxcd.io": json.dumps(ks),
                              "persistentvolumeclaims": f"ns data {pvc} <none>\n" if pvc else "",
                              "deployments.apps": "".join(f"ns {d} uid-{d} <none>\n" for d in deployments),
                              "ConfigMap": "".join(f"ns {c} uid-{c} <none>\n" for c in (configmaps if live is None else live))},
                             sys.executable, "-c", TRACK, str(self.tmp / "state.json"), "flux-system", "step", *expected)

    def test_a_rename_passes_only_in_a_step_that_names_it(self):
        self.assertEqual(self.track(["params-a", "other"]).returncode, 0)
        r = self.track(["params-b", "other"])
        self.assertEqual((r.returncode, "1 tracked objects were lost" in r.stderr), (1, True), r.stderr)
        r = self.track(["params-b", "other"], self.RENAMED)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"pruned +ConfigMap +ns/params-a")
        self.assertEqual(self.track(["params-b", "other"]).returncode, 0)   # the old name is forgotten

    def test_a_step_that_names_a_rename_does_not_excuse_another_object(self):
        self.track(["params-a", "other"])
        r = self.track(["params-b"], self.RENAMED)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"LOST +ConfigMap +ns/other")

    def test_a_rename_that_does_not_happen_fails(self):
        self.track(["params-a"])
        r = self.track(["params-a"], self.RENAMED)
        self.assertEqual((r.returncode, "pruned exactly once" in r.stderr), (1, True), r.stderr)

    def test_data_is_never_excused(self):
        for pvc in ("u2", None):
            with self.subTest(pvc):
                (self.tmp / "state.json").unlink(missing_ok=True)
                self.track([])
                self.assertIn("1 tracked objects were lost", self.track([], "PersistentVolumeClaim ns/data", pvc=pvc).stderr)

    # The pruned rule has three conditions (#429). In each test below only one of them is false, and the step
    # names the object, so the test fails when that condition is taken out of `track`.
    def lost(self, r, row):
        self.assertEqual((r.returncode, "1 tracked objects were lost" in r.stderr), (1, True), r.stdout + r.stderr)
        self.assertRegex(r.stdout, row)

    def test_a_data_kind_that_leaves_an_inventory_is_not_excused(self):
        self.track([], deployments=["web"])
        self.lost(self.track([], "Deployment ns/web"), r"LOST +Deployment +ns/web")

    def test_a_rename_is_not_excused_when_its_kustomization_is_gone(self):
        self.track(["params-a"])
        self.lost(self.track([], self.RENAMED, owner=False), r"LOST +ConfigMap +ns/params-a")

    def test_an_object_still_in_the_inventory_is_not_excused(self):
        self.track(["params-a"])
        self.lost(self.track(["params-a"], self.RENAMED, live=[]), r"LOST +ConfigMap +ns/params-a")


class UpgradeOrderReads(Stubbed):
    def read(self, function, answers):
        r = self.run_with(answers, "bash", "-euo", "pipefail", "-c", 'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
                          f'profile=team LABEL=a.b/c USER_EMAIL=x@example.com\n{READS}\nout="$({function})"; echo "$out"')
        return r.returncode, r.stdout.strip(), r.stderr

    def test_yes_and_no(self):
        for function, resource, yes, no in (("has_label", "namespace", "true", ""),
                                            ("has_binding", "rolebindings.rbac.authorization.k8s.io", "y@example.com\nx@example.com\n", "xx@example.com\n")):
            self.assertEqual(self.read(function, {resource: yes})[:2], (0, "yes"))
            self.assertEqual(self.read(function, {resource: no})[:2], (0, "no"))

    def test_a_failed_read_fails_the_check_and_is_not_a_no(self):
        for function, resource in (("has_label", "namespace"), ("has_binding", "rolebindings.rbac.authorization.k8s.io"), ("one_controller", "pods")):
            with self.subTest(function):
                rc, out, err = self.read(function, {resource: None})
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("FAIL: could not read", err)

    def test_one_controller(self):
        pod = "profiles-deployment-1-a\nother-1\n"
        self.assertEqual(self.read("one_controller", {"pods": pod})[0], 0)
        self.assertEqual(self.read("one_controller", {"pods": pod + "profiles-deployment-2-b\n"})[0], 1)


if __name__ == "__main__":
    unittest.main()
