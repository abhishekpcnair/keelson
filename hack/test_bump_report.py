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

    def flux_diff(self, *extra):
        """The report's golden section for a diff of one ArgoCD and one Flux golden file, old tag 26.10.0, new tag 27.03.0-rc.1."""
        for name, values in (("core", ""), ("flux-core", "gitops: {engine: flux}\n")):
            (self.root / "golden" / name).mkdir(parents=True, exist_ok=True)
            (self.root / "golden" / name / "values.yaml").write_text(values)
        head = "--- a/tests/golden/{0}/expected.yaml\n+++ b/tests/golden/{0}/expected.yaml\n@@ -1,3 +1,3 @@\n"
        diff = (head.format("flux-core") + "-  name: keelson-upstream-26-10-0\n+  name: keelson-upstream-27-03-0-rc-1\n   namespace: flux-system\n"
                '-    tag: "26.10.0"\n+    tag: "27.03.0-rc.1"\n@@ -30,2 +30,2 @@\n     kind: GitRepository\n'
                "-    name: keelson-upstream-26-10-0\n+    name: keelson-upstream-27-03-0-rc-1\n" + "".join(f"{x}\n" for x in extra)
                + head.format("core") + "-    targetRevision: 26.10.0\n+    targetRevision: 27.03.0-rc.1\n")
        for t, new in (("old", "26.10.0"), ("new", "27.03.0-rc.1")):
            if not (self.cache / new).exists():
                (self.cache / new).symlink_to(self.cache / t)
        with mock.patch("bump_report.shutil.which", return_value=None):
            out = br.report(self.cache, self.chart, "26.10.0", "27.03.0-rc.1", diff, self.root / "golden")
        return out.partition("### Golden diff\n")[2]

    def test_golden_diff_with_only_flux_pin_lines(self):
        self.assertEqual(self.flux_diff(), "- only `targetRevision` lines change\n- Flux: only pin lines change\n")

    def test_golden_diff_lists_every_other_flux_line(self):
        for line in ("-  path: ./common/dex/base",
                     "+  name: keelson-upstream-26-10-0",      # the old name, added
                     "+  name: keelson-upstream-27-03-0",      # not the slug of the new tag
                     '-    tag: "27.03.0-rc.1"', '+    tag: "0.7.0"',
                     "+    - name: keelson-upstream-27-03-0-rc-1",
                     "+    targetRevision: 27.03.0-rc.1"):     # ArgoCD's pin line, in a Flux file
            with self.subTest(line):
                self.assertEqual(self.flux_diff(line), "- only `targetRevision` lines change\n"
                                 f"- Flux: 1 changed line(s) other than the pin lines:\n  - `{line}`\n")

    def test_golden_diff_does_not_accept_flux_pin_lines_in_an_argocd_file(self):
        out = self.run_report("--- a/tests/golden/core/expected.yaml\n+++ /dev/null\n-  name: keelson-upstream-old\n-  tag: old\n")
        self.assertIn("- 2 changed line(s) other than `targetRevision`:", out)
        self.assertIn("- Flux: no line changes", out)

    def built(self, step, *args, **trees):
        """Run a section with a fake kustomize: `trees` maps a tag to {module path: YAML, or None for a failed build}."""
        texts = {str(self.cache / tag / p): text for tag, paths in trees.items() for p, text in paths.items()}

        def fake(kustomize, path):
            text = texts.get(path, "")
            return mock.Mock(returncode=int(text is None), stdout=text, stderr="Error: x\nbad patch\n")
        br.build.cache_clear()
        self.addCleanup(br.build.cache_clear)
        with mock.patch("bump_report.shutil.which", return_value="/bin/kustomize"), mock.patch("bump_report.check_version"), \
                mock.patch("bump_report.kustomize_run.build", side_effect=fake):
            return step(*args, self.chart)

    def moves(self, old, new):
        (self.cache / "old/applications/kserve/kserve-ui").mkdir(parents=True, exist_ok=True)
        paths = ("common/dex/base", "applications/kserve/kserve-ui")
        return self.built(br.step_moves, self.cache / "old", self.cache / "new", "old", "new",
                          old=dict(zip(paths, old)), new=dict(zip(paths, new)))

    def test_moved_objects_are_listed_and_marked(self):
        cm = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: moves, namespace: auth}\n---\n"
        crd = "apiVersion: apiextensions.k8s.io/v1\nkind: CustomResourceDefinition\nmetadata: {name: a.example.com}\n---\n"
        stays, gone = cm.replace("moves", "stays"), cm.replace("moves", "gone")
        out = self.moves((cm + crd + stays + gone, ""), (stays, cm + crd + cm.replace("moves", "added")))
        self.assertEqual(out[:3], ["### Objects that change module",
                                   "- `ConfigMap` `auth/moves`: `dex` → `kserve-ui` **CAN BE PRUNED**",
                                   "- `CustomResourceDefinition.apiextensions.k8s.io` `a.example.com`: `dex` → `kserve-ui`"])
        self.assertEqual((len(out), out[3].startswith("- **CAN BE PRUNED**: under Flux")), (4, True))
        self.assertEqual(len(self.moves((crd, ""), ("", crd))), 2)  # only a kept kind: no mark and no legend
        self.assertEqual(self.moves((cm, crd), (cm, crd))[1:], ["- none in the modules that were built"])

    def test_same_name_in_another_group_or_namespace_is_no_move(self):
        a = "apiVersion: a.io/v1\nkind: Thing\nmetadata: {name: x, namespace: n}\n"
        for b in (a.replace("a.io", "b.io"), a.replace("namespace: n", "namespace: m"), a.replace("kind: Thing", "kind: Other")):
            self.assertEqual(self.moves((a, ""), ("", b))[1:], ["- none in the modules that were built"])
        self.assertIn("`dex` → `kserve-ui`", self.moves((a, ""), ("", a.replace("a.io/v1", "a.io/v2")))[1])  # a version is not a group

    def test_module_that_drops_a_shared_object_is_listed(self):
        cm = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c}\n"
        self.assertIn("- `ConfigMap` `c`: `dex`, `kserve-ui` → `kserve-ui` **CAN BE PRUNED**", self.moves((cm, cm), ("", cm)))
        self.assertEqual(self.moves((cm, cm), (cm, cm))[1:], ["- none in the modules that were built"])

    def test_module_that_is_not_built_is_named(self):
        self.assertIn("- `dex.yaml`: `common/dex/base` not built at new, so compare its objects by hand: bad patch",
                      self.moves(("", ""), (None, "")))
        (self.chart / "modules/dex.yaml").write_text(
            "source:\n  type: kustomize\n  path: common/dex/base\n  platformPaths: {kind: common/dex/kind}\n")
        self.assertIn("- `dex.yaml`: `common/dex/kind` not built at old, so compare its objects by hand: no such path",
                      self.moves(("", ""), ("", "")))

    def test_objects_of_an_option_path_are_compared(self):
        cm = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: opt, namespace: auth}\n"
        (self.chart / "modules/dex.yaml").write_text(
            "source:\n  type: kustomize\n  path: common/dex/base\n  optionPaths: [common/dex/opt]\n")
        for tag in ("old", "new"):
            (self.cache / tag / "common/dex/opt").mkdir()
        (self.cache / "old/applications/kserve/kserve-ui").mkdir(parents=True)
        out = self.built(br.step_moves, self.cache / "old", self.cache / "new", "old", "new",
                         old={"common/dex/opt": cm}, new={"applications/kserve/kserve-ui": cm})
        self.assertIn("- `ConfigMap` `auth/opt`: `dex` → `kserve-ui` **CAN BE PRUNED**", out)

    def test_flux_ignore_targets(self):
        entry = "    - target: {{group: g.io, kind: Hook, name: {}}}\n      paths: [{}]\n      injected: [{}]\n"
        (self.chart / "modules/dex.yaml").write_text(
            "source:\n  type: kustomize\n  path: common/dex/base\nflux:\n  ignore:\n"
            + entry.format("one", "/webhooks/0/a, /webhooks/0/b", "/webhooks/0/b") + entry.format("two", "/webhooks/0/a, /webhooks/0/b", "/webhooks/0/a")
            + entry.format("role", "/rules", "") + entry.format("gone", "/rules", ""))
        doc = "apiVersion: g.io/v1\nkind: Hook\nmetadata: {{name: {}}}\n{}\n---\n"
        text = doc.format("one", "webhooks: [{a: ''}]") + doc.format("two", "webhooks: [{a: 1}, {}]") + doc.format("role", "rules: []")
        out = self.built(br.step_5a_flux, self.cache / "new", "new", new={"common/dex/base": text})
        self.assertEqual(out, [
            "### Step 5a: `flux.ignore` targets at new",
            "- `dex.yaml`: Hook/one: 1 webhook(s)", "  - `/webhooks/0/a` resolves", "  - `/webhooks/0/b` does not resolve, listed in `injected`",
            "- `dex.yaml`: Hook/two: 2 webhook(s) **CHECK** `/webhooks/0/` needs exactly 1",
            "  - `/webhooks/0/a` resolves, listed in `injected` **CHECK**", "  - `/webhooks/0/b` does not resolve **CHECK**",
            "- `dex.yaml`: Hook/role: found", "  - `/rules` resolves",
            "- `dex.yaml`: Hook/gone: **CHECK** found 0 times in the build, want 1"])
        self.assertEqual(self.built(br.step_5a_flux, self.cache / "new", "new", new={"common/dex/base": None})[1:],
                         ["- `dex.yaml`: build of `common/dex/base` fails: bad patch"])

    def test_new_sections_are_skipped_without_kustomize(self):
        out = self.run_report()
        for title in ("### Step 5a: `flux.ignore` targets at new", "### Objects that change module"):
            self.assertIn(title + "\n- skipped: kustomize not found\n", out)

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
