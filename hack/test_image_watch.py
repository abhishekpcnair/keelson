"""Unit tests for hack/image_watch.py (#211), offline. Run: python3 -m unittest hack/test_image_watch.py"""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import image_watch  # noqa: E402

AMD64 = "sha256:" + "a" * 64
INDEX = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json",
                    "manifests": [{"digest": AMD64, "platform": {"os": "linux", "architecture": "amd64"}}]}).encode()
UNPUBLISHED = "kserve/kserve-kernelcachenode-agent:v0.21.0"   # the real #179 entry
CHALLENGE = 'Bearer realm="https://auth.example/token",service="r"'
PINNED = "ghcr.io/up/pinned@sha256:" + "b" * 64
RELEASE = {"modules": {"istio": ["ghcr.io/up/pilot:1.0"], "kserve": ["ghcr.io/up/kserve:v1", "ghcr.io/up/pilot:1.0"],
                       "dex": [PINNED]},
           "digests": {}, "unpublished": {UNPUBLISHED: "kserve DaemonSet/kserve-kernelcachenode-agent: ..."}}
KIND = {"modules": {**RELEASE["modules"], "oauth2-proxy": ["docker.io/up/kubectl:1.2"]},
        "digests": {}, "unpublished": RELEASE["unpublished"]}


def registry(answers, calls=None):
    """A fake `get`: `answers` maps a repository path to a manifest status, or to an exception.
    A 401 comes with a token challenge, as from a real registry. Any other repository answers
    200 with an index."""
    def get(url, headers):
        if calls is not None:
            calls.append(url)
        if url.startswith("https://auth.example/token"):
            return 200, {}, b'{"token": "t"}'
        for repo, answer in answers.items():
            if f"/v2/{repo}/manifests/" in url:
                if isinstance(answer, Exception):
                    raise answer
                if answer == 401 and "Authorization" not in headers:
                    return 401, {"WWW-Authenticate": CHALLENGE}, b""
                return answer, {}, b""
        return 200, {"Content-Type": "application/vnd.oci.image.index.v1+json"}, INDEX
    return get


class Split(unittest.TestCase):
    def test_release_set_includes_unpublished_with_its_module(self):
        rel, _ = image_watch.split(RELEASE, KIND)
        self.assertEqual(rel["ghcr.io/up/pilot:1.0"], ["istio", "kserve"])
        self.assertEqual(rel[UNPUBLISHED], ["kserve"])

    def test_kind_only_images_are_the_difference(self):
        _, kind = image_watch.split(RELEASE, KIND)
        self.assertEqual(kind, {"docker.io/up/kubectl:1.2": ["oauth2-proxy"]})


class Failures(unittest.TestCase):
    def run_with(self, answers, images=None):
        rel, _ = image_watch.split(RELEASE, KIND)
        return image_watch.failures(images or rel, registry(answers))

    def test_all_resolve(self):
        calls = []
        rel, _ = image_watch.split(RELEASE, KIND)
        failed, _ = image_watch.failures(rel, registry({"kserve/kserve-kernelcachenode-agent": 404}, calls))
        self.assertEqual(failed, {})
        self.assertIn("https://ghcr.io/v2/up/pinned/manifests/sha256:" + "b" * 64, calls)  # asked by digest

    def test_removed_digest_fails(self):
        failed, _ = self.run_with({"up/pinned": 404, "kserve/kserve-kernelcachenode-agent": 404})
        self.assertEqual(list(failed), [PINNED])
        self.assertIn("HTTP 404", failed[PINNED])

    def test_digest_with_tag_and_auth(self):
        image = "gcr.io/knative-releases/x/queue:v1@sha256:" + "c" * 64
        calls = []
        failed, _ = image_watch.failures({image: ["knative"]}, registry({"knative-releases/x/queue": 401}, calls))
        self.assertIn("HTTP 401", failed[image])   # 401 even with a token: gone or private
        self.assertTrue(any("auth.example/token" in c for c in calls))
        failed, _ = image_watch.failures({image: ["knative"]}, registry({}))
        self.assertEqual(failed, {})

    def test_unpublished_table_does_not_excuse_a_digest(self):
        failed, _ = image_watch.failures({PINNED: ["dex"]}, registry({"up/pinned": 404}),
                                         table={PINNED: {"module": "dex", "issue": 1}})
        self.assertIn(PINNED, failed)

    def test_removed_image_fails(self):
        failed, _ = self.run_with({"up/kserve": 404, "kserve/kserve-kernelcachenode-agent": 404})
        self.assertEqual(list(failed), ["ghcr.io/up/kserve:v1"])
        self.assertIn("HTTP 404", failed["ghcr.io/up/kserve:v1"])

    def test_unpublished_image_may_answer_401_or_404(self):
        for status in (401, 404):
            failed, notes = self.run_with({"kserve/kserve-kernelcachenode-agent": status})
            self.assertEqual(failed, {})
            self.assertIn(f"HTTP {status}", notes[0])

    def test_unpublished_image_5xx_fails(self):
        failed, _ = self.run_with({"kserve/kserve-kernelcachenode-agent": 503})
        self.assertIn(UNPUBLISHED, failed)

    def test_network_error_names_the_image(self):
        failed, _ = self.run_with({"up/pilot": ConnectionResetError("reset"),
                                   "kserve/kserve-kernelcachenode-agent": 404})
        self.assertEqual(failed, {"ghcr.io/up/pilot:1.0": "reset"})

    def test_retries_before_failing(self):
        calls = []
        sleeps = []
        get = image_watch.image_digests.with_retry(registry({"up/kubectl": 502}, calls), sleep=sleeps.append)
        failed, _ = image_watch.failures({"docker.io/up/kubectl:1.2": ["oauth2-proxy"]}, get)
        self.assertIn("HTTP 502", failed["docker.io/up/kubectl:1.2"])
        self.assertEqual(sleeps, [2, 4, 8])
        self.assertEqual(len(calls), 4)


class Main(unittest.TestCase):
    def run_main(self, answers):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "r.json").write_text(json.dumps(RELEASE))
            (root / "k.json").write_text(json.dumps(KIND))
            (root / "out").write_text("")
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(root / "out")}), contextlib.redirect_stdout(out):
                broken = image_watch.main(["--release", str(root / "r.json"), "--kind", str(root / "k.json"),
                                           "--body", str(root / "body.md"), "--github-output"], get=registry(answers))
            return broken, (root / "body.md").read_text(), (root / "out").read_text(), out.getvalue()

    def test_nothing_broken(self):
        broken, body, gh, _ = self.run_main({"kserve/kserve-kernelcachenode-agent": 404})
        self.assertFalse(broken)
        self.assertEqual(gh, "broken=false\nattention=false\n")
        self.assertEqual(body.count("All resolve."), 2)
        self.assertIn("1 of them are pinned by digest", body)

    def test_published_now_needs_attention_but_is_not_broken(self):
        broken, body, gh, _ = self.run_main({})
        self.assertFalse(broken)
        self.assertEqual(gh, "broken=false\nattention=true\n")
        self.assertIn("is published now", body)

    def test_release_and_kind_failures_are_reported_separately(self):
        broken, body, gh, out = self.run_main({"up/pilot": 404, "up/kubectl": 401,
                                               "kserve/kserve-kernelcachenode-agent": 404})
        self.assertTrue(broken)
        self.assertEqual(gh, "broken=true\nattention=true\n")
        release, kind = body.split("### Kind-only")
        self.assertIn("| `ghcr.io/up/pilot:1.0` | istio, kserve |", release)
        self.assertNotIn("kubectl", release)
        self.assertIn("| `docker.io/up/kubectl:1.2` | oauth2-proxy |", kind)
        self.assertIn("FAIL kind-only image docker.io/up/kubectl:1.2 (oauth2-proxy)", out)

    def test_bad_input_exits(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "r.json"
            p.write_text("[]")
            with self.assertRaises(SystemExit) as cm:
                image_watch.main(["--release", str(p), "--kind", str(p), "--body", str(pathlib.Path(d) / "b")])
            self.assertIn("bad input", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
