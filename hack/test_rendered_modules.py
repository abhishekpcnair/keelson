"""Unit tests for hack/rendered_modules.py (#380). Run: python3 -m unittest hack/test_rendered_modules.py"""
import pathlib
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rendered_modules as rm  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent
LABELS = "labels: {app.kubernetes.io/part-of: keelson, keelson.io/module: dex}"
APP = f"""\
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: dex
  {LABELS}
  annotations: {{argocd.argoproj.io/sync-wave: "10"}}
spec:
  destination: {{namespace: auth}}
  ignoreDifferences:
    - {{group: rbac.authorization.k8s.io, kind: ClusterRole, name: admin, jsonPointers: [/rules]}}
    - {{group: admissionregistration.k8s.io, kind: ValidatingWebhookConfiguration, name: v, jqPathExpressions: [".webhooks[]?.caBundle"]}}
  source:
    repoURL: https://github.com/kubeflow/manifests/
    targetRevision: 26.10.0
    path: common/dex/base
    kustomize:
      patches:
        - target: {{kind: PersistentVolumeClaim, version: v1}}
          patch: |-
            # purpose: keep
            metadata:
              annotations:
                argocd.argoproj.io/sync-options: Prune=false,Delete=false
        - target: {{kind: Deployment, name: dex}}
          patch: |-
            # purpose: replicas
            spec: {{replicas: 2}}
"""
CHART_APP = f"""\
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: mlflow-team-a
  labels: {{app.kubernetes.io/part-of: keelson, keelson.io/module: mlflow, keelson.io/instance: team-a}}
spec:
  destination: {{namespace: team-a}}
  source:
    repoURL: ghcr.io/mlflow/charts
    chart: mlflow
    targetRevision: 3.18.0
    helm: {{releaseName: mlflow, valuesObject: {{fullnameOverride: mlflow}}}}
"""
PROJECT = "apiVersion: argoproj.io/v1alpha1\nkind: AppProject\nmetadata: {name: keelson}\n"
# Component mode output (ADR 0004): labelled like a module, but not a delivery object.
PROFILE = f"apiVersion: kubeflow.org/v1\nkind: Profile\nmetadata:\n  name: team-a\n  {LABELS}\n"
FLUX = f"apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: dex\n  {LABELS}\n"
ALERT = "apiVersion: notification.toolkit.fluxcd.io/v1beta3\nkind: Alert\nmetadata: {name: dex}\n"
FIXTURES = REPO / "tests/fixtures/flux/rules"


def read(*docs, file="out.yaml"):
    return rm.read_text(file, "---\n".join(docs))


class Record(unittest.TestCase):
    def test_kustomize_application(self):
        (m,) = read(APP).modules
        self.assertEqual((m.file, m.kind, m.name, m.engine), ("out.yaml", "Application", "dex", "argocd"))
        self.assertEqual((m.module, m.instance, m.order, m.edges, m.namespace), ("dex", None, "10", [], "auth"))
        s = m.source
        self.assertEqual((s.repo, s.revision, s.path, s.chart, s.values),
                         ("https://github.com/kubeflow/manifests", "26.10.0", "common/dex/base", None, {}))
        self.assertEqual([p["target"]["kind"] for p in m.patches], ["PersistentVolumeClaim", "Deployment"])
        self.assertEqual(m.keep, ["PersistentVolumeClaim"])
        self.assertEqual(m.ignore, [
            ("rbac.authorization.k8s.io", "ClusterRole", "admin", ("/rules",)),
            ("admissionregistration.k8s.io", "ValidatingWebhookConfiguration", "v", (".webhooks[]?.caBundle",))])
        self.assertTrue(m.counted)

    def test_chart_application(self):
        (m,) = read(CHART_APP).modules
        self.assertEqual((m.module, m.instance, m.order, m.namespace), ("mlflow", "team-a", None, "team-a"))
        s = m.source
        self.assertEqual((s.repo, s.chart, s.version, s.release, s.path, s.values, s.patches),
                         ("ghcr.io/mlflow/charts", "mlflow", "3.18.0", "mlflow", None, {"fullnameOverride": "mlflow"}, []))

    def test_bare_application_still_gives_a_record(self):
        (m,) = read("apiVersion: argoproj.io/v1alpha1\nkind: Application\n").modules
        self.assertEqual((m.name, m.module, m.sources, m.source, m.patches, m.counted), ("<unnamed>", None, [], None, [], False))

    def test_multiple_sources(self):
        doc = {"spec": {"sources": [{"repoURL": "a", "targetRevision": 1, "path": "p"}, {"repoURL": "b", "chart": "c"}]}}
        m = rm.argocd_application("f", doc)
        self.assertEqual([(s.repo, s.revision) for s in m.sources], [("a", "1"), ("b", "")])


class Patches(unittest.TestCase):
    """Amendment after wave 1: a patches value that is not a list is an error, not "no patches"."""

    def test_argocd_patches_that_are_not_a_list_fail(self):
        for bad in ("{a: b}", "'# purpose: x'", "[oops]", "[{patch: x}, 3]"):
            with self.subTest(bad):
                r = read(APP.split("      patches:")[0] + f"      patches: {bad}\n")
                self.assertEqual(r.errors, ["out.yaml: Application dex: kustomize.patches is not a list of {patch, target} entries; "
                                            "its patches were not checked"])
                self.assertEqual((r.modules[0].errors, r.modules[0].patches), (r.errors, []))

    def test_kustomize_that_is_not_a_mapping_fails(self):  # #400
        hr = "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata: {name: tls}\nspec:\n  postRenderers: [{}, {kustomize: %s}]\n"
        for bad in ("[{patch: x}]", "text", "[]", "false"):
            with self.subTest(bad):
                r = read(APP.split("    kustomize:")[0] + f"    kustomize: {bad}\n", hr % bad)
                self.assertEqual(r.errors, [f"out.yaml: {what}.kustomize is not a mapping; its patches were not checked".replace("dex.", "dex: ")
                                            for what in ("Application dex", "HelmRelease tls: spec.postRenderers[1]")])
                self.assertEqual([m.patches for m in r.modules], [[], []])

    def test_missing_or_empty_patches_are_no_error(self):
        r = read(APP.split("    kustomize:")[0] + "    kustomize:\n")
        self.assertEqual((r.errors, r.modules[0].patches), ([], []))
        for tail in ("", "      patches:\n", "      patches: []\n"):
            r = read(APP.split("      patches:")[0] + tail)
            self.assertEqual((r.errors, r.modules[0].patches), ([], []))

    def test_flux_patches_that_are_not_a_list_fail(self):
        ks = FLUX + "spec:\n  patches: {patch: x}\n"
        hr = "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata: {name: tls}\nspec:\n  postRenderers: %s\n"
        r = read(ks, hr % "{kustomize: {}}", hr % "[{kustomize: {patches: {patch: x}}}]", hr % "[{kustomize: {patches: [{patch: x}]}}, {}]")
        self.assertEqual([e.partition(" is not a list")[0] for e in r.errors], [
            "out.yaml: Kustomization dex: spec.patches", "out.yaml: HelmRelease tls: spec.postRenderers",
            "out.yaml: HelmRelease tls: spec.postRenderers[0].kustomize.patches"])
        self.assertEqual([len(m.patches) for m in r.modules], [0, 0, 0, 1])


class FluxRecord(unittest.TestCase):
    """#386: the four Flux kinds give the record of #380. The fixture is the ADR 0012 samples."""

    @classmethod
    def setUpClass(cls):
        cls.render = rm.read(FIXTURES / "pass.yaml")
        cls.by_name = {m.name: m for m in cls.render.modules}

    def test_every_document_is_read(self):
        r = self.render
        self.assertEqual((r.errors, r.resources, rm.count_errors(r)), ([], [], []))
        self.assertEqual([(m.kind, m.name) for m in r.modules], [
            ("Kustomization", "istio"), ("Kustomization", "oauth2-proxy"), ("Kustomization", "dex"), ("Kustomization", "dashboard"),
            ("HelmRelease", "keelson-profiles"), ("HelmRelease", "keelson-profiles-access"), ("HelmRelease", "keelson-tls")])
        self.assertEqual([(o.kind, o.name, o.namespace, o.url, o.ref, o.pin) for o in r.origins], [
            ("GitRepository", "keelson-upstream-26-10-0", "flux-system", "https://github.com/kubeflow/manifests", {"tag": "26.10.0"}, "26.10.0"),
            ("OCIRepository", "keelson-chart-0-6-0", "flux-system", "oci://ghcr.io/abhishekpcnair/charts/keelson", {"tag": "0.6.0"}, "0.6.0")])
        self.assertTrue(all(m.engine == "flux" and m.order is None and m.counted and len(m.sources) == 1 for m in r.modules))

    def test_kustomization(self):
        m = self.by_name["dashboard"]
        self.assertEqual((m.module, m.instance, m.edges, m.namespace), ("dashboard", None, ["istio", "oauth2-proxy", "dex"], None))
        s = m.source
        self.assertEqual((s.repo, s.revision, s.path, s.chart, s.release, s.values),
                         ("https://github.com/kubeflow/manifests", "26.10.0", "applications/dashboard/overlays/istio", None, None, {}))
        self.assertEqual((s.ref, s.origin.name), (("GitRepository", "flux-system", "keelson-upstream-26-10-0"), "keelson-upstream-26-10-0"))
        self.assertEqual([p["target"]["kind"] for p in m.patches], ["Deployment", "CustomResourceDefinition", "PersistentVolumeClaim"])
        self.assertEqual(sorted(s.kustomize), ["patches"])
        self.assertEqual(m.keep, ["CustomResourceDefinition", "PersistentVolumeClaim"])
        self.assertEqual(m.ignore, [("rbac.authorization.k8s.io", "ClusterRole", "kubeflow-admin", ("/rules",))])
        self.assertEqual(self.by_name["istio"].ignore, [("admissionregistration.k8s.io", "ValidatingWebhookConfiguration",
                                                         "istio-validator-istio-system", ("/webhooks/0/failurePolicy",))])

    def test_helmrelease(self):
        m = self.by_name["keelson-profiles"]
        self.assertEqual((m.module, m.edges, m.namespace, m.keep, m.ignore), ("keelson-profiles", [], "kubeflow", ["Profile"], []))
        s = m.source
        self.assertEqual((s.repo, s.chart, s.version, s.release, s.path), ("ghcr.io/abhishekpcnair/charts", "keelson", "0.6.0", "keelson-profiles", None))
        self.assertEqual(s.values["component"], "profiles")
        self.assertEqual([p["target"]["kind"] for p in m.patches], ["RoleBinding", "AuthorizationPolicy", "RequestAuthentication", "Profile"])
        access, tls = self.by_name["keelson-profiles-access"], self.by_name["keelson-tls"]
        self.assertEqual((access.module, access.keep, access.source.values), ("keelson-profiles", [], s.values))
        self.assertEqual((tls.keep, tls.namespace), (["*"], "istio-system"))  # keep: all

    def test_source_that_is_not_rendered_leaves_the_record_unresolved(self):
        spec = "spec:\n  path: ./common/dex/base\n  sourceRef: {kind: GitRepository, name: gone, namespace: other}\n"
        (m,) = read(FLUX + spec).modules
        self.assertEqual((m.source.ref, m.source.origin, m.source.repo, m.source.revision, m.source.path),
                         (("GitRepository", "other", "gone"), None, "", "", "common/dex/base"))
        (m,) = read(FLUX).modules
        self.assertEqual((m.source.ref, m.source.origin, m.errors), (None, None, []))

    def test_a_source_is_found_only_in_its_own_file_kind_and_namespace(self):
        git = "apiVersion: source.toolkit.fluxcd.io/v1\nkind: %s\nmetadata: {name: up, namespace: %s}\nspec: {url: 'https://x/', ref: {tag: v1}}\n"
        ks = FLUX.replace("name: dex", "name: dex\n  namespace: flux-system") + "spec: {sourceRef: {kind: GitRepository, name: up}}\n"
        self.assertEqual(read(git % ("GitRepository", "flux-system"), ks).modules[0].source.repo, "https://x")
        for other in (git % ("OCIRepository", "flux-system"), git % ("GitRepository", "tenant")):
            self.assertIsNone(read(other, ks).modules[0].source.origin)
        r = rm.read_text("a.yaml", git % ("GitRepository", "flux-system"))
        rm.read_docs("b.yaml", yaml.safe_load_all(ks), r)
        self.assertIsNone(r.modules[0].source.origin)

    def test_digest_pin_and_chart_url(self):
        oci = ("apiVersion: source.toolkit.fluxcd.io/v1\nkind: OCIRepository\nmetadata: {name: c}\n"
               "spec: {url: 'oci://ghcr.io/mlflow/charts/mlflow', ref: %s}\n")
        hr = "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata: {name: m}\nspec: {chartRef: {kind: OCIRepository, name: c}}\n"
        for ref, pin in (("{tag: 3.18.0, digest: 'sha256:ab'}", "3.18.0"), ("{digest: 'sha256:ab'}", "sha256:ab"), ("{semver: '3.x'}", "")):
            s = read(oci % ref, hr).modules[0].source
            self.assertEqual((s.repo, s.chart, s.revision), ("ghcr.io/mlflow/charts", "mlflow", pin))
        # A Kustomization may read an OCIRepository too: its URL is a repo, not a chart.
        s = read(oci % "{tag: v1}", FLUX + "spec: {sourceRef: {kind: OCIRepository, name: c}}\n").modules[0].source
        self.assertEqual((s.repo, s.chart), ("oci://ghcr.io/mlflow/charts/mlflow", None))

    def test_is_flux(self):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "values.yaml"
            for text, want in (("gitops: {engine: flux}\n", True), ("gitops: {engine: argocd}\n", False), ("gitops: flux\n", False), ("", False)):
                f.write_text(text)
                self.assertEqual(rm.is_flux(f), want, text)
            self.assertFalse(rm.is_flux(pathlib.Path(d) / "none.yaml"))


class Documents(unittest.TestCase):
    def test_three_way_split(self):
        r = read(APP, PROJECT, PROFILE, "")
        self.assertEqual(([m.name for m in r.modules], [d["kind"] for _, d in r.resources], r.errors, r.files),
                         (["dex"], ["Profile"], [], ["out.yaml"]))

    def test_unknown_flux_kind_fails_with_the_kind_named(self):
        r = read(APP, ALERT, file="flux.yaml")
        self.assertEqual(r.errors, ["flux.yaml: no reader for kind Alert (notification.toolkit.fluxcd.io/v1beta3); "
                                    "hack/rendered_modules.py must handle it"])
        self.assertEqual(r.resources, [])  # never checked as a plain resource

    def test_every_other_engine_kind_fails(self):
        # #386 reads four Flux kinds. A known kind under another Flux group is still an error.
        for api, kind in (("source.toolkit.fluxcd.io/v1", "HelmRepository"), ("source.toolkit.fluxcd.io/v1", "HelmChart"),
                          ("source.toolkit.fluxcd.io/v1", "Bucket"), ("source.toolkit.fluxcd.io/v1", "ExternalArtifact"),
                          ("image.toolkit.fluxcd.io/v1", "ImagePolicy"), ("source.toolkit.fluxcd.io/v1", "Kustomization"),
                          ("kustomize.toolkit.fluxcd.io/v1", "HelmRelease"), ("helm.toolkit.fluxcd.io/v2", "OCIRepository"),
                          ("argoproj.io/v1alpha1", "ApplicationSet"), ("argoproj.io/v1alpha1", "Rollout"),
                          ("notification.toolkit.fluxcd.io/v1", None)):
            with self.subTest(api=api, kind=kind):
                r = read(f"apiVersion: {api}\n" + (f"kind: {kind}\n" if kind else ""))
                self.assertEqual((len(r.errors), r.modules, r.resources), (1, [], []))
                self.assertIn(f"kind {kind} ({api})", r.errors[0])

    def test_other_groups_are_plain_resources(self):
        # kustomize.config.k8s.io also has a Kustomization kind; core v1 has no group.
        r = read("apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\n", "apiVersion: v1\nkind: Application\n")
        self.assertEqual((len(r.resources), r.modules, r.errors), (2, [], []))

    def test_list_items_are_read(self):
        # Amendment after wave 1: an engine object inside a List is read, never passed over as one plain resource.
        inner = {"apiVersion": "v1", "kind": "List", "items": [yaml.safe_load(ALERT), yaml.safe_load(PROFILE)]}
        r = rm.read_docs("l.yaml", [{"apiVersion": "v1", "kind": "List", "items": [yaml.safe_load(APP), inner]},
                                    {"apiVersion": "v1", "kind": "ConfigMapList", "items": [yaml.safe_load(FLUX)]}])
        self.assertEqual(([(m.kind, m.name, m.counted) for m in r.modules], [d["kind"] for _, d in r.resources]),
                         ([("Application", "dex", True), ("Kustomization", "dex", True)], ["Profile"]))
        self.assertEqual(len(r.errors), 1)
        self.assertIn("no reader for kind Alert", r.errors[0])

    def test_list_whose_items_are_not_a_list_fails(self):  # #400
        for bad in ({}, {"items": None}, {"items": {"a": 1}}, {"items": "x"}):
            with self.subTest(bad):
                r = rm.read_docs("l.yaml", [{"apiVersion": "v1", "kind": "List", **bad}])
                self.assertEqual((r.errors, r.resources),
                                 (["l.yaml: a kind: List has items that are not a list; its objects were not checked"], []))
        self.assertEqual(rm.read_docs("l.yaml", [{"apiVersion": "v1", "kind": "List", "items": []}]).errors, [])

    def test_other_kind_that_ends_in_list_is_a_plain_resource(self):
        r = rm.read_docs("l.yaml", [{"apiVersion": "example.com/v1", "kind": "AllowList", "items": "x"}])
        self.assertEqual((len(r.resources), r.modules, r.errors), (1, [], []))

    def test_read_walks_a_folder_and_keeps_empty_files(self):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "a.yaml").write_text(APP)
            (pathlib.Path(d) / "b.yaml").write_text("")
            r = rm.read(pathlib.Path(d))
        self.assertEqual(([pathlib.Path(f).name for f in r.files], len(r.modules)), (["a.yaml", "b.yaml"], 1))


class CountRule(unittest.TestCase):
    def errors(self, *docs, values=None):
        with tempfile.TemporaryDirectory() as d:
            if values is not None:
                (pathlib.Path(d) / "scn").mkdir()
                (pathlib.Path(d) / "scn/values.yaml").write_text(values)
            return rm.count_errors(read(*docs, file="render/scn.yaml"), pathlib.Path(d))

    def test_parent_with_an_application_passes(self):
        self.assertEqual(self.errors(APP, PROJECT, values="domain: example.com\n"), [])

    def test_parent_with_zero_applications_fails(self):
        for docs in ((), (PROJECT,), (PROFILE,)):
            (e,) = self.errors(*docs, values="domain: example.com\n")
            self.assertIn("render/scn.yaml: no delivery object", e)

    def test_unlabelled_application_is_not_counted(self):
        for app in (APP.replace("app.kubernetes.io/part-of: keelson, ", ""), APP.replace(", keelson.io/module: dex", ""),
                    APP.replace("part-of: keelson", "part-of: other")):
            self.assertEqual(len(self.errors(app, values="{}\n")), 1, app)

    def test_component_with_labelled_resources_and_zero_applications_passes(self):
        self.assertEqual(self.errors(PROFILE, PROFILE, values="component: profiles\n"), [])

    def test_component_with_an_application_fails(self):
        (e,) = self.errors(PROFILE, APP, values="component: profiles\n")
        self.assertIn("1 delivery object(s), but the scenario sets component:", e)

    def test_empty_component_value_is_a_parent(self):
        self.assertEqual(len(self.errors(PROFILE, values='component: ""\n')), 1)

    def test_no_values_file_or_no_scenarios_folder_is_a_parent(self):
        self.assertEqual(len(self.errors(PROFILE)), 1)
        self.assertEqual(len(rm.count_errors(read(PROFILE))), 1)
        self.assertEqual(rm.count_errors(read(APP)), [])

    def test_each_file_is_counted_alone(self):
        r = rm.read_docs("a.yaml", [])
        rm.read_docs("b.yaml", [yaml.safe_load(APP)], r)  # one Render: the second file does not help the first
        self.assertEqual((r.files, len(r.modules)), (["a.yaml", "b.yaml"], 1))
        (e,) = rm.count_errors(r)
        self.assertIn("a.yaml: no delivery object", e)

    def test_flux_objects_count(self):
        hr = FLUX.replace("kustomize.toolkit.fluxcd.io/v1", "helm.toolkit.fluxcd.io/v2").replace("Kustomization", "HelmRelease")
        for doc in (FLUX, hr):
            self.assertEqual(self.errors(doc, values="gitops: {engine: flux}\n"), [])
            self.assertEqual(len(self.errors(PROFILE, doc, values="component: profiles\n")), 1)
        git = "apiVersion: source.toolkit.fluxcd.io/v1\nkind: GitRepository\nmetadata:\n  name: up\n  " + LABELS + "\n"
        self.assertEqual(len(self.errors(git, values="{}\n")), 1)  # a source deploys nothing


class Goldens(unittest.TestCase):
    """Today's goldens: every one reads without error and meets the count rule; eight are components."""

    def test_goldens(self):
        golden, r = REPO / "tests/golden", rm.Render()
        for f in sorted(golden.glob("*/expected.yaml")):
            sub = rm.read_text(f"{f.parent.name}.yaml", f.read_text())
            self.assertEqual(sub.errors + rm.count_errors(sub, golden), [], f)
            r.modules += sub.modules
        components = [d.name for d in sorted(golden.iterdir()) if rm.is_component(d / "values.yaml")]
        self.assertEqual(len(components), 8, components)
        flux = [m for m in r.modules if m.engine == "flux"]  # the first Flux golden is flux-core (#392)
        self.assertTrue(all(m.counted and m.order is not None and m.source and m.engine == "argocd" for m in r.modules if m not in flux))
        self.assertTrue(flux and all(m.counted and m.order is None and m.source.origin and m.file.startswith("flux-") for m in flux))


if __name__ == "__main__":
    unittest.main()
