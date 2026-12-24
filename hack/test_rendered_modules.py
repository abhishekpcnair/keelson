"""Unit tests for hack/rendered_modules.py (#380). Run: python3 -m unittest hack/test_rendered_modules.py"""
import pathlib
import sys
import tempfile
import unittest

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


class Documents(unittest.TestCase):
    def test_three_way_split(self):
        r = read(APP, PROJECT, PROFILE, "")
        self.assertEqual(([m.name for m in r.modules], [d["kind"] for _, d in r.resources], r.errors, r.files),
                         (["dex"], ["Profile"], [], ["out.yaml"]))

    def test_flux_kustomization_fails_with_the_kind_named(self):
        r = read(APP, FLUX, file="flux.yaml")
        self.assertEqual(r.errors, ["flux.yaml: no reader for kind Kustomization (kustomize.toolkit.fluxcd.io/v1); "
                                    "hack/rendered_modules.py must handle it"])
        self.assertEqual(r.resources, [])  # never checked as a plain resource

    def test_every_other_engine_kind_fails(self):
        for api, kind in (("helm.toolkit.fluxcd.io/v2", "HelmRelease"), ("source.toolkit.fluxcd.io/v1", "GitRepository"),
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
        rm.read_text("b.yaml", APP)  # a second render does not help the first
        self.assertEqual(len(rm.count_errors(r)), 1)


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
        self.assertTrue(all(m.counted and m.order is not None and m.source for m in r.modules))


if __name__ == "__main__":
    unittest.main()
