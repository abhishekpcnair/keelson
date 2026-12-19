"""Engine guard (#162): a translation may return `namespace` only for a kustomize module whose
registry `namespaces` is exactly [namespace]. Renders a temp copy of the chart with a changed
model-registry module file."""
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
VALUES = ROOT / "tests/golden/hub/values.yaml"
GUARD = "a translation may set the namespace only for a kustomize module whose namespaces is exactly [namespace]"


def render(edit=None, more={}):
    with tempfile.TemporaryDirectory() as tmp:
        chart = pathlib.Path(tmp) / "keelson"
        shutil.copytree(ROOT / "charts/keelson", chart)
        if edit:
            f = chart / "modules/model-registry.yaml"
            f.write_text(edit(f.read_text()))
        for name, old in more.items(): (chart / name).write_text((chart / name).read_text().replace(old, old.replace("hub", "hubx")))
        return subprocess.run(["helm", "template", "keelson", str(chart), "-f", str(VALUES)],
                              capture_output=True, text=True)


class EngineGuard(unittest.TestCase):
    def test_unchanged_module_renders(self):
        self.assertEqual(render().returncode, 0)

    def test_extra_namespace_fails(self):
        r = render(lambda t: t.replace("namespaces: [kubeflow-user-example-com]",
                                       "namespaces: [kubeflow-user-example-com, kubeflow]"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("module model-registry: " + GUARD, r.stderr)

    def test_only_hub_returns_after_keep(self):  # #170: rename translation hub to hubx
        self.assertIn("module model-registry: translation hubx returns afterKeep", render(more={"modules/model-registry.yaml": "[hub]",
            "modules/model-catalog.yaml": "[hub]", "templates/_engine.tpl": '"hub" "mlflow"', "templates/_translate_hub.tpl": 'translate.hub" '}).stderr)


class TranslationPath(unittest.TestCase):
    """#172: a translation may return `path` only for a kustomize module, only a path in its
    source.optionPaths, and only one translation per module."""

    def render_with(self, module, old, new, extra=""):
        with tempfile.TemporaryDirectory() as tmp:
            chart, f = pathlib.Path(tmp) / "keelson", pathlib.Path(tmp) / "values.yaml"
            shutil.copytree(ROOT / "charts/keelson", chart)
            m = chart / f"modules/{module}.yaml"
            self.assertIn(old, m.read_text())
            m.write_text(m.read_text().replace(old, new))
            f.write_text((ROOT / "tests/golden/kserve-jwt/values.yaml").read_text() + extra)
            return subprocess.run(["helm", "template", "keelson", str(chart), "-f", str(f)], capture_output=True, text=True)

    def test_listed_path_renders(self):
        r = self.render_with("cluster-local-gateway", "", "")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("path: common/istio/cluster-local-gateway/overlays/m2m-auth", r.stdout)

    def test_bad_path_fails(self):
        mlflow = "profiles: [{name: a, owner: a@example.com, mlflow: {enabled: true}}]\n"
        for module, old, new, extra, want in (
                ("cluster-local-gateway", "optionPaths: [common/istio/cluster-local-gateway/overlays/m2m-auth]",
                 "optionPaths: [common/istio/cluster-local-gateway/base]", "",
                 "module cluster-local-gateway: translation path common/istio/cluster-local-gateway/overlays/m2m-auth is not in source.optionPaths"),
                ("cluster-local-gateway", "[clusterLocalGateway]", "[clusterLocalGateway, clusterLocalGateway]", "",
                 "module cluster-local-gateway: two translations set the path"),
                ("mlflow", "translations: [mlflow]", "translations: [mlflow, clusterLocalGateway]", mlflow,
                 "module mlflow: a translation may set the path only for a kustomize module"),
                ("mlflow", "  values:\n", "  optionPaths: [x]\n  values:\n", "",
                 "modules/mlflow.yaml: source.optionPaths is not allowed for source.type helm")):
            with self.subTest(want=want):
                self.assertIn(want, self.render_with(module, old, new, extra).stderr)


class DuplicateAppName(unittest.TestCase):
    """ADR 0009: a module named mlflow-mlflow-other collides with the instance of profile mlflow-other,
    even in another wave."""

    def test_colliding_name_fails(self):
        values = ROOT / "tests/golden/mlflow-profiles/values.yaml"
        with tempfile.TemporaryDirectory() as tmp:
            chart = pathlib.Path(tmp) / "keelson"
            shutil.copytree(ROOT / "charts/keelson", chart)
            old = chart / "modules/keelson-mlflow.yaml"
            (chart / "modules/mlflow-mlflow-other.yaml").write_text(
                old.read_text().replace("name: keelson-mlflow", "name: mlflow-mlflow-other"))
            old.unlink()
            r = subprocess.run(["helm", "template", "keelson", str(chart), "-f", str(values)],
                               capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Application name mlflow-mlflow-other is produced twice", r.stderr)


class KeepGuard(unittest.TestCase):
    """#166, #289: `keep` is a list of crds, pvcs and namespaces, with no duplicates, on a kustomize module."""

    def render_with(self, module, edit):
        with tempfile.TemporaryDirectory() as tmp:
            chart = pathlib.Path(tmp) / "keelson"
            shutil.copytree(ROOT / "charts/keelson", chart)
            f = chart / f"modules/{module}.yaml"
            f.write_text(edit(f.read_text()))
            return subprocess.run(["helm", "template", "keelson", str(chart), "-f", str(ROOT / "tests/golden/kind-core/values.yaml")],
                                  capture_output=True, text=True)

    def test_unchanged_registry_renders(self):
        r = self.render_with("pipelines", lambda t: t)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("argocd.argoproj.io/sync-options: Prune=false", r.stdout)

    def test_bad_keep_fails(self):
        for module, old, new, want in (
                ("pipelines", "keep: [crds, pvcs]", "keep: [crds, secrets]", "keep item secrets is not crds, pvcs or namespaces"),
                ("kserve", "keep: [crds, namespaces]", "keep: [crds, namespace]", "keep item namespace is not crds, pvcs or namespaces"),
                ("pipelines", "keep: [crds, pvcs]", "keep: crds", "keep must be a list"),
                ("pipelines", "keep: [crds, pvcs]", "keep: [pvcs, pvcs]", "keep has a duplicate item"),
                ("mlflow", "translations: [mlflow]", "translations: [mlflow]\nkeep: [pvcs]", "keep is only for source.type kustomize")):
            with self.subTest(new=new):
                r = self.render_with(module, lambda t: t.replace(old, new))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(f"modules/{module}.yaml: {want}", r.stderr)


class MlflowSidecar(unittest.TestCase):
    """#220 amendments 24, 26: the keelson-mlflow component renders Sidecar keelson-ml-pipeline-mlflow only with a
    linked profile, and fails without the re-stated egress hosts."""

    def render(self, values, restated=None):
        with tempfile.TemporaryDirectory() as tmp:
            chart, f = pathlib.Path(tmp) / "keelson", pathlib.Path(tmp) / "values.yaml"
            shutil.copytree(ROOT / "charts/keelson", chart)
            if restated is not None:
                (chart / "restated/istio-default-sidecar-egress.yaml").write_text(restated)
            f.write_text(values)
            return subprocess.run(["helm", "template", "keelson", str(chart), "-f", str(f)], capture_output=True, text=True)

    def test_no_linked_profile_no_sidecar(self):
        r = self.render("component: mlflow\nprofiles: [{name: a, owner: a@example.com, mlflow: {enabled: true}}]\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("kind: VirtualService", r.stdout)
        self.assertNotIn("kind: Sidecar", r.stdout)

    def test_hosts_in_profiles_order(self):
        r = self.render("component: mlflow\nprofiles:\n" + "".join(
            f"  - {{name: {p}, owner: a@example.com, mlflow: {{enabled: true, trackPipelines: true}}}}\n" for p in "ba"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('- "istio-system/*"\n        - "b/mlflow.b.svc.cluster.local"\n'
                      '        - "a/mlflow.a.svc.cluster.local"\n', r.stdout)

    def test_restated_hosts_empty_fails(self):
        r = self.render("component: mlflow\nprofiles: [{name: a, owner: a@example.com, "
                        "mlflow: {enabled: true, trackPipelines: true}}]\n", restated="# empty\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("restated/istio-default-sidecar-egress.yaml is missing", r.stderr)


if __name__ == "__main__":
    unittest.main()
