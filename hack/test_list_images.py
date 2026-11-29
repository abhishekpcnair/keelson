"""Unit tests for hack/list_images.py. Run: python3 -m unittest hack/test_list_images.py"""
import json
import pathlib
import sys
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import list_images  # noqa: E402

DEPLOYMENT = """
apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      initContainers:
        - {name: init, image: quay.io/a/init:1}
      containers:
        - {name: app, image: "ghcr.io/b/app:2"}
        - {name: side, image: ghcr.io/b/app:2}
---
apiVersion: batch/v1
kind: CronJob
spec:
  jobTemplate:
    spec:
      template:
        spec:
          containers:
            - {name: job, image: docker.io/c/job:3}
"""


WORKSPACEKIND = """
apiVersion: kubeflow.org/v1beta1
kind: WorkspaceKind
spec:
  podTemplate:
    options:
      imageConfig:
        spawner: {default: jupyter-scipy}
        values:
          - id: jupyter-scipy
            spec: {image: "ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter-scipy:v1.9.2", imagePullPolicy: IfNotPresent}
          - id: broken
            spec: {imagePullPolicy: Always}
"""


class ImagesIn(unittest.TestCase):
    def test_collects_workspacekind_image_options(self):
        self.assertEqual(
            list_images.images_in(WORKSPACEKIND),
            {"ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter-scipy:v1.9.2"},
        )

    def test_workspacekind_without_image_config_has_no_images(self):
        self.assertEqual(list_images.images_in("kind: WorkspaceKind\nspec: {podTemplate: {}}\n"), set())

    def test_collects_containers_and_init_containers_once_each(self):
        self.assertEqual(
            list_images.images_in(DEPLOYMENT),
            {"quay.io/a/init:1", "ghcr.io/b/app:2", "docker.io/c/job:3"},
        )

    def test_ignores_image_keys_outside_container_lists(self):
        manifests = "kind: Notebook\nspec:\n  image: ghcr.io/not/listed:1\n  template: {image: also-not}\n"
        self.assertEqual(list_images.images_in(manifests), set())

    def test_ignores_containers_without_a_string_image(self):
        manifests = "kind: Pod\nspec:\n  containers:\n    - {name: a}\n    - {name: b, image: 5}\n"
        self.assertEqual(list_images.images_in(manifests), set())


ROOT = pathlib.Path(__file__).resolve().parent.parent


class ReleaseValues(unittest.TestCase):
    """hack/release-values.yaml must turn on every module and every WorkspaceKind (#141)."""

    values = yaml.safe_load((ROOT / "hack/release-values.yaml").read_text())

    def test_every_module_file_has_an_enabled_entry(self):
        modules = {yaml.safe_load(f.read_text())["name"] for f in (ROOT / "charts/keelson/modules").glob("*.yaml")}
        listed = self.values.get("modules") or {}
        self.assertEqual(sorted(modules - set(listed)), [], "modules missing from hack/release-values.yaml")
        self.assertEqual(sorted(set(listed) - modules), [], "hack/release-values.yaml names unknown modules")
        for name, settings in listed.items():
            self.assertIs((settings or {}).get("enabled"), True, f"{name} is not enabled")

    def test_every_workspace_kind_is_listed(self):
        schema = json.loads((ROOT / "charts/keelson/values.schema.json").read_text())
        options = schema["properties"]["workspaces"]["properties"]["kinds"]["items"]["enum"]
        self.assertEqual(sorted(self.values["workspaces"]["kinds"]), sorted(options))

    def test_only_kind_has_a_platform_path(self):
        # Advisor ruling on #141: the release image set renders platform generic and leaves out
        # only the Kind overlay. A new platform key would silently drop its images from the SBOMs.
        for f in sorted((ROOT / "charts/keelson/modules").glob("*.yaml")):
            paths = (yaml.safe_load(f.read_text()).get("source") or {}).get("platformPaths") or {}
            extra = sorted(set(paths) - {"kind"})
            self.assertEqual(extra, [], f"{f.name}: platformPaths {extra}: add a release-values render for that platform")


class UpstreamSource(unittest.TestCase):
    def test_kustomize_source_is_returned(self):
        src = {"repoURL": "https://github.com/kubeflow/manifests", "path": "common/dex/base", "targetRevision": "26.10.0"}
        self.assertEqual(list_images.upstream_source({"spec": {"source": src}}), src)

    def test_keelson_chart_component_is_skipped(self):
        src = {"repoURL": "ghcr.io/o/charts", "chart": "keelson", "targetRevision": "0.1.0"}
        self.assertIsNone(list_images.upstream_source({"spec": {"source": src}}))


class ImagesDocument(unittest.TestCase):
    def test_modules_and_digests_are_sorted(self):
        doc = list_images.images_document({"b": ["x:1"], "a": ["y:2"]}, {"y:2": "sha256:" + "2" * 64, "x:1": "sha256:" + "1" * 64})
        self.assertEqual(list(doc), ["modules", "digests"])
        self.assertEqual(list(doc["modules"]), ["a", "b"])
        self.assertEqual(list(doc["digests"]), ["x:1", "y:2"])


if __name__ == "__main__":
    unittest.main()


class ChartImages(unittest.TestCase):
    """Helm chart Applications (#161): self-source skipped, third-party rendered from the chart cache."""

    def app(self, repo="ghcr.io/mlflow/charts", chart="mlflow"):
        return {"metadata": {"name": "mlflow-a"},
                "spec": {"destination": {"namespace": "a"},
                         "source": {"repoURL": repo, "chart": chart, "targetRevision": "3.18.0",
                                    "helm": {"valuesObject": {"fullnameOverride": "mlflow"}}}}}

    def test_self_source_skipped(self):
        self.assertEqual(list_images.chart_images(self.app("ghcr.io/abhishekpcnair/charts", "keelson"), pathlib.Path("/nope")),
                         (None, None))

    def test_missing_cache_is_an_error(self):
        images, err = list_images.chart_images(self.app(), pathlib.Path("/nope"))
        self.assertIsNone(images)
        self.assertIn("run 'make chart-cache'", err)

    def test_default_image_listed_and_other_image_fails(self):
        import tempfile
        from unittest import mock
        import helm_check
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "mlflow-3.18.0.tgz").write_text("")
            good = "kind: Deployment\nspec: {template: {spec: {containers: [{name: m, image: ghcr.io/mlflow/mlflow:v3.18.0-full}]}}}\n"
            with mock.patch.object(helm_check, "render_chart", return_value=(0, good)):
                self.assertEqual(list_images.chart_images(self.app(), pathlib.Path(d)),
                                 (["ghcr.io/mlflow/mlflow:v3.18.0-full"], None))
            bad = good.replace("ghcr.io/mlflow/mlflow:v3.18.0-full", "docker.io/evil/mlflow:1")
            with mock.patch.object(helm_check, "render_chart", return_value=(0, bad)):
                images, err = list_images.chart_images(self.app(), pathlib.Path(d))
        self.assertIsNone(images)
        self.assertIn("not the chart's defaults", err)
