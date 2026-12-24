"""Unit tests for hack/list_images.py. Run: python3 -m unittest hack/test_list_images.py"""
import io
import json
import pathlib
import shutil
import sys
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import list_images  # noqa: E402
import rendered_modules as rm  # noqa: E402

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

    @unittest.skipUnless(shutil.which("helm"), "needs helm")
    def test_watch_kind_values_render_the_kind_overlay(self):
        # #211: --values is repeatable; the weekly image check adds hack/watch-kind-values.yaml.
        apps = {m.name: m for m in list_images.rendered_modules(
            str(ROOT / "charts/keelson"), [ROOT / "hack/release-values.yaml", ROOT / "hack/watch-kind-values.yaml"])}
        self.assertEqual(apps["oauth2-proxy"].source.path, "common/oauth2-proxy/overlays/m2m-dex-and-kind")
        self.assertIn("kserve", apps)  # the release modules stay on


class RenderedModules(unittest.TestCase):
    """#380: the render is read with hack/rendered_modules.py, and a render it can't read fails."""

    APP = ("apiVersion: argoproj.io/v1alpha1\nkind: Application\n"
           "metadata: {name: dex, labels: {app.kubernetes.io/part-of: keelson, keelson.io/module: dex}}\n"
           "spec: {source: {repoURL: https://github.com/kubeflow/manifests, path: common/dex/base, targetRevision: 26.10.0}}\n")

    def run_with(self, stdout):
        done = mock.Mock(returncode=0, stdout=stdout, stderr="")
        with mock.patch.object(list_images.subprocess, "run", return_value=done), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            return list_images.rendered_modules("chart"), err.getvalue()

    def test_modules_are_read_and_counted(self):
        mods, err = self.run_with(self.APP)
        self.assertEqual([(m.name, m.source.path) for m in mods], [("dex", "common/dex/base")])
        self.assertEqual(err, "list_images: read 1 module(s)\n")

    def test_unknown_engine_kind_fails_with_the_kind_named(self):
        flux = "---\napiVersion: source.toolkit.fluxcd.io/v1\nkind: HelmRepository\nmetadata: {name: dex}\n"  # #386 reads four Flux kinds
        with self.assertRaises(SystemExit) as e:
            self.run_with(self.APP + flux)
        self.assertIn("no reader for kind HelmRepository", str(e.exception))

    def test_render_without_a_delivery_object_fails(self):
        with self.assertRaises(SystemExit) as e:
            self.run_with("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x, labels: {keelson.io/module: dex}}\n")
        self.assertIn("a parent scenario must yield at least one", str(e.exception))

    def test_module_without_exactly_one_source_fails(self):
        """#409: only the first source is read, so a second or missing one would leave images out."""
        one = "source: {repoURL: https://github.com/kubeflow/manifests, path: common/dex/base, targetRevision: 26.10.0}"
        self.assertIn(one, self.APP)
        for spec, want in (("sources: [{repoURL: r, path: a}, {repoURL: r, path: b}]", "dex: 2 sources"),
                           ("project: x", "dex: 0 sources"),
                           ("source: {repoURL: r}", "dex: its source has no path and no chart"),
                           ("source: {repoURL: r, path: ''}", "dex: its source has no path and no chart"),  # #389
                           ("source: {repoURL: r, chart: ''}", "dex: its source has no path and no chart")):
            with self.subTest(spec=spec), self.assertRaises(SystemExit) as e:
                self.run_with(self.APP.replace(one, spec))
            self.assertIn(f"list_images: {want}", str(e.exception))


class UpstreamSource(unittest.TestCase):
    def test_kustomize_source_is_returned(self):
        src = {"repoURL": "https://github.com/kubeflow/manifests", "path": "common/dex/base", "targetRevision": "26.10.0"}
        self.assertEqual(list_images.upstream_source(rm.argocd_application("f", {"spec": {"source": src}})).raw, src)

    def test_keelson_chart_component_is_skipped(self):
        src = {"repoURL": "ghcr.io/o/charts", "chart": "keelson", "targetRevision": "0.1.0"}
        self.assertIsNone(list_images.upstream_source(rm.argocd_application("f", {"spec": {"source": src}})))


class ImagesDocument(unittest.TestCase):
    def test_modules_and_digests_are_sorted(self):
        doc = list_images.images_document({"b": ["x:1"], "a": ["y:2"]}, {"y:2": "sha256:" + "2" * 64, "x:1": "sha256:" + "1" * 64})
        self.assertEqual(list(doc), ["modules", "digests", "unpublished", "config"])
        self.assertEqual(list(doc["modules"]), ["a", "b"])
        self.assertEqual(list(doc["digests"]), ["x:1", "y:2"])
        self.assertEqual((doc["unpublished"], doc["config"]), ({}, {}))

    def test_unpublished_images_carry_their_reason(self):
        image = "kserve/kserve-kernelcachenode-agent:v0.21.0"
        doc = list_images.images_document({}, {}, [image])
        self.assertIn("#179", doc["unpublished"][image])


class ConfigFound(unittest.TestCase):
    """#180: images named only in config join the module and `config`."""

    ROW = {"kserve": {"issue": 180, "fields": {"ClusterStorageContainer/default": ["spec.container.image"]}}}

    def docs(self, image="kserve/storage-initializer:v1"):
        return [{"kind": "ClusterStorageContainer", "metadata": {"name": "default"}, "spec": {"container": {"image": image}}}]

    def run_with(self, docs, base):
        config = {}
        with mock.patch.dict(list_images.config_images.CONFIG_IMAGES, self.ROW, clear=True):
            found, errs = list_images.config_found("kserve", docs, base, config)
        return found, errs, list_images.images_document({"kserve": sorted(found)}, {}, (), config)

    def test_config_images_join_the_module(self):
        found, errs, doc = self.run_with(self.docs(), self.docs())
        self.assertEqual((found, errs), ({"kserve/storage-initializer:v1"}, []))
        self.assertEqual(doc["modules"], {"kserve": ["kserve/storage-initializer:v1"]})
        self.assertEqual(doc["config"], {"kserve/storage-initializer:v1":
                                         "kserve: ClusterStorageContainer/default spec.container.image (#180)"})

    def test_pair_may_change_the_tag_but_not_the_repository(self):
        """#223: a pinned pair is in `config` though the base build has `latest`."""
        pair = {"kserve": {"issue": 180, "fields": {"ConfigMap/cfg": [("art.image", "art.version")]}}}

        def cm(image, version):
            return [{"kind": "ConfigMap", "metadata": {"name": "cfg"},
                     "data": {"art": json.dumps({"image": image, "version": version})}}]
        for image, want in (("kserve/art", []), ("ghcr.io/fork/art", ["kserve: config image 'ghcr.io/fork/art:v2.0.0' "
                                                                       "is not in the upstream build (rule 2: no forked images)"])):
            config = {}
            with mock.patch.dict(list_images.config_images.CONFIG_IMAGES, pair, clear=True):
                found, errs = list_images.config_found("kserve", cm(image, "v2.0.0"), cm("kserve/art", "latest"), config)
            self.assertEqual((found, errs), ({f"{image}:v2.0.0"}, want))
            self.assertIn("art.image + art.version (#180)", config[f"{image}:v2.0.0"])

    def test_patched_config_image_fails_the_rule_2_backstop(self):
        """Only a pair may change its tag; a single field may change neither tag nor repository."""
        for image in ("ghcr.io/fork/storage-initializer:v1", "kserve/storage-initializer:v2"):
            _, errs, _ = self.run_with(self.docs(image), self.docs())
            self.assertEqual(errs, [f"kserve: config image '{image}' is not in the upstream build (rule 2: no forked images)"])

    def test_env_and_args_images_join_the_module_and_the_backstop(self):
        """#222: an env image and an args image are listed; a patch that changes one fails rule 2."""
        def docs(driver="ghcr.io/kubeflow/kfp-driver:2.18.0"):
            c = {"name": "api", "image": "ghcr.io/kubeflow/api:2", "env": [{"name": "DRIVER_IMAGE", "value": driver}],
                 "args": ["--executor-image", "quay.io/argoproj/argoexec:v4.1.6"]}
            return [{"kind": "Deployment", "metadata": {"name": "d"}, "spec": {"template": {"spec": {"containers": [c]}}}}]
        at = "spec.template.spec.containers[api]."
        row = {"pipelines": {"issue": 222, "fields": {"Deployment/d": [at + "env[DRIVER_IMAGE]", at + "args"]}}}
        config = {}
        with mock.patch.dict(list_images.config_images.CONFIG_IMAGES, row, clear=True):
            found, errs = list_images.config_found("pipelines", docs(), docs(), config)
            self.assertEqual((found, errs), ({"ghcr.io/kubeflow/kfp-driver:2.18.0", "quay.io/argoproj/argoexec:v4.1.6"}, []))
            self.assertEqual(config["quay.io/argoproj/argoexec:v4.1.6"], f"pipelines: Deployment/d {at}args (#222)")
            _, errs = list_images.config_found("pipelines", docs("ghcr.io/fork/kfp-driver:2.18.0"), docs(), {})
        self.assertEqual(errs, ["pipelines: config image 'ghcr.io/fork/kfp-driver:2.18.0' is not in the upstream build "
                                "(rule 2: no forked images)"])


AMD64 = "sha256:" + "a" * 64
INDEX = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json",
                    "manifests": [{"digest": AMD64, "platform": {"os": "linux", "architecture": "amd64"}}]}).encode()
CHALLENGE = 'Bearer realm="https://auth.example/token",service="r"'
LISTED = "example.io/up/agent:v1"
TABLE = {LISTED: {"module": "m", "workload": "DaemonSet/agent", "issue": 1,
                  "requiredNodeAffinity": {"key": "k", "operator": "In", "values": ["disabled"]}}}


def registry(answers):
    """A fake `get`: `answers` maps an image path part to a manifest status, or to an exception."""
    def get(url, headers):
        if url.startswith("https://auth.example/token"):
            if "token" in answers:
                return answers["token"], {}, b""
            return 200, {}, b'{"token": "t"}'
        for part, answer in answers.items():
            if f"/{part}/manifests/" in url:
                if isinstance(answer, Exception):
                    raise answer
                if answer == 401 or "Authorization" not in headers:
                    return 401, {"WWW-Authenticate": CHALLENGE}, b""
                return answer, {"Content-Type": "application/vnd.oci.image.index.v1+json"}, INDEX
        return 200, {"Content-Type": "application/vnd.oci.image.index.v1+json"}, INDEX
    return get


class ResolveDigests(unittest.TestCase):
    """#179: only a listed image may answer 401 or 404, and only on its manifest request."""

    def run_with(self, answers, images=(LISTED, "example.io/up/other:v1")):
        return list_images.resolve_digests(list(images), registry(answers), TABLE)

    def test_listed_image_404_stays_unpublished(self):
        digests, still, notes, errors = self.run_with({"up/agent": 404})
        self.assertEqual((still, errors), ([LISTED], []))
        self.assertEqual(digests, {"example.io/up/other:v1": AMD64})
        self.assertIn("unpublished: example.io/up/agent:v1 (HTTP 404, #1)", notes)

    def test_listed_image_401_stays_unpublished(self):
        _, still, _, errors = self.run_with({"up/agent": 401})
        self.assertEqual((still, errors), ([LISTED], []))

    def test_listed_image_published_now_is_resolved_with_a_note(self):
        digests, still, notes, errors = self.run_with({"up/agent": 200})
        self.assertEqual((still, errors), ([], []))
        self.assertEqual(digests[LISTED], AMD64)
        self.assertIn("published now", notes[0])

    def test_listed_image_5xx_fails(self):
        _, still, _, errors = self.run_with({"up/agent": 503})
        self.assertEqual(still, [])
        self.assertIn("HTTP 503", errors[0])

    def test_listed_image_token_failure_fails(self):
        _, still, _, errors = self.run_with({"up/agent": 404, "token": 500}, images=[LISTED])
        self.assertEqual(still, [])
        self.assertIn("token request returned HTTP 500", errors[0])

    def test_listed_image_network_error_fails(self):
        _, still, _, errors = self.run_with({"up/agent": ConnectionResetError("reset")}, images=[LISTED])
        self.assertEqual(still, [])
        self.assertEqual(len(errors), 1)

    def test_other_image_404_fails(self):
        _, still, _, errors = self.run_with({"up/other": 404})
        self.assertEqual(still, [])  # the listed image answers 200 here
        self.assertIn("example.io/up/other:v1: manifest request returned HTTP 404", errors)

    def test_other_image_401_fails(self):
        _, _, _, errors = self.run_with({"up/other": 401})
        self.assertIn("example.io/up/other:v1: manifest request returned HTTP 401", errors)


if __name__ == "__main__":
    unittest.main()


class ChartImages(unittest.TestCase):
    """Helm chart Applications (#161): self-source skipped, third-party rendered from the chart cache."""

    def app(self, repo="ghcr.io/mlflow/charts", chart="mlflow"):
        return rm.argocd_application("f", {
            "metadata": {"name": "mlflow-a"},
            "spec": {"destination": {"namespace": "a"},
                     "source": {"repoURL": repo, "chart": chart, "targetRevision": "3.18.0",
                                "helm": {"valuesObject": {"fullnameOverride": "mlflow"}}}}})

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
            with mock.patch.object(helm_check, "render_chart", return_value=(0, good)) as render:
                self.assertEqual(list_images.chart_images(self.app(), pathlib.Path(d)),
                                 (["ghcr.io/mlflow/mlflow:v3.18.0-full"], None))
            self.assertEqual(render.call_args.args[1:], ("mlflow-a", "a", {"fullnameOverride": "mlflow"}))
            bad = good.replace("ghcr.io/mlflow/mlflow:v3.18.0-full", "docker.io/evil/mlflow:1")
            with mock.patch.object(helm_check, "render_chart", return_value=(0, bad)):
                images, err = list_images.chart_images(self.app(), pathlib.Path(d))
        self.assertIsNone(images)
        self.assertIn("not the chart's defaults", err)
