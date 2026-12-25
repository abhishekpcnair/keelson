import contextlib
import io
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import flux_parity as fp  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests/fixtures/flux/parity"
FAILING = {  # fixture -> what the message names: the module and the field
    "fail-path": "module dex: path: 'common/dex/overlays/dex-only' under Flux",
    "fail-patch": "module dashboard: patches[0].patch: differs from the twin",
    "fail-missing-module": "module dex: missing: the twin has it",
    "fail-values": "values: domain differs from twin argo",
    "fail-keep": "module dashboard: keep: [] under Flux, ['CustomResourceDefinition'] in the twin",
    "fail-edge": "module dashboard: edges: dashboard does not wait for dex",
}


def run_main(golden, modules=FIXTURES / "modules"):
    """(exit code, output); a message given to sys.exit counts as output."""
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["fp", "--golden", str(golden), "--modules", str(modules)]), contextlib.redirect_stdout(out):
        try:
            return fp.main(), out.getvalue()
        except SystemExit as e:
            return 1, str(e)


class Parity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.golden = pathlib.Path(tmp.name)
        shutil.copytree(FIXTURES / "argo", self.golden / "argo")

    def add(self, name):
        shutil.copytree(FIXTURES / name, self.golden / name)

    def edit(self, file, old, new, count=1):
        text = (self.golden / file).read_text()
        self.assertGreaterEqual(text.count(old), count, old)
        (self.golden / file).write_text(text.replace(old, new, count))

    def edited(self, *edits):
        """The output for the passing pair with (file, old, new) edits, which must fail."""
        shutil.rmtree(self.golden)
        self.golden.mkdir()
        self.add("argo")
        self.add("pass")
        for e in edits:
            self.edit(*e)
        code, out = run_main(self.golden)
        self.assertEqual(code, 1, out)
        return out

    def test_passing_pair(self):
        """Has a module with two HelmReleases, one that keeps `*`, a dropped cross-kind edge and an ignore in both encodings."""
        self.add("pass")
        self.assertEqual(run_main(self.golden), (0, "flux-parity: 1 scenarios, 5 modules compared, 0 problem(s)\n"))

    def test_each_failing_fixture_names_the_module_and_the_field(self):
        self.assertEqual({p.name for p in FIXTURES.glob("fail-*")}, set(FAILING))
        for name in FAILING:
            self.add(name)
        code, out = run_main(self.golden)
        self.assertEqual(code, 1)
        self.assertIn(f"flux-parity: {len(FAILING)} scenarios, ", out)
        failed = [line.split(":")[0] for line in out.splitlines() if line.startswith("FAIL")]
        self.assertEqual(sorted(failed), sorted([f"FAIL {n}" for n in FAILING] + ["FAIL fail-keep"]))  # keep: the patch and the kinds
        for name, text in FAILING.items():
            self.assertIn(f"FAIL {name}: {text}", out)

    def test_kustomization_differences_fail(self):
        flux, argo = "pass/expected.yaml", "argo/expected.yaml"
        dex_argo = "    path: common/dex/overlays/oauth2-proxy\n"
        for file, old, new, want in (
                (flux, "  prune: true", "  targetNamespace: istio-system\n  prune: true", "module istio: namespace: a Kustomization must not set"),
                (argo, ", namespace: auth}", "}", "module dex: namespace: the twin's Application has no destination"),
                (argo, dex_argo, dex_argo + "    kustomize: {namespace: auth}\n", "module dex: kustomize: the twin sets namespace"),
                (flux, "  prune: true", "  namePrefix: x-\n  prune: true", "module istio: kustomize: Flux sets namePrefix"),
                (flux, "ref: {tag: 26.10.0}", "ref: {tag: 26.10.1}", "module dex: revision: '26.10.1' under Flux"),
                (flux, "[/rules]", "[/aggregationRule]", "module dashboard: ignore: only under Flux"),
                (flux, "/webhooks/0/", "/webhooks/1/", "module dashboard: ignore: only under Flux"),
                (flux, "version: v1, kind: Custom", "version: v2, kind: Custom", "module dashboard: patches[1].target.version"),
                (flux, "name: keelson-prune-protection", "name: other", "module dashboard: patches[1].patch.metadata.name"),
                (flux, "dependsOn: [{name: istio}]", "dependsOn: [{name: istio}, {name: dashboard}]",
                 "module dex: edges: dex waits for dashboard, which the module file does not ask for"),
                (flux, "  name: istio\n", "  name: mesh\n", "module istio: name: ['mesh'] under Flux")):
            with self.subTest(want=want):
                self.assertIn(want, self.edited((file, old, new)))

    def test_each_source_field_is_compared(self):  # #400
        """Each message comes from one comparison only, so a removed one fails here."""
        flux, argo = "pass/expected.yaml", "argo/expected.yaml"
        path = "    path: common/dex/overlays/oauth2-proxy\n"
        chart = "    chart: keelson\n    targetRevision: 0.6.0\n    helm:\n      valuesObject:\n        component: tls\n"
        for file, old, new, want in (
                (flux, "https://github.com/kubeflow/manifests", "https://github.com/x/y", "module dex: repo: 'https://github.com/x/y' under Flux"),
                (flux, "path: ./common/dex/overlays/oauth2-proxy", "path: ./common/dex/base", "module dex: path: 'common/dex/base' under Flux"),
                (flux, "oci://ghcr.io/abhishekpcnair/charts/", "oci://ghcr.io/x/", "HelmRelease keelson-tls: repo: 'ghcr.io/x' under Flux"),
                (flux, "/charts/keelson,", "/charts/other,", "HelmRelease keelson-tls: chart: 'other' under Flux"),
                (argo, chart, "    path: p\n" + chart, "HelmRelease keelson-tls: path: None under Flux, 'p' in the twin")):
            with self.subTest(want=want):
                self.assertIn(want, self.edited((file, old, new)))

    def test_images_fail_on_either_side_also_when_equal(self):  # #400
        flux = ("pass/expected.yaml", "  path: ./common/dex/overlays/oauth2-proxy\n", "  path: ./common/dex/overlays/oauth2-proxy\n  images: [{name: a}]\n")
        argo = ("argo/expected.yaml", "    path: common/dex/overlays/oauth2-proxy\n",
                "    path: common/dex/overlays/oauth2-proxy\n    kustomize: {images: [{name: a}]}\n")
        release = ("pass/expected.yaml", "    - kustomize:\n", "    - kustomize:\n        images: [{name: a}]\n")
        msg = "images: not allowed on either side (check_rules.py R5), but "
        for edits, want in (((flux,), ["module dex: " + msg + "Kustomization dex sets it"]),
                            ((argo,), ["module dex: " + msg + "Application dex sets it"]),
                            ((argo, flux), ["module dex: " + msg + "Application dex sets it", "module dex: " + msg + "Kustomization dex sets it"]),
                            ((release,), ["module keelson-tls: " + msg + "HelmRelease keelson-tls sets it"])):
            with self.subTest(want=want):
                fails = [line for line in self.edited(*edits).splitlines() if line.startswith("FAIL")]
                self.assertEqual(fails, [f"FAIL pass: {w}" for w in want])

    def test_patch_count_fails(self):  # #400
        """The first patches are equal, so only the count can tell."""
        self.add("pass")
        f = self.golden / "pass/expected.yaml"
        docs = list(yaml.safe_load_all(f.read_text()))
        spec = next(d for d in docs if d["metadata"]["name"] == "dashboard")["spec"]
        spec["patches"].append(spec["patches"][0])
        f.write_text(yaml.safe_dump_all(docs))
        self.assertIn("module dashboard: patches: 3 under Flux, 2 in the twin", run_main(self.golden)[1])

    def test_missing_module_label_fails(self):  # #400
        out = self.edited(*((f, ", keelson.io/module: dex}", "}") for f in ("argo/expected.yaml", "pass/expected.yaml")))
        self.assertIn("module None: dex, dex has no keelson.io/module label", out)

    def test_several_sources_or_applications_fail(self):  # #400
        argo = "argo/expected.yaml"
        text = (FIXTURES / argo).read_text()
        dex = next(d for d in text.split("---\n") if "  name: dex\n" in d)
        source = dex.partition("  source:\n")[2]
        sources = "  sources:\n  -" + source[3:] + "  - {repoURL: x, targetRevision: y, path: z}\n"
        self.assertIn("module dex: source: 2 sources in the twin, want exactly one", self.edited((argo, "  source:\n" + source, sources)))
        self.assertIn("module dex: 2 Applications in the twin, want exactly one", self.edited((argo, dex, dex + "---\n" + dex)))

    def test_twin_chart_that_ignores_fields_fails(self):  # #400
        ignore = "  ignoreDifferences: [{kind: Secret, name: s, jsonPointers: [/data]}]\n"
        out = self.edited(("argo/expected.yaml", "        component: tls\n        domain: kubeflow.example.com\n",
                           "        component: tls\n        domain: kubeflow.example.com\n" + ignore))
        self.assertIn("module keelson-tls: ignore: the twin ignores fields", out)

    def test_no_module_compared_fails(self):  # #400
        self.add("pass")
        for f in ("argo/expected.yaml", "pass/expected.yaml"):
            (self.golden / f).write_text("")
        with mock.patch.object(fp, "twin_error", return_value=None):  # it would report the empty twin first
            code, out = run_main(self.golden)
        self.assertEqual((code, out), (1, "FAIL pass: no module compared\nflux-parity: 1 scenarios, 0 modules compared, 1 problem(s)\n"))

    def test_patches_in_another_order_fail(self):
        self.add("pass")
        f = self.golden / "pass/expected.yaml"
        docs = list(yaml.safe_load_all(f.read_text()))
        next(d for d in docs if d["metadata"]["name"] == "dashboard")["spec"]["patches"].reverse()
        f.write_text(yaml.safe_dump_all(docs))
        self.assertIn("module dashboard: patches[0]: a keep patch only under Flux", run_main(self.golden)[1])

    def test_helmrelease_differences_fail(self):
        flux, argo = "pass/expected.yaml", "argo/expected.yaml"
        for file, old, new, want in (
                (flux, "targetNamespace: istio-system", "targetNamespace: other", "module keelson-tls: HelmRelease keelson-tls: namespace: 'other'"),
                (flux, "component: tls", "component: tlss", "module keelson-tls: HelmRelease keelson-tls: values.component"),
                (flux, "ref: {tag: 0.6.0}", "ref: {tag: 0.6.1}", "HelmRelease keelson-profiles-access: version: '0.6.1' under Flux"),
                (flux, "releaseName: keelson-tls", "releaseName: tls", "module keelson-tls: release: releaseName is 'tls', want 'keelson-tls'"),
                (flux, "  name: keelson-profiles\n", "  name: keelson-profiles-x\n", "module keelson-profiles: release: no HelmRelease is named"),
                (argo, "    helm:\n", "    helm:\n      parameters: []\n", "module keelson-tls: helm: the twin sets parameters")):
            with self.subTest(want=want):
                self.assertIn(want, self.edited((file, old, new)))

    def test_every_release_of_a_split_module_is_compared(self):
        """The second release differs, the first does not."""
        text = (FIXTURES / "pass/expected.yaml").read_text()
        head, sep, tail = text.rpartition("alice@example.com")
        self.add("pass")
        (self.golden / "pass/expected.yaml").write_text(head + "eve@example.com" + tail)
        self.assertIn("module keelson-profiles: HelmRelease keelson-profiles-access: values.profiles[0].owner", run_main(self.golden)[1])

    def test_release_name_of_the_twin_wins(self):
        out = self.edited(("argo/expected.yaml", "    helm:\n", "    helm:\n      releaseName: tls\n"))
        self.assertIn("module keelson-tls: release: releaseName is 'keelson-tls', want 'tls'", out)

    def test_module_of_the_wrong_kind_or_without_a_module_file_fails(self):
        self.assertIn("module dex: kind: ['Kustomization'] under Flux, want HelmRelease", self.edited(
            ("argo/expected.yaml", "path: common/dex/overlays/oauth2-proxy", "chart: dex")))
        self.assertIn("module other: edges: no module file", self.edited(
            ("pass/expected.yaml", "keelson.io/module: dex", "keelson.io/module: other")))

    def test_values_may_differ_in_the_engine_only(self):
        self.assertIn("values: gitops differs", self.edited(("pass/values.yaml", "  engine: flux\n", "  engine: flux\n  other: 1\n")))
        self.assertIn("gitops.engine is not flux", self.edited(("pass/values.yaml", "engine: flux", "engine: argocd")))
        self.assertEqual(fp.diff({"a": 1, "b": [1]}, {"a": True, "b": [1, 2]}), ["a", "b"])

    def test_bad_twin_or_unreadable_render_fails(self):
        for edits, want in (((("pass/twin", "argo", "gone"),), "twin names 'gone'"),
                            ((("pass/twin", "argo", "pass"),), "which is a Flux scenario too"),
                            ((("pass/expected.yaml", "kind: HelmRelease", "kind: HelmThing"),), "no reader for kind HelmThing")):
            with self.subTest(want=want):
                out = self.edited(*edits)
                self.assertIn(want, out)
                self.assertIn("0 modules compared", out)

    def test_flux_scenario_that_renders_applications_fails(self):
        self.add("pass")
        shutil.copy(self.golden / "argo/expected.yaml", self.golden / "pass/expected.yaml")
        self.assertIn("Application istio belongs to the other engine", run_main(self.golden)[1])

    def test_no_twin_passes_and_no_scenario_fails(self):
        self.assertEqual(run_main(self.golden), (0, "flux-parity: no Flux scenario yet\n"))
        self.assertEqual(run_main(self.golden / "gone")[0], 1)


class FieldPath(unittest.TestCase):
    def test_both_encodings_give_one_path(self):
        for jq, pointer in ((".webhooks[]?.failurePolicy", "/webhooks/0/failurePolicy"), (".a.b", "/a/b")):
            with self.subTest(jq=jq):
                self.assertEqual(fp.field_path(jq), fp.field_path(pointer))

    def test_anything_else_matches_only_itself(self):
        for field in ('.webhooks[] | select(.name == "a")', "kube-controller-manager", "/webhooks/10/a", "/webhooks/1/a", "/a/0", "/a/0/b", "/a/webhooks/0/b", "/webhooks/0"):
            self.assertEqual(fp.field_path(field), field)


if __name__ == "__main__":
    unittest.main()
