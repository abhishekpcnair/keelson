"""Unit tests for hack/workspace_images.py (#276). Run: python3 -m unittest hack/test_workspace_images.py"""
import contextlib
import io
import pathlib
import shutil
import sys
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import workspace_images as wi  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
KIND = """
kind: WorkspaceKind
metadata: {name: jupyterlab}
spec: {podTemplate: {options: {imageConfig: {spawner: {default: "scipy:v2"}, values: [
  {id: "scipy:v1", redirect: {to: "scipy:v2"}, spec: {image: example.org/scipy:v1}},
  {id: "scipy:v2", spec: {image: example.org/scipy:v2}}]}}}}
"""


def ws(name, option, kind="jupyterlab"):
    return {"kind": "Workspace", "metadata": {"name": name},
            "spec": {"kind": kind, "podTemplate": {"options": {"imageConfig": option}}}}


class SelectedImages(unittest.TestCase):
    def pick(self, *workspaces):
        return wi.selected_images(yaml.safe_load_all(KIND), [{"kind": "PersistentVolumeClaim"}, *workspaces])

    def test_option_found_and_redirect_not_followed(self):
        self.assertEqual(self.pick(ws("test", "scipy:v1")), ["example.org/scipy:v1"])
        self.assertEqual(self.pick(ws("a", "scipy:v2"), ws("b", "scipy:v2")), ["example.org/scipy:v2"])

    def test_option_or_kind_missing(self):
        with self.assertRaisesRegex(wi.Missing, "selects imageConfig 'scipy:v9'"):
            self.pick(ws("test", "scipy:v9"))
        with self.assertRaisesRegex(wi.Missing, "WorkspaceKind 'rstudio'"):
            self.pick(ws("test", "scipy:v1", kind="rstudio"))
        with self.assertRaisesRegex(wi.Missing, "no Workspace"):
            self.pick()

    def test_missing_files_exit_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(wi.main(["--tree", "/nonexistent", "--upstream", "/nonexistent"]), 2)
        self.assertIn("workspace-kinds.yaml", err.getvalue())

    def test_real_cache(self):
        """The pinned tag's test Workspace selects jupyter-scipy:v1.10.0, not the default v1.11.1."""
        up = ROOT / ".cache/upstream" / yaml.safe_load((ROOT / "charts/keelson/values.yaml").read_text())["upstream"]["manifestsRef"]
        if not up.is_dir() or not shutil.which("kubectl"):
            self.skipTest(f"{up} or kubectl missing")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(wi.main(["--tree", str(ROOT), "--upstream", str(up)]), 0)
        self.assertEqual(out.getvalue(), "image: ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter-scipy:v1.10.0\n")


if __name__ == "__main__":
    unittest.main()
