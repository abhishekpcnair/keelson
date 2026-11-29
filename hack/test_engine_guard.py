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


def render(edit=None):
    with tempfile.TemporaryDirectory() as tmp:
        chart = pathlib.Path(tmp) / "keelson"
        shutil.copytree(ROOT / "charts/keelson", chart)
        if edit:
            f = chart / "modules/model-registry.yaml"
            f.write_text(edit(f.read_text()))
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


if __name__ == "__main__":
    unittest.main()
