"""Unit tests for hack/bump_report.py (#282). Run: python3 -m unittest hack/test_bump_report.py"""
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import bump_report as br  # noqa: E402

IMG = "kindest/node:v1.37.0@sha256:" + "a" * 64
CFG = "apiVersion: kind.x-k8s.io/v1alpha4\nkind: Cluster\nnodes:\n- role: control-plane\n"


def kind_script(version, image, plain=False, cfg=CFG):
    line = f'KIND_NODE_IMAGE="{image}"' if plain else f'KIND_NODE_IMAGE="${{KIND_NODE_IMAGE:-{image}}}"'
    return f'#!/bin/bash\nKIND_VERSION="{version}"\n{line}\necho "\n{cfg}" | kind create cluster --name kubeflow --config -\n'


class Report(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = pathlib.Path(d.name)
        self.cache, self.chart = self.root / "cache", self.root / "chart"
        (self.chart / "modules").mkdir(parents=True)
        for name, path in (("dex.yaml", "common/dex/base"), ("kserve-ui.yaml", "applications/kserve/kserve-ui")):
            (self.chart / "modules" / name).write_text(f"source:\n  type: kustomize\n  path: {path}\n")
        (self.chart / "modules/mlflow.yaml").write_text("source:\n  type: helm\n  helm: {chart: mlflow}\n")
        self.tree("old", ["../common/dex/base", "../applications/kserve/models-web-app"], ["common/dex/base"],
                  kind_script("v0.32.0", IMG.replace("v1.37.0", "v1.36.1"), plain=True), "pip install kubeflow",
                  '"kfp>=2.16.1" kfp-kubernetes', "jupyter-scipy:v1.10.0", "1.14.0")
        self.tree("new", ["../common/dex/base", "../applications/kserve/kserve-ui"],
                  ["common/dex/base", "applications/kserve/kserve-ui"],
                  kind_script("v0.33.0", IMG, cfg=CFG + "- role: worker\n"), "pip install kubeflow kubeflow-trainer-api==2.4.0",
                  '"kfp==2.18.0" "kfp-kubernetes==2.18.0"', "jupyter-scipy:v1.11.1", "1.14.0")

    def tree(self, tag, resources, dirs, kind, pip, kfp, image, mlmd):
        t = self.cache / tag
        for d in dirs:
            (t / d).mkdir(parents=True)
        files = {br.EXAMPLE: "resources:\n" + "".join(f"- {r}\n" for r in resources),
                 br.KIND_SCRIPT: kind, br.TRAINER_TEST: f"set -e\n{pip}\n",
                 br.KFP_WORKFLOW: f"steps:\n  - run: |\n      python3 -m pip install {kfp}\n",
                 br.WORKSPACE_KIND: f'spec:\n  imageConfig:\n    spawner:\n      default: "{image}"\n',
                 "applications/pipeline/upstream/base/mlmd.yaml": f"image: gcr.io/tfx-oss-public/ml_metadata_store_server:{mlmd}\n"}
        for rel, text in files.items():
            (t / rel).parent.mkdir(parents=True, exist_ok=True)
            (t / rel).write_text(text)

    def run_report(self, golden=None):
        with mock.patch("bump_report.shutil.which", return_value=None):
            return br.report(self.cache, self.chart, "old", "new", golden)

    def test_example_kustomization_diff(self):
        out = self.run_report()
        self.assertIn("- removed `../applications/kserve/models-web-app`", out)
        self.assertIn("- added `../applications/kserve/kserve-ui`", out)

    def test_module_path_missing_at_old_tag(self):
        out = self.run_report()
        self.assertIn("`kserve-ui.yaml`: `applications/kserve/kserve-ui` missing at old", out)
        self.assertNotIn("dex.yaml", out)
        self.assertNotIn("mlflow", out)

    def test_kind_pins_in_both_line_forms_and_config_diff(self):
        out = self.run_report()
        self.assertIn("**KIND_VERSION:** changed `v0.32.0` → `v0.33.0`", out)
        self.assertIn(f"`{IMG.replace('v1.37.0', 'v1.36.1')}` → `{IMG}`", out)
        self.assertIn("+- role: worker", out)

    def test_pins(self):
        out = self.run_report()
        self.assertIn("**5d ml_metadata_store_server:** `1.14.0` (unchanged)", out)
        self.assertIn("changed `pip install kubeflow` → `pip install kubeflow kubeflow-trainer-api==2.4.0`", out)
        self.assertIn("changed `kfp>=2.16.1 kfp-kubernetes` → `kfp==2.18.0 kfp-kubernetes==2.18.0`", out)
        self.assertIn("changed `jupyter-scipy:v1.10.0` → `jupyter-scipy:v1.11.1`", out)

    def test_moved_file_is_reported_missing(self):
        (self.cache / "new" / br.TRAINER_TEST).unlink()
        self.assertIn("**5e trainer pip line:** missing at new", self.run_report())

    def test_5a_skipped_without_kustomize(self):
        self.assertIn("- skipped: kustomize not found", self.run_report())

    def test_golden_diff(self):
        diff = ("--- a/x.yaml\n+++ b/x.yaml\n@@ -1,3 +1,3 @@\n-    targetRevision: 26.03.1\n+    targetRevision: 26.10.0\n"
                "-  path: applications/kserve/models-web-app\n+  path: applications/kserve/kserve-ui\n")
        out = self.run_report(diff)
        self.assertIn("2 changed line(s) other than `targetRevision`", out)
        self.assertIn("`+  path: applications/kserve/kserve-ui`", out)
        self.assertIn("only `targetRevision` lines change", self.run_report("-  targetRevision: a\n+  targetRevision: b\n"))

    def test_5a_checks_kind_name_and_namespace(self):
        (self.chart / "modules/dex.yaml").write_text(
            "source:\n  type: kustomize\n  path: common/dex/base\nignoreDifferences:\n"
            "  - {kind: ClusterRole, name: kept}\n  - {kind: Secret, name: s, namespace: auth}\n"
            "  - {kind: ClusterRole, name: renamed}\n")
        built = mock.Mock(returncode=0, stdout="kind: ClusterRole\nmetadata: {name: kept}\n---\n"
                                                "kind: Secret\nmetadata: {name: s, namespace: other}\n")
        with mock.patch("bump_report.shutil.which", return_value="/bin/kustomize"), \
                mock.patch("bump_report.check_version"), mock.patch("bump_report.kustomize_run.build", return_value=built):
            out = br.step_5a(self.cache / "new", "new", self.chart)
        self.assertNotIn("ClusterRole/kept", "\n".join(out))
        self.assertIn("- `dex.yaml`: Secret/s in auth not in the build", out)
        self.assertIn("- `dex.yaml`: ClusterRole/renamed not in the build", out)

    def test_5a_skips_a_kustomize_other_than_the_pin(self):
        with mock.patch("bump_report.shutil.which", return_value="/bin/kustomize"), \
                mock.patch("bump_report.check_version", side_effect=br.VersionError("kustomize is v5.0.0, upstream pins v5.7.1")):
            self.assertEqual(br.step_5a(self.cache / "new", "new", self.chart)[-1],
                             "- skipped: kustomize is v5.0.0, upstream pins v5.7.1")

    def test_kind_config_in_a_heredoc(self):
        text = "kind create cluster --config - <<EOF\n" + CFG + "EOF\n"
        self.assertEqual(br.kind_config(text), CFG)

    def test_missing_cache_exits_2(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(br.main(["old", "nope", "--cache", str(self.cache), "--chart", str(self.chart)]), 2)


if __name__ == "__main__":
    unittest.main()
