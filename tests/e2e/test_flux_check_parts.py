"""Offline tests (#427) of parts of the Flux checks, cut out of the scripts:
`track` of lib/flux_track.sh, the reads of flux/40-upgrade-order.sh (both with a stub kubectl), the watch check of
flux/32-ignore-knative.sh (#434) and step 1 of flux/60-helmrelease.sh (#441). Needs no cluster.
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
TRACK = re.search(r"(?ms)^TRACK_PY='(.*?)'$", (E2E / "lib/flux_track.sh").read_text())[1]
READS = "\n".join(re.findall(r"(?ms)^(?:has_label|has_binding|one_controller)\(\) \{$.*?^\}$", (E2E / "flux/40-upgrade-order.sh").read_text()))
WATCH = "\n".join(re.findall(r"(?ms)^other_rules\(\) \{$.*?^\}$|^events\(\) \{[^\n]*$", (E2E / "flux/32-ignore-knative.sh").read_text()))
OWNERSHIP = re.search(r"(?ms)^OWNERSHIP_PY='(.*?)'$", (E2E / "flux/60-helmrelease.sh").read_text())[1]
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


class KnativeWatch(unittest.TestCase):
    """#434: the watch events of a webhook configuration. Upstream's shipped rules are not empty, so a check for
    "not empty" would miss an overwrite."""
    RUNTIME = '[{"apiGroups":["serving.knative.dev"],"operations":["CREATE","UPDATE","DELETE"],"resources":["services","services/status"]}]'
    SHIPPED = '[{"apiGroups":["serving.knative.dev"],"operations":["CREATE","UPDATE"],"resources":["services"]}]'

    def bash(self, rules, call):
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            kinds = ["ADDED"] + ["MODIFIED"] * (len(rules) - 1)
            (tmp / "watch").write_text("".join(f"{k} {r}\n" for k, r in zip(kinds, rules)))
            (tmp / "rules").write_text(self.RUNTIME)
            return subprocess.run(["bash", "-euo", "pipefail", "-c", WATCH + "\n" + call], cwd=d, capture_output=True, text=True)

    def other(self, *rules):
        r = self.bash(rules, "other_rules watch rules")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return int(r.stdout)

    def test_only_the_runtime_rules_pass(self):
        run, ship = self.RUNTIME, self.SHIPPED
        self.assertEqual(self.other(run, run, run), 0)
        self.assertEqual(self.other(run, run, ship, run), 1)   # Flux wrote the shipped rules, Knative repaired them
        self.assertEqual(self.other(run, run, "", run), 1)
        self.assertEqual(self.other(run, run, "[]", run), 1)
        self.assertEqual(self.other(run, run + "x", run), 1)   # the whole line, not a part of it

    def test_three_events_are_needed(self):
        for count, rc in ((2, 1), (3, 0), (4, 0)):
            with self.subTest(count):
                self.assertEqual(self.bash([self.RUNTIME] * count, "events watch 3").returncode, rc)


class Ownership(unittest.TestCase):
    """Step 1 of flux/60-helmrelease.sh: each case changes one thing of a good install."""
    OWNER = {"helm.toolkit.fluxcd.io/name": "keelson", "helm.toolkit.fluxcd.io/namespace": "flux-system"}

    def obj(self, kind, name, **spec):
        return {"kind": kind, "metadata": {"name": name, "labels": {"app.kubernetes.io/part-of": "keelson", **self.OWNER}}, "spec": spec}

    def good(self):
        chart = "keelson-chart-0-6-1-e2e-7-gabc"
        return {
            "parent": {"spec": {"chartRef": {"kind": "OCIRepository", "name": "keelson"}},
                       "status": {"history": [{"version": 1, "status": "superseded", "chartVersion": "0.6.0+aaa"},
                                              {"version": 2, "status": "deployed", "chartVersion": "0.6.1-e2e.7.gabc+0123456789ab"}]}},
            "sources": [{"kind": "OCIRepository", "metadata": {"name": "keelson"}, "spec": {"ref": {"tag": "0.6.1-e2e.7.gabc"}}}],
            "owned": [self.obj("GitRepository", "keelson-upstream-26-10-0"), self.obj("Kustomization", "istio"),
                      self.obj("OCIRepository", chart, ref={"tag": "0.6.1-e2e.7.gabc"}),
                      self.obj("HelmRelease", "keelson-profiles", chartRef={"name": chart}),
                      self.obj("HelmRelease", "keelson-profiles-access", chartRef={"name": chart})],
            "values": {"keelson": {"selfSource": {"repoURL": "registry/charts", "insecure": True}}},
        }

    def run_step(self, s):
        with tempfile.TemporaryDirectory() as d:
            for key, value in s.items():
                pathlib.Path(d, key + ".json").write_text(json.dumps({"items": value} if isinstance(value, list) else value))
            return subprocess.run([sys.executable, "-c", OWNERSHIP, "flux-system", "keelson", d], capture_output=True, text=True)

    def test_a_good_install_passes(self):
        r = self.run_step(self.good())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "the HelmRelease keelson deployed chart 0.6.1-e2e.7.gabc+0123456789ab; the component releases use "
            "keelson-chart-0-6-1-e2e-7-gabc with tag 0.6.1-e2e.7.gabc",
            "owned by the Helm release: 1 GitRepository, 2 HelmRelease, 1 Kustomization, 1 OCIRepository"])

    def test_each_broken_install_fails(self):
        def no_digest(s): s["parent"]["status"]["history"][1]["chartVersion"] = "0.6.1-e2e.7.gabc"
        def not_deployed(s): s["parent"]["status"]["history"][1]["status"] = "failed"
        def no_history(s): s["parent"]["status"] = {}
        def other_tag(s): s["sources"][0]["spec"]["ref"]["tag"] = "0.6.0"
        def revision_set(s): s["values"]["keelson"]["selfSource"]["targetRevision"] = "0.6.1-e2e.7.gabc"
        def not_owned(s): del s["owned"][1]["metadata"]["labels"]["helm.toolkit.fluxcd.io/name"]
        def other_owner(s): s["owned"][3]["metadata"]["labels"]["helm.toolkit.fluxcd.io/namespace"] = "other"
        def no_kustomization(s): del s["owned"][1]
        def digest_in_tag(s): s["owned"][2]["spec"]["ref"]["tag"] += "+0123456789ab"
        def digest_in_name(s): s["owned"][2]["metadata"]["name"] += "-0123456789ab"
        def other_chart(s): s["owned"][4]["spec"]["chartRef"]["name"] = "keelson-chart-0-6-0"
        def two_charts(s): s["owned"].append(self.obj("OCIRepository", "keelson-chart-0-6-0", ref={"tag": "0.6.0"}))
        cases = [(no_digest, "want deployed and <version>+<digest>"), (not_deployed, "with status 'failed'"),
                 (no_history, "reports chart version ''"), (other_tag, "the tag of the source of keelson is '0.6.0'"),
                 (revision_set, "keelson.selfSource.targetRevision is set"),
                 (not_owned, "Kustomization/istio has the labels"), (other_owner, "HelmRelease/keelson-profiles has the labels"),
                 (no_kustomization, "no Keelson Kustomization found"),
                 (digest_in_tag, "the chart source is keelson-chart-0-6-1-e2e-7-gabc with tag '0.6.1-e2e.7.gabc+0123456789ab'"),
                 (digest_in_name, "the chart source is keelson-chart-0-6-1-e2e-7-gabc-0123456789ab"),
                 (other_chart, "want one Keelson chart source"), (two_charts, "want one Keelson chart source")]
        for change, message in cases:
            with self.subTest(change.__name__):
                s = self.good()
                change(s)
                r = self.run_step(s)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(message, r.stderr)


if __name__ == "__main__":
    unittest.main()
