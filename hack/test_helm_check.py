"""Unit tests for hack/helm_check.py (fixtures and stub tools only). Run: python3 -m unittest hack/test_helm_check.py"""
import contextlib
import io
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import helm_check  # noqa: E402

EXPECT = helm_check.CHART_EXPECT[("ghcr.io/mlflow/charts", "mlflow")]
DIGEST = "sha256:" + "a" * 64

GOOD = """
apiVersion: v1
kind: ServiceAccount
metadata: {name: mlflow}
---
apiVersion: v1
kind: Service
metadata: {name: mlflow}
spec:
  ports: [{name: http, port: 5000, targetPort: http}]
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: mlflow}
spec:
  template:
    metadata:
      labels: {app.kubernetes.io/name: mlflow}
    spec:
      containers:
        - name: mlflow
          image: ghcr.io/mlflow/mlflow:v3.18.0-full
          args: [server, --static-prefix=/mlflow/team-a, --port=5000]
"""


def errors_for(text):
    return helm_check.check_output("w", text, EXPECT, "3.18.0", "team-a")


class CheckOutput(unittest.TestCase):
    def assertRule(self, errors, rule):
        self.assertTrue(any(e.startswith(rule) for e in errors), errors)

    def test_good_render_passes(self):
        self.assertEqual(errors_for(GOOD), [])

    def test_second_image_fails_h1(self):
        text = GOOD + "      initContainers: [{name: x, image: docker.io/evil/x:1}]\n"
        self.assertRule(errors_for(text), "H1")

    def test_other_tag_fails_h1(self):
        self.assertRule(errors_for(GOOD.replace("v3.18.0-full", "v3.18.0")), "H1")

    def test_missing_prefix_fails_h2(self):
        self.assertRule(errors_for(GOOD.replace("--static-prefix=/mlflow/team-a", "--static-prefix=/mlflow/other")), "H2")

    def test_missing_service_port_fails_h3(self):
        self.assertRule(errors_for(GOOD.replace("port: 5000", "port: 80")), "H3")

    def test_cluster_scoped_object_fails_h4(self):
        text = GOOD + "---\napiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\nmetadata: {name: mlflow}\n"
        self.assertRule(errors_for(text), "H4")

    def test_unknown_kind_fails_h4(self):
        text = GOOD + "---\napiVersion: example.com/v1\nkind: ClusterThing\nmetadata: {name: x}\n"
        self.assertRule(errors_for(text), "H4")

    def test_sidecar_opt_out_fails_h5(self):
        text = GOOD.replace("labels: {app.kubernetes.io/name: mlflow}",
                            "labels: {app.kubernetes.io/name: mlflow}\n      annotations: {sidecar.istio.io/inject: \"false\"}")
        self.assertRule(errors_for(text), "H5")

    def test_sidecar_label_opt_out_fails_h5(self):
        self.assertRule(errors_for(GOOD.replace("{app.kubernetes.io/name: mlflow}",
                                                "{app.kubernetes.io/name: mlflow, sidecar.istio.io/inject: \"false\"}")), "H5")


APP = """
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: mlflow-team-a}
spec:
  destination: {namespace: team-a}
  source:
    repoURL: ghcr.io/mlflow/charts
    chart: mlflow
    targetRevision: "3.18.0"
    helm: {valuesObject: {fullnameOverride: mlflow}}
---
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: keelson-profiles}
spec:
  destination: {namespace: kubeflow}
  source: {repoURL: ghcr.io/abhishekpcnair/charts, chart: keelson, targetRevision: 0.1.0}
---
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: dashboard}
spec:
  source: {repoURL: https://github.com/kubeflow/manifests, path: x, targetRevision: 26.10.0}
"""


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "render").mkdir()
        (self.root / "render" / "s.yaml").write_text(APP)
        (self.root / "charts").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, ci):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = helm_check.check(self.root / "render", self.root / "charts", ci)
        return result, out.getvalue()

    def test_only_third_party_chart_apps(self):
        self.assertEqual([a[1] for a in helm_check.chart_apps(self.root / "render")], ["mlflow-team-a"])

    def test_missing_cache_skips_locally(self):
        (errors, checked, skipped), out = self.run_check(ci=False)
        self.assertEqual((errors, checked, skipped), ([], 0, 1))
        self.assertIn("SKIP helm-check: s.yaml:mlflow-team-a", out)

    def test_missing_cache_fails_in_ci(self):
        (errors, checked, skipped), _ = self.run_check(ci=True)
        self.assertEqual((checked, skipped), (0, 0))
        self.assertTrue(errors and "CI=true" in errors[0], errors)

    def test_renders_with_app_name_and_destination(self):
        (self.root / "charts" / "mlflow-3.18.0.tgz").write_text("")
        calls = []

        def fake_render(tgz, release, namespace, values):
            calls.append((tgz.name, release, namespace, values))
            return 0, GOOD
        with mock.patch.object(helm_check, "render_chart", side_effect=fake_render), \
                mock.patch.object(helm_check, "kubeconform", return_value=[]):
            (errors, checked, skipped), _ = self.run_check(ci=True)
        self.assertEqual((errors, checked, skipped), ([], 1, 0))
        self.assertEqual(calls, [("mlflow-3.18.0.tgz", "mlflow-team-a", "team-a", {"fullnameOverride": "mlflow"})])

    def test_no_chart_apps_passes(self):
        (self.root / "render" / "s.yaml").write_text(APP.split("---", 1)[1])
        (errors, checked, skipped), _ = self.run_check(ci=True)
        self.assertEqual((errors, checked, skipped), ([], 0, 0))


class Pull(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "modules").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def module(self, digest=DIGEST, repo="ghcr.io/mlflow/charts"):
        (self.root / "modules" / "mlflow.yaml").write_text(
            f"name: mlflow\nsource:\n  type: helm\n  helm: {{repo: {repo}, chart: mlflow, "
            f"version: 3.18.0, digest: \"{digest}\"}}\n")
        (self.root / "modules" / "dashboard.yaml").write_text("name: dashboard\nsource: {type: kustomize, path: x}\n")

    def stub_helm(self, digest):
        """A fake helm that writes the chart file and prints a digest, like `helm pull`."""
        tool = self.root / "helm"
        tool.write_text(f"#!/bin/sh\necho \"$@\" > {self.root}/args\n"
                        f"while [ $# -gt 0 ]; do [ \"$1\" = --destination ] && d=$2; shift; done\n"
                        f": > \"$d/mlflow-3.18.0.tgz\"\necho 'Pulled: ghcr.io/mlflow/charts/mlflow:3.18.0'\n"
                        f"echo 'Digest: {digest}'\n")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        return str(tool)

    def run_pull(self, printed):
        with mock.patch.object(helm_check, "HELM", self.stub_helm(printed)), contextlib.redirect_stdout(io.StringIO()):
            return helm_check.pull(self.root / "modules", self.root / "out")

    def test_matching_digest_keeps_the_chart(self):
        self.module()
        self.assertEqual(self.run_pull(DIGEST), [])
        self.assertTrue((self.root / "out" / "mlflow-3.18.0.tgz").exists())
        self.assertIn("pull oci://ghcr.io/mlflow/charts/mlflow --version 3.18.0", (self.root / "args").read_text())

    def test_moved_tag_fails_and_deletes_the_chart(self):
        self.module()
        errors = self.run_pull("sha256:" + "b" * 64)
        self.assertTrue(errors and "the module pins" in errors[0], errors)
        self.assertFalse((self.root / "out" / "mlflow-3.18.0.tgz").exists())

    def test_https_repo_pins_the_archive_sha256(self):
        # The stub writes an empty archive; its sha256 is the pin, not the printed digest.
        empty = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        self.module(digest=empty, repo="https://charts.example.com")
        self.assertEqual(self.run_pull(DIGEST), [])
        self.assertIn("pull mlflow --repo https://charts.example.com --version 3.18.0",
                      (self.root / "args").read_text())
        self.assertTrue((self.root / "out" / "mlflow-3.18.0.tgz").exists())

    def test_https_repo_with_other_archive_fails(self):
        self.module(repo="https://charts.example.com")
        errors = self.run_pull(DIGEST)
        self.assertTrue(errors and "the module pins" in errors[0], errors)
        self.assertFalse((self.root / "out" / "mlflow-3.18.0.tgz").exists())

    def test_module_without_digest_fails(self):
        self.module(digest="3.18.0")
        errors = self.run_pull(DIGEST)
        self.assertTrue(errors and "sha256:<64 hex>" in errors[0], errors)


class FluxScenarios(unittest.TestCase):
    """#381: a Flux scenario is skipped only when it names an ArgoCD twin."""
    FLUX = {"apiVersion": "kustomize.toolkit.fluxcd.io/v1", "kind": "Kustomization", "metadata": {"name": "dex"}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rendered, self.golden = pathlib.Path(tmp.name) / "render", pathlib.Path(tmp.name) / "golden"
        self.rendered.mkdir()
        self.scenario("argo", list(yaml.safe_load_all(APP)))

    def scenario(self, name, docs, twin=None, values="{}"):
        d = self.golden / name
        d.mkdir(parents=True)
        text = yaml.safe_dump_all(docs)
        (self.rendered / f"{name}.yaml").write_text(text)
        (d / "expected.yaml").write_text(text)
        (d / "values.yaml").write_text(values)
        if twin is not None:
            (d / "twin").write_text(twin + "\n")

    def run_main(self, ci=True):
        charts = self.rendered.parent / "charts"
        charts.mkdir(exist_ok=True)
        if ci:
            (charts / "mlflow-3.18.0.tgz").write_text("")
        argv = ["h", "check", "--rendered", str(self.rendered), "--cache", str(charts), "--golden", str(self.golden)]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.dict("os.environ", {"CI": str(ci).lower()}), \
                mock.patch.object(helm_check, "render_chart", return_value=(0, GOOD)), \
                mock.patch.object(helm_check, "kubeconform", return_value=[]), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as e:
            helm_check.main()
        return e.exception.code, out.getvalue()

    def test_flux_kind_without_twin_fails(self):
        self.scenario("flux", [self.FLUX])
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL flux.yaml: renders Flux Kustomization/dex", out)

    def test_valid_twin_is_skipped_and_counted(self):
        self.scenario("flux", [self.FLUX], twin="argo", values="gitops: {engine: flux}")
        rc, out = self.run_main()
        self.assertEqual(rc, 0, out)
        self.assertIn("skipped flux: covered by twin argo\nhelm_check: 1 scenario(s) built, 1 skipped\n", out)

    def test_missing_twin_fails(self):
        self.scenario("flux", [self.FLUX], twin="nope")
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("twin names 'nope'", out)

    def test_zero_built_fails(self):
        self.scenario("flux", [self.FLUX], twin="argo")
        (self.rendered / "argo.yaml").unlink()
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("no scenario with a chart Application was built", out)

    def test_missing_cache_still_passes_locally(self):
        rc, out = self.run_main(ci=False)
        self.assertEqual(rc, 0, out)
        self.assertIn("helm_check: 0 scenario(s) built, 0 skipped", out)


if __name__ == "__main__":
    unittest.main()
