"""Unit tests for hack/image_sizes.py. Run: python3 -m unittest hack/test_image_sizes.py

Offline: a fake `get` stands in for the registry.
"""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import image_digests as d  # noqa: E402
import image_sizes as s  # noqa: E402

AMD64, ARM64 = "sha256:" + "a" * 64, "sha256:" + "b" * 64
MANIFEST = json.dumps({"mediaType": "application/vnd.oci.image.manifest.v1+json",
                       "config": {"size": 10}, "layers": [{"size": 100}, {"size": 1000}]}).encode()
INDEX = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": [
    {"digest": ARM64, "platform": {"os": "linux", "architecture": "arm64"}},
    {"digest": AMD64, "platform": {"os": "linux", "architecture": "amd64"}}]}).encode()
OCI = {"Content-Type": "application/vnd.oci.image.index.v1+json"}


def fake(responses):
    """A `get` that answers by URL suffix and records the URLs."""
    calls = []

    def get(url, headers):
        calls.append(url)
        for suffix, answer in responses.items():
            if url.endswith(suffix):
                return answer
        return 404, {}, b"{}"
    return get, calls


class ManifestSize(unittest.TestCase):
    def test_index_follows_amd64_entry(self):
        get, calls = fake({"/manifests/v1": (200, OCI, INDEX), f"/manifests/{AMD64}": (200, {}, MANIFEST)})
        self.assertEqual(s.manifest_size("ghcr.io/a/b:v1", get), 1110)
        self.assertEqual(calls[-1], f"https://ghcr.io/v2/a/b/manifests/{AMD64}")

    def test_single_manifest_and_digest_ref(self):
        get, _ = fake({f"/manifests/{AMD64}": (200, {}, MANIFEST)})
        self.assertEqual(s.manifest_size(f"mysql:8.4@{AMD64}", get), 1110)

    def test_token_round(self):
        challenge = {"WWW-Authenticate": 'Bearer realm="https://auth.example/token",service="r"'}
        tries = []

        def get(url, headers):
            if url.startswith("https://auth.example/token"):
                return 200, {}, b'{"token": "t"}'
            tries.append(headers.get("Authorization"))
            return (200, {}, MANIFEST) if headers.get("Authorization") == "Bearer t" else (401, challenge, b"")
        self.assertEqual(s.manifest_size("quay.io/a/b:v1", get), 1110)
        self.assertEqual(tries, [None, "Bearer t"])

    def test_no_amd64_entry_and_http_error(self):
        arm_only = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json",
                               "manifests": [{"digest": ARM64, "platform": {"os": "linux", "architecture": "arm64"}}]}).encode()
        get, _ = fake({"/manifests/v1": (200, OCI, arm_only)})
        with self.assertRaises(d.ResolveError):
            s.manifest_size("ghcr.io/a/b:v1", get)
        sizes, missing = s.measure(["ghcr.io/a/b:v1", "ghcr.io/a/c:v2"], fake({})[0])
        self.assertEqual((sizes, sorted(missing)), ({}, ["ghcr.io/a/b:v1", "ghcr.io/a/c:v2"]))


class Scopes(unittest.TestCase):
    def test_cases_with_a_golden_scenario(self):
        run_sh = ('  core) SCENARIO="$E2E_ROOT/tests/golden/kind-core/values.yaml" ;;\n'
                  '  tls) SCENARIO="$E2E_CACHE/tls-fresh-values.yaml" ;;\n'
                  '  all)  fail "no scenario" ;;\n')
        self.assertEqual(s.scopes(run_sh), {"core": "kind-core"})

    def test_real_run_sh_has_the_kind_job_scopes(self):
        found = s.scopes((pathlib.Path(__file__).resolve().parent.parent / "tests/e2e/run.sh").read_text())
        self.assertLessEqual(set(s.CACHE_SCOPES), set(found))


def pod(kind, image):
    return {"kind": kind, "spec": {"template": {"spec": {"containers": [{"image": image}]}}}}


class Classify(unittest.TestCase):
    def test_runtime_only_is_on_demand_and_deployed_wins(self):
        wsk = {"kind": "WorkspaceKind", "spec": {"podTemplate": {"options": {"imageConfig": {"values": [
            {"spec": {"image": "ghcr.io/k/jupyter:v1"}}]}}}}}
        docs = [pod("Deployment", "ghcr.io/k/ctl:v1"), pod("ClusterServingRuntime", "docker.io/k/vllm:v1"),
                pod("ClusterServingRuntime", "ghcr.io/k/ctl:v1"), wsk]
        self.assertEqual(s.classify(docs), {"ghcr.io/k/ctl:v1": "deployed", "docker.io/k/vllm:v1": "on-demand",
                                            "ghcr.io/k/jupyter:v1": "on-demand"})
        found = {"a:1": "on-demand", "b:1": "deployed"}
        s.merge(found, {"a:1": "config", "b:1": "on-demand"})
        self.assertEqual(found, {"a:1": "config", "b:1": "deployed"})


class ScopeImages(unittest.TestCase):
    """#380: a scope is read as module records (hack/rendered_modules.py)."""

    def test_kustomize_module_is_built_from_its_record(self):
        import tempfile
        from unittest import mock
        import rendered_modules as rm
        src = {"repoURL": "https://github.com/kubeflow/manifests", "targetRevision": "26.10.0", "path": "common/dex/base",
               "kustomize": {"patches": [{"patch": "# purpose: x", "target": {"kind": "Deployment"}}]}}
        mods = [rm.argocd_application("f", {"metadata": {"name": "dex"}, "spec": {"source": src}}),
                rm.argocd_application("f", {"metadata": {"name": "keelson-profiles"}, "spec": {"source": {
                    "repoURL": "ghcr.io/abhishekpcnair/charts", "chart": "keelson", "targetRevision": "0.5.2"}}})]
        built = "kind: Deployment\nspec: {template: {spec: {containers: [{name: dex, image: ghcr.io/dexidp/dex:v2}]}}}\n"
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(s.li, "rendered_modules", return_value=mods) as read, \
                mock.patch.object(s.kc, "check_version"), mock.patch.object(s.kc, "build", return_value=(0, built)) as build:
            (pathlib.Path(d) / "26.10.0").mkdir()
            trees = {}
            out = s.scope_images(pathlib.Path("values.yaml"), "chart", pathlib.Path(d), pathlib.Path("/nope"), trees)
            for tree in trees.values():
                s.shutil.rmtree(tree.parent, ignore_errors=True)
        self.assertEqual(out, {"ghcr.io/dexidp/dex:v2": "deployed"})
        self.assertEqual(read.call_args, mock.call("chart", [pathlib.Path("values.yaml")], tool="image_sizes"))
        self.assertEqual(build.call_args.args[1:], ("common/dex/base", src["kustomize"]["patches"]))

    def test_module_with_two_sources_fails(self):
        """#409: the size of a second source's images must not go missing."""
        from unittest import mock
        app = ("apiVersion: argoproj.io/v1alpha1\nkind: Application\n"
               "metadata: {name: dex, labels: {app.kubernetes.io/part-of: keelson, keelson.io/module: dex}}\n"
               "spec: {sources: [{repoURL: r, chart: a}, {repoURL: r, chart: b}]}\n")
        with mock.patch.object(s.li.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=app)), \
                self.assertRaises(SystemExit) as e:
            s.scope_images(pathlib.Path("values.yaml"), "chart", pathlib.Path("/nope"), pathlib.Path("/nope"), {})
        self.assertIn("image_sizes: dex: 2 sources", str(e.exception))


class Budget(unittest.TestCase):
    def test_budget_and_proposal(self):
        self.assertEqual(s.budget(1 * s.GB), int(4 * s.GB * 0.9))
        by_scope = {"profiles": {"docker.io/i/small:1": "deployed", "ghcr.io/big:1": "deployed",
                                 "ghcr.io/mid:1": "config", "ghcr.io/opt:1": "on-demand",
                                 "docker.io/b/kubectl:latest": "deployed"},
                    "kserve": {"ghcr.io/kserve-only:1": "deployed"}}
        sizes = {"docker.io/i/small:1": 1, "ghcr.io/big:1": 8, "ghcr.io/mid:1": 3, "ghcr.io/opt:1": 1,
                 "docker.io/b/kubectl:latest": 1, "ghcr.io/kserve-only:1": 1}
        self.assertEqual(s.proposal(by_scope, sizes, 5), [("docker.io/i/small:1", 1), ("ghcr.io/mid:1", 3)])
        out = s.report(by_scope, sizes, {"ghcr.io/x:1": "HTTP 403"}, 0, 5, [("ghcr.io/mid:1", 3)])
        self.assertIn("| `docker.io/b/kubectl:latest` | 0 | deployed | 1/2 | floating | no |", out)
        self.assertIn("| `ghcr.io/mid:1` | 0 | config | 1/2 | pinned | 1 |", out)
        self.assertNotIn("kserve-only", out)
        self.assertIn("- `ghcr.io/x:1`: HTTP 403", out)


if __name__ == "__main__":
    unittest.main()
