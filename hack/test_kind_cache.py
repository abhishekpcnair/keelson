"""Unit tests for hack/kind_cache.py (#251). Run: python3 -m unittest hack/test_kind_cache.py"""
import contextlib
import io
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kind_cache  # noqa: E402


class RegistryOf(unittest.TestCase):
    def test_docker_hub_short_names(self):
        for image in ("mysql:8.0", "kserve/kserve-controller:v0.21.0", "library/redis:8",
                      "docker.io/library/registry:2.8.3@sha256:abc", "index.docker.io/foo/bar:1",
                      "registry-1.docker.io/foo/bar:1"):
            self.assertEqual(kind_cache.registry_of(image), "docker.io", image)

    def test_other_registries(self):
        cases = {
            "ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter:v1": "ghcr.io",
            "quay.io/argoproj/argocd:v3.6.2": "quay.io",
            "public.ecr.aws/docker/library/redis:8.10.1-alpine": "public.ecr.aws",
            "registry.k8s.io/metrics-server/metrics-server:v0.9.1": "registry.k8s.io",
            "nvcr.io/nvidia/tritonserver:23.05-py3": "nvcr.io",
            "localhost:5000/x:1": "localhost:5000",
            "localhost/x:1": "localhost",
        }
        for image, want in cases.items():
            self.assertEqual(kind_cache.registry_of(image), want, image)


class Registries(unittest.TestCase):
    def test_sorted_unique_with_kind_up_registries(self):
        got = kind_cache.registries(["mysql:8.0", "", "# comment", "gcr.io/a/b:1", "gcr.io/c/d:2"])
        self.assertEqual(got, sorted({"docker.io", "gcr.io"} | kind_cache.KIND_UP_REGISTRIES))

    def test_skips_localhost_and_host_port(self):
        got = kind_cache.registries(["localhost/a:1", "localhost:5000/a:1", "reg.example:5000/a:1", "gcr.io/a/b:1"])
        self.assertIn("gcr.io", got)
        self.assertFalse([r for r in got if r.startswith("localhost") or ":" in r])

    def test_kind_up_registries_cover_argocd_and_metrics_server(self):
        self.assertEqual(kind_cache.KIND_UP_REGISTRIES, {"quay.io", "ghcr.io", "public.ecr.aws", "registry.k8s.io"})


class File(unittest.TestCase):
    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = kind_cache.main(list(args))
        return rc, out.getvalue()

    def test_write_then_check(self):
        with tempfile.TemporaryDirectory() as d:
            images, reg = pathlib.Path(d, "images.txt"), pathlib.Path(d, "registries.txt")
            images.write_text("nvcr.io/nvidia/x:1\nmysql:8.4\n")
            self.assertEqual(self.run_main("--images", str(images), "--file", str(reg), "--check")[0], 1)
            self.assertEqual(self.run_main("--images", str(images), "--file", str(reg), "--write")[0], 0)
            self.assertEqual(self.run_main("--images", str(images), "--file", str(reg), "--check")[0], 0)
            self.assertIn("nvcr.io", kind_cache.read_registries(reg))
            images.write_text("nvcr.io/nvidia/x:1\nmysql:8.4\nexample.org/y:1\n")
            rc, out = self.run_main("--images", str(images), "--file", str(reg), "--check")
            self.assertEqual(rc, 1)
            self.assertIn("make kind-cache-registries", out)

    def test_committed_file_is_well_formed(self):
        regs = kind_cache.read_registries()
        self.assertEqual(regs, sorted(set(regs)))
        self.assertTrue(kind_cache.KIND_UP_REGISTRIES <= set(regs))
        self.assertIn("docker.io", regs)
        self.assertEqual(kind_cache.REGISTRIES_FILE.read_text(), kind_cache.render(regs))


if __name__ == "__main__":
    unittest.main()
