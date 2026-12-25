import contextlib
import copy
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import check_flux_registry as cfr  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests/fixtures/flux/registry"
FLUX_RENDER = (REPO / "tests/fixtures/flux/rules/pass.yaml").read_text()
UNREADABLE = "{apiVersion: helm.toolkit.fluxcd.io/v2, kind: HelmThing, metadata: {name: a}}"  # an engine kind with no reader
PLAIN = "{apiVersion: v1, kind: ConfigMap, metadata: {name: a}}"


def run(*args):
    """Run main() with these options. Returns (exit code or message, output)."""
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["check_flux_registry.py", *map(str, args)]), contextlib.redirect_stdout(out):
        try:
            cfr.main()
        except SystemExit as e:
            return e.code, out.getvalue()


def fails(out):
    return [line[5:] for line in out.splitlines() if line.startswith("FAIL ")]


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.data = yaml.safe_load((FIXTURES / "pass.yaml").read_text())

    def run_data(self, data=None, rendered=PLAIN):
        """Write a fixture as a small repo and check it."""
        data = data or self.data
        for d in ("modules", "render"):
            (self.tmp / d).mkdir(exist_ok=True)
        for name, module in data["modules"].items():
            (self.tmp / "modules" / f"{name}.yaml").write_text(yaml.safe_dump({"name": name, **module}))
        for component, kinds in data["golden"].items():
            golden = self.tmp / "golden" / component
            golden.mkdir(parents=True, exist_ok=True)
            (golden / "values.yaml").write_text(f"component: {component}\n")
            (golden / "expected.yaml").write_text(yaml.safe_dump_all({"apiVersion": "v1", "kind": k} for k in kinds))
        (self.tmp / "edges.yaml").write_text(yaml.safe_dump(data["edges"]))
        (self.tmp / "render/flux.yaml").write_text(rendered)
        return run("--rendered", self.tmp / "render", "--modules", self.tmp / "modules", "--golden", self.tmp / "golden",
                   "--edges", self.tmp / "edges.yaml", "--cache", self.tmp / "charts")

    def assertOneFail(self, text, **kw):
        code, out = self.run_data(**kw)
        self.assertEqual((code, len(fails(out))), (1, 1), out)
        self.assertIn(text, fails(out)[0])


class Fixtures(Case):
    def test_each_failing_fixture_fails_with_its_rule_only(self):
        files = sorted(FIXTURES.glob("fail-*.yaml"))
        self.assertEqual(len(files), 6)
        for f in files:
            with self.subTest(fixture=f.name):
                text = f.read_text()
                expect = text.splitlines()[0].removeprefix("# expect: ")
                self.assertTrue(expect.startswith(f.name.split("-")[1].upper() + " "), expect)
                self.assertOneFail(expect, data=yaml.safe_load(text))

    def test_pass(self):
        code, out = self.run_data()
        self.assertEqual((code, fails(out)), (0, []), out)
        self.assertIn("F5 checked 1 cross-kind edge(s) in 2 ported module(s)\n", out)
        self.assertIn("F6 checked 1 module(s) and 0 rendered HelmRelease(s)\n", out)


class Repo(unittest.TestCase):
    """main() on the real module files, goldens and edge table."""

    def run_repo(self, rendered):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "flux.yaml").write_text(rendered)
            return run("--rendered", d, "--modules", REPO / "charts/keelson/modules", "--golden", REPO / "tests/golden",
                       "--edges", REPO / "hack/flux_edges.yaml")

    def test_rendered_helmreleases_are_checked(self):
        code, out = self.run_repo(FLUX_RENDER)
        self.assertEqual((code, fails(out)), (0, []), out)
        self.assertIn("F6 checked 2 module(s) and 3 rendered HelmRelease(s)\n", out)

        docs = list(yaml.safe_load_all(FLUX_RENDER))
        tls = next(d for d in docs if d["metadata"]["name"] == "keelson-tls")
        tls["spec"]["postRenderers"][0]["kustomize"]["patches"][0]["target"] = {"kind": "Certificate"}
        code, out = self.run_repo(yaml.safe_dump_all(docs))
        self.assertEqual((code, fails(out)), (
            1, ["F6 flux.yaml:keelson-tls: keep patches cover ['Certificate'], want ['.*']"]), out)

    def test_what_the_reader_cannot_read_fails(self):
        code, out = self.run_repo(f"{FLUX_RENDER}\n---\n{UNREADABLE}")
        self.assertEqual((code, len(fails(out))), (1, 1), out)
        self.assertIn("no reader for kind HelmThing", fails(out)[0])

        docs = list(yaml.safe_load_all(FLUX_RENDER))
        next(d for d in docs if d["metadata"]["name"] == "keelson-tls")["spec"]["postRenderers"] = {"kustomize": {}}
        code, out = self.run_repo(yaml.safe_dump_all(docs))
        self.assertEqual(code, 1, out)
        self.assertIn("HelmRelease keelson-tls: spec.postRenderers is not a list of post-renderers", fails(out)[0])

    def test_this_repo_passes_with_its_edges_and_modules(self):
        code, out = self.run_repo(PLAIN)
        self.assertEqual((code, fails(out)), (0, []), out)
        for name in ("keelson-profiles: 2 release(s), 4 kind(s)", "keelson-tls: 1 release(s)"):
            self.assertIn(f"F6 {name}", out)


class Edges(Case):
    def test_flux_after_is_an_edge_too(self):
        self.data["modules"]["dashboard"]["flux"] = {"after": ["profiles"]}
        self.assertOneFail("F5 dashboard after profiles: cross-kind edge is not in the edge table")

    def test_unported_module_and_same_kind_edges_are_not_listed(self):
        self.data["modules"]["hub"] = {"source": {"type": "kustomize"}, "dependsOn": ["profiles"]}
        self.data["modules"]["dex"] = {"source": {"type": "kustomize"}, "dependsOn": ["dashboard"], "flux": {}}
        self.assertEqual(self.run_data()[0], 0)

    def test_unknown_module_fails(self):
        self.data["modules"]["dashboard"]["flux"] = {"after": ["dexx"]}
        self.assertOneFail("F5 dashboard: waits for dexx, which is not a module")

    def test_bad_table_fails(self):
        entry = self.data["edges"][0]
        for table, text in (([entry, entry], "listed twice"), ([{**entry, "install": " "}], "no install reason")):
            with self.subTest(text=text):
                self.data["edges"] = table
                self.assertOneFail(text)
        self.data["edges"] = None
        self.assertIn("F5 the edge table is not a list", fails(self.run_data()[1])[0])


class Releases(Case):
    def test_bad_release_data_fails(self):
        one = {"name": "profiles", "kinds": "all", "keep": "all"}
        for releases, text in (
                (None, "flux.releases is missing"),
                ([], "flux.releases is missing"),
                ([{**one, "name": "other"}], "the first release must be named profiles, got other"),
                ([one, {**one, "name": "b", "kinds": ["Job"], "keep": []}], "kinds: all is allowed only with one release"),
                ([{"name": "profiles", "kinds": "all"}], "keep must be all or a list"),
                ([{**one, "kinds": []}], "kinds must be all or a list"),
                ([{**one, "keep": []}], "holds Profile and must keep it"),
                ([{**one, "keep": ["Profile", "Secret"]}], "keeps Secret, a kind it does not hold")):
            with self.subTest(text=text):
                self.data["modules"]["profiles"]["flux"] = {"releases": releases} if releases is not None else {}
                self.assertOneFail(text)

    def test_keep_all_covers_every_data_kind_a_release_holds(self):
        """keelson-tls depends on this branch (#393): `keep: all` keeps a must-keep kind without naming it."""
        self.data["golden"]["profiles"] = ["Profile", "Deployment", "PersistentVolumeClaim", "RoleBinding"]
        for kinds in ("all", ["Profile", "Deployment", "PersistentVolumeClaim", "RoleBinding"]):
            with self.subTest(kinds=kinds):
                self.data["modules"]["profiles"]["flux"]["releases"] = [{"name": "profiles", "kinds": kinds, "keep": "all"}]
                code, out = self.run_data()
                self.assertEqual((code, fails(out)), (0, []), out)
                self.assertIn("F6 profiles: 1 release(s), 4 kind(s)", out)

    def test_every_data_kind_must_be_kept(self):
        # Written out, not read from ALWAYS_KEEP: this is the data-loss rule of ADR 0012 point 3.
        for kind in ("PersistentVolumeClaim", "StatefulSet", "Deployment", "Namespace", "Profile", "CustomResourceDefinition"):
            with self.subTest(kind=kind):
                self.data["golden"]["profiles"] = [kind]
                self.data["modules"]["profiles"]["flux"]["releases"] = [{"name": "profiles", "kinds": [kind], "keep": []}]
                self.assertOneFail(f"release profiles holds {kind} and must keep it")

    def test_release_without_a_name_fails(self):
        for i in (0, 1):
            for change in ({"nam": "x"}, {"name": ""}, {"name": ["x"]}):
                with self.subTest(release=i, change=change):
                    data = copy.deepcopy(self.data)
                    releases = data["modules"]["profiles"]["flux"]["releases"]
                    del releases[i]["name"]
                    releases[i].update(change)
                    self.assertOneFail(f"F6 profiles: flux.releases[{i}] has no name", data=data)

    def test_component_golden_the_reader_cannot_read_fails(self):
        self.run_data()  # writes the files
        golden = self.tmp / "golden/more"
        golden.mkdir()
        (golden / "values.yaml").write_text("component: profiles\n")
        (golden / "expected.yaml").write_text(UNREADABLE)
        self.assertOneFail("no reader for kind HelmThing")

    def test_no_module_file_fails(self):
        code, out = self.run_data({"modules": {}, "golden": {}, "edges": []})
        self.assertIn("no module file in", str(code), out)

    def test_duplicate_release_name_fails(self):
        self.data["modules"]["profiles"]["flux"]["releases"][1]["name"] = "profiles"
        self.assertOneFail("release names are not unique")

    def test_zero_checked_modules_fails(self):
        self.data["golden"] = {}
        code, out = self.run_data()
        self.assertEqual(code, 1)
        self.assertIn("no golden scenario renders its component", fails(out)[0])
        self.assertIn("F6 checked no module, but 1 helm or keelson module(s)", fails(out)[1])

    def test_no_rendered_file_fails(self):
        self.assertIn("no rendered file", run("--rendered", self.tmp / "none")[0])


class Chart(Case):
    """A `helm` module: its kinds come from the cached chart, rendered for each ArgoCD Application."""
    APP = yaml.safe_dump({"apiVersion": "argoproj.io/v1alpha1", "kind": "Application", "metadata": {"name": "mlflow-a"},
                          "spec": {"destination": {"namespace": "a"}, "source": {
                              "repoURL": "ghcr.io/mlflow/charts", "chart": "mlflow", "targetRevision": "1.2.3",
                              "helm": {"releaseName": "mlflow", "valuesObject": {"x": 1}}}}})

    def setUp(self):
        super().setUp()
        self.data["modules"]["mlflow"] = {
            "source": {"type": "helm", "helm": {"repo": "ghcr.io/mlflow/charts", "chart": "mlflow"}},
            "flux": {"releases": [{"name": "mlflow", "kinds": "all", "keep": ["Deployment"]}]}}

    def chart(self, *kinds, rc=0):
        (self.tmp / "charts").mkdir(exist_ok=True)
        (self.tmp / "charts/mlflow-1.2.3.tgz").write_text("")
        out = yaml.safe_dump_all({"apiVersion": "v1", "kind": k} for k in kinds) if not rc else "boom"
        return mock.patch.object(cfr.helm_check, "render_chart", return_value=(rc, out))

    def test_chart_kinds_are_covered(self):
        with self.chart("Deployment", "Service") as render:
            code, out = self.run_data(rendered=self.APP)
        self.assertEqual(code, 0, out)
        self.assertIn("F6 mlflow: 1 release(s), 2 kind(s): Deployment, Service\n", out)
        self.assertEqual(render.call_args.args[1:], ("mlflow", "a", {"x": 1}))

    def test_data_kind_of_the_chart_must_be_kept(self):
        with self.chart("Deployment", "PersistentVolumeClaim"):
            self.assertOneFail("release mlflow holds PersistentVolumeClaim and must keep it", rendered=self.APP)

    def test_another_modules_chart_is_not_read(self):
        kserve = yaml.safe_load(self.APP)
        kserve["metadata"]["name"] = "kserve"
        for change in ({"chart": "kserve"}, {"repoURL": "ghcr.io/other/charts"}):
            with self.subTest(change=change):
                other = copy.deepcopy(kserve)
                other["spec"]["source"].update(change)
                # helm_check yields only allowlisted charts, so allow both.
                allowed = {r: {"mlflow", "kserve"} for r in ("ghcr.io/mlflow/charts", "ghcr.io/other/charts")}
                with mock.patch.object(cfr.helm_check, "CHART_REPOS", allowed), self.chart("Deployment") as render:
                    (self.tmp / "charts/kserve-1.2.3.tgz").write_text("")
                    code, out = self.run_data(rendered=f"{self.APP}---\n{yaml.safe_dump(other)}")
                self.assertEqual((code, render.call_count), (0, 1), out)

    def test_chart_output_the_reader_cannot_read_fails(self):
        with self.chart("Deployment") as render:
            render.return_value = (0, f"{render.return_value[1]}---\n{UNREADABLE}")
            self.assertOneFail("no reader for kind HelmThing", rendered=self.APP)

    def test_chart_that_does_not_render_fails(self):
        with self.chart(rc=1):
            self.assertIn("helm template fails: boom", fails(self.run_data(rendered=self.APP)[1])[0])

    def test_missing_chart_is_skipped_locally_and_fails_in_ci(self):
        with mock.patch.dict(os.environ, {"CI": "false"}):
            code, out = self.run_data(rendered=self.APP)
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP flux-registry: F6 mlflow", out)
        with mock.patch.dict(os.environ, {"CI": "true"}):
            self.assertOneFail("CI=true needs the chart", rendered=self.APP)


class Rendered(unittest.TestCase):
    """F6 on HelmReleases: the hand-written render of #386 against the real module files."""
    MODULES = cfr.load_modules(REPO / "charts/keelson/modules")
    DOCS = {d["metadata"]["name"]: d for d in yaml.safe_load_all(FLUX_RENDER) if d["kind"] == "HelmRelease"}

    def setUp(self):
        self.docs = copy.deepcopy(self.DOCS)

    def patches(self, name):
        return self.docs[name]["spec"]["postRenderers"][0]["kustomize"]["patches"]

    def check(self):
        errors = []
        releases = {n: self.MODULES[n]["flux"]["releases"] for n in ("keelson-profiles", "keelson-tls")}
        render = cfr.rendered_modules.read_docs("flux.yaml", self.docs.values())
        self.assertEqual(cfr.check_rendered(render, releases, self.MODULES, errors), len(self.docs))
        return errors

    def assertFails(self, *texts):
        errors = self.check()
        self.assertEqual(len(errors), len(texts), errors)
        for error, text in zip(errors, texts):
            self.assertIn(text, error)

    def test_correct_render_passes(self):
        self.assertEqual(self.check(), [])

    def test_missing_delete_patch_fails(self):
        del self.patches("keelson-profiles")[0]
        self.assertFails("keelson-profiles: delete patches cover ['AuthorizationPolicy', 'RequestAuthentication'], want")

    def test_extra_delete_patch_fails(self):
        self.patches("keelson-tls").append(copy.deepcopy(self.patches("keelson-profiles")[0]))
        self.assertFails("keelson-tls: delete patches cover ['RoleBinding'], want []")

    def test_missing_and_extra_keep_patch_fail(self):
        self.patches("keelson-profiles-access").append(self.patches("keelson-profiles").pop())
        self.assertFails("keelson-profiles: keep patches cover [], want ['Profile']",
                         "keelson-profiles-access: keep patches cover ['Profile'], want []")

    def test_keep_all_needs_the_pattern_for_every_kind(self):
        self.patches("keelson-tls")[0]["target"] = {"kind": "Certificate"}
        self.assertFails("keelson-tls: keep patches cover ['Certificate'], want ['.*']")

    def test_other_patches_fail(self):
        keep = self.patches("keelson-tls")[0]
        for change in ({"target": {"kind": ".*", "name": "x"}}, {"target": None},
                       {"patch": keep["patch"].replace("policy: keep", "policy: null")},
                       {"patch": keep["patch"].replace("helm.sh/resource-policy: keep", "kustomize.toolkit.fluxcd.io/prune: disabled")},
                       {"patch": "- {op: remove, path: /metadata/annotations}"}, {"patch": "a: [b"},
                       {"patch": "metadata: {name: x}\nspec: {$patch: delete}"},
                       {"patch": keep["patch"] + "\nspec: {replicas: 0}"}):
            with self.subTest(change=change):
                self.docs = copy.deepcopy(self.DOCS)
                self.patches("keelson-tls").append({**keep, **change})
                self.assertFails("keelson-tls: patch 1 is not a delete or a keep patch")

    def test_common_metadata_fails(self):
        for value in ({"annotations": {cfr.KEEP: "keep"}}, {"labels": {"a": "b"}}):
            with self.subTest(value=value):
                self.docs["keelson-profiles-access"]["spec"]["commonMetadata"] = value
                self.assertFails("flux.yaml:keelson-profiles-access: commonMetadata is set")

    def test_missing_release_fails(self):
        del self.docs["keelson-profiles-access"]
        self.assertFails("module keelson-profiles renders HelmReleases ['keelson-profiles'], the module file has")

    def test_release_of_an_unported_or_unknown_module_fails(self):
        for module in ("keelson-mlflow", "dashboard", None):
            with self.subTest(module=module):
                self.docs["keelson-tls"]["metadata"]["labels"]["keelson.io/module"] = module
                self.assertFails(f"flux.yaml:keelson-tls: {module} is not a helm or keelson module with a flux: key")

    def test_instance_names_carry_the_instance(self):
        meta = self.docs["keelson-tls"]["metadata"]
        meta["labels"]["keelson.io/instance"], meta["name"] = "team-a", "keelson-tls-team-a"
        self.assertEqual(self.check(), [])


if __name__ == "__main__":
    unittest.main()
