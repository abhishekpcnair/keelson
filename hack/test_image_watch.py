"""Unit tests for hack/image_watch.py (#211, #269), offline. Run: python3 -m unittest hack/test_image_watch.py"""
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


def registry(answers, calls=None, token=200):
    """A fake `get`: `answers` maps a repository path to a manifest status, to an exception, or
    to a list of those (one per attempt, the last one repeats). A 401 comes with a token
    challenge, as from a real registry; the token URL answers `token`. Any other repository
    answers 200 with an index."""
    attempts = {}

    def get(url, headers):
        if calls is not None:
            calls.append(url)
        if url.startswith("https://auth.example/token"):
            return (200, {}, b'{"token": "t"}') if token == 200 else (token, {}, b"")
        for repo, answer in answers.items():
            if f"/v2/{repo}/manifests/" in url:
                if isinstance(answer, list):
                    n = attempts[repo] = attempts.get(repo, -1) + 1
                    answer = answer[min(n, len(answer) - 1)]
                if isinstance(answer, Exception):
                    raise answer
                if answer == 200:
                    break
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
        failed, _, _ = image_watch.failures(rel, registry({"kserve/kserve-kernelcachenode-agent": 404}, calls))
        self.assertEqual(failed, {})
        self.assertIn("https://ghcr.io/v2/up/pinned/manifests/sha256:" + "b" * 64, calls)  # asked by digest

    def test_removed_digest_fails(self):
        failed, _, _ = self.run_with({"up/pinned": 404, "kserve/kserve-kernelcachenode-agent": 404})
        self.assertEqual(list(failed), [PINNED])
        self.assertIn("HTTP 404", failed[PINNED])

    def test_digest_with_tag_and_auth(self):
        image = "gcr.io/knative-releases/x/queue:v1@sha256:" + "c" * 64
        calls = []
        failed, _, _ = image_watch.failures({image: ["knative"]}, registry({"knative-releases/x/queue": 401}, calls))
        self.assertIn("HTTP 401", failed[image])   # 401 even with a token: gone or private
        self.assertTrue(any("auth.example/token" in c for c in calls))
        failed, _, _ = image_watch.failures({image: ["knative"]}, registry({}))
        self.assertEqual(failed, {})

    def test_unpublished_table_does_not_excuse_a_digest(self):
        failed, _, _ = image_watch.failures({PINNED: ["dex"]}, registry({"up/pinned": 404}),
                                         table={PINNED: {"module": "dex", "issue": 1}})
        self.assertIn(PINNED, failed)

    def test_removed_image_fails(self):
        failed, _, _ = self.run_with({"up/kserve": 404, "kserve/kserve-kernelcachenode-agent": 404})
        self.assertEqual(list(failed), ["ghcr.io/up/kserve:v1"])
        self.assertIn("HTTP 404", failed["ghcr.io/up/kserve:v1"])

    def test_unpublished_image_may_answer_401_or_404(self):
        for status in (401, 404):
            failed, _, notes = self.run_with({"kserve/kserve-kernelcachenode-agent": status})
            self.assertEqual(failed, {})
            self.assertIn(f"HTTP {status}", notes[0])

    def test_unpublished_image_5xx_fails(self):
        failed, _, _ = self.run_with({"kserve/kserve-kernelcachenode-agent": 503})
        self.assertIn(UNPUBLISHED, failed)

    def test_network_error_names_the_image(self):
        failed, _, _ = self.run_with({"up/pilot": ConnectionResetError("reset"),
                                   "kserve/kserve-kernelcachenode-agent": 404})
        self.assertEqual(failed, {"ghcr.io/up/pilot:1.0": "reset"})

    def test_retries_before_failing(self):
        calls = []
        sleeps = []
        get = image_watch.image_digests.with_retry(registry({"up/kubectl": 502}, calls), sleep=sleeps.append)
        failed, _, _ = image_watch.failures({"docker.io/up/kubectl:1.2": ["oauth2-proxy"]}, get)
        self.assertIn("HTTP 502", failed["docker.io/up/kubectl:1.2"])
        self.assertEqual(sleeps, [2, 4, 8])
        self.assertEqual(len(calls), 4)


class RateLimit(unittest.TestCase):
    """#269: a registry that still answers HTTP 429 after the retries leaves the image not checked."""
    KUBECTL = "docker.io/up/kubectl:1.2"

    def retrying(self, answers, calls=None, token=200):
        return image_watch.image_digests.with_retry(registry(answers, calls, token), sleep=lambda s: None)

    def test_manifest_429_is_inconclusive_not_failed(self):
        calls = []
        failed, inconclusive, _ = image_watch.failures({self.KUBECTL: ["m"]}, self.retrying({"up/kubectl": 429}, calls))
        self.assertEqual(failed, {})
        self.assertIn("HTTP 429", inconclusive[self.KUBECTL])
        self.assertEqual(len([c for c in calls if "/manifests/" in c]), 4)

    def test_token_429_is_inconclusive(self):
        failed, inconclusive, _ = image_watch.failures({self.KUBECTL: ["m"]},
                                                       self.retrying({"up/kubectl": 401}, token=429))
        self.assertEqual(failed, {})
        self.assertIn("token request returned HTTP 429", inconclusive[self.KUBECTL])

    def test_digest_ref_429_is_inconclusive(self):
        failed, inconclusive, _ = image_watch.failures({PINNED: ["dex"]}, self.retrying({"up/pinned": 429}))
        self.assertEqual(failed, {})
        self.assertIn("HTTP 429", inconclusive[PINNED])

    def test_429_then_200_resolves(self):
        failed, inconclusive, _ = image_watch.failures({self.KUBECTL: ["m"]}, self.retrying({"up/kubectl": [429, 200]}))
        self.assertEqual((failed, inconclusive), ({}, {}))

    def test_404_still_fails_when_another_image_is_throttled(self):
        images = {self.KUBECTL: ["m"], "ghcr.io/up/kserve:v1": ["kserve"]}
        failed, inconclusive, _ = image_watch.failures(images, self.retrying({"up/kubectl": 429, "up/kserve": 404}))
        self.assertEqual(list(failed), ["ghcr.io/up/kserve:v1"])
        self.assertIn("HTTP 404", failed["ghcr.io/up/kserve:v1"])
        self.assertEqual(list(inconclusive), [self.KUBECTL])

    def test_unpublished_image_429_is_inconclusive(self):
        failed, inconclusive, notes = image_watch.failures(
            {UNPUBLISHED: ["kserve"]}, self.retrying({"kserve/kserve-kernelcachenode-agent": 429}))
        self.assertEqual(failed, {})
        self.assertIn(UNPUBLISHED, inconclusive)
        self.assertFalse(image_watch.published_now(notes))
        self.assertEqual(notes, [])

    def test_later_images_on_a_throttled_host_are_not_asked(self):
        calls = []
        images = {"docker.io/up/a:1": ["m"], "docker.io/up/b:1": ["m"], "ghcr.io/up/c:1": ["m"]}
        throttled = set()
        failed, inconclusive, _ = image_watch.failures(images, self.retrying({"up/a": 429}, calls),
                                                       throttled_hosts=throttled)
        self.assertEqual(failed, {})
        self.assertEqual(sorted(inconclusive), ["docker.io/up/a:1", "docker.io/up/b:1"])
        self.assertIn("not asked: registry-1.docker.io rate limited an earlier request in this run",
                      inconclusive["docker.io/up/b:1"])
        self.assertFalse(any("/up/b/" in c for c in calls))
        self.assertTrue(any("ghcr.io/v2/up/c/" in c for c in calls))
        self.assertEqual(throttled, {"registry-1.docker.io"})

    def test_persistent_network_error_still_fails(self):
        calls = []
        images = {"docker.io/up/a:1": ["m"], "docker.io/up/b:1": ["m"]}
        failed, inconclusive, _ = image_watch.failures(
            images, self.retrying({"up/a": ConnectionResetError("reset")}, calls))
        self.assertEqual(failed, {"docker.io/up/a:1": "reset"})
        self.assertEqual(inconclusive, {})
        self.assertTrue(any("/up/b/" in c for c in calls))   # no 429, so the host is still asked

    def test_persistent_5xx_does_not_throttle_the_host(self):
        throttled = set()
        failed, inconclusive, _ = image_watch.failures({self.KUBECTL: ["m"]}, self.retrying({"up/kubectl": 503}),
                                                       throttled_hosts=throttled)
        self.assertIn(self.KUBECTL, failed)
        self.assertEqual((inconclusive, throttled), ({}, set()))


class Main(unittest.TestCase):
    def run_main(self, answers, release=RELEASE, kind=KIND):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "r.json").write_text(json.dumps(release))
            (root / "k.json").write_text(json.dumps(kind))
            (root / "out").write_text("")
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(root / "out")}), contextlib.redirect_stdout(out):
                broken = image_watch.main(["--release", str(root / "r.json"), "--kind", str(root / "k.json"),
                                           "--body", str(root / "body.md"), "--github-output"], get=registry(answers))
            return broken, (root / "body.md").read_text(), (root / "out").read_text(), out.getvalue()

    def test_nothing_broken(self):
        broken, body, gh, out = self.run_main({"kserve/kserve-kernelcachenode-agent": 404})
        self.assertFalse(broken)
        self.assertEqual(gh, "broken=false\nattention=false\ninconclusive=false\nnot_checked=0\nthrottled_hosts=\n")
        self.assertEqual(body.count("All resolve."), 2)
        self.assertIn("0 of 4 release image(s) and 0 of 1 Kind-only image(s) do not resolve now. "
                      "1 of the checked images are pinned by digest", body)
        self.assertIn("0 not resolving, 0 not checked, broken=false", out)

    def test_published_now_needs_attention_but_is_not_broken(self):
        broken, body, gh, _ = self.run_main({})
        self.assertFalse(broken)
        self.assertEqual(gh, "broken=false\nattention=true\ninconclusive=false\nnot_checked=0\nthrottled_hosts=\n")
        self.assertIn("is published now", body)

    def test_release_and_kind_failures_are_reported_separately(self):
        broken, body, gh, out = self.run_main({"up/pilot": 404, "up/kubectl": 401,
                                               "kserve/kserve-kernelcachenode-agent": 404})
        self.assertTrue(broken)
        self.assertEqual(gh, "broken=true\nattention=true\ninconclusive=false\nnot_checked=0\nthrottled_hosts=\n")
        release, kind = body.split("### Kind-only")
        self.assertIn("| `ghcr.io/up/pilot:1.0` | istio, kserve |", release)
        self.assertNotIn("kubectl", release)
        self.assertIn("| `docker.io/up/kubectl:1.2` | oauth2-proxy |", kind)
        self.assertIn("FAIL kind-only image docker.io/up/kubectl:1.2 (oauth2-proxy)", out)

    def test_throttled_host_carries_to_the_kind_pass(self):
        mysql = "docker.io/library/mysql:8.4"
        release = {**RELEASE, "modules": {**RELEASE["modules"], "mysql": [mysql]}}
        kind = {**KIND, "modules": {**KIND["modules"], "mysql": [mysql]}}
        broken, body, _, out = self.run_main({"library/mysql": 429, "kserve/kserve-kernelcachenode-agent": 404},
                                             release, kind)
        self.assertFalse(broken)
        self.assertIn(f"NOT CHECKED {mysql} (mysql): ", out)
        self.assertIn("NOT CHECKED docker.io/up/kubectl:1.2 (oauth2-proxy): not asked: registry-1.docker.io", out)
        self.assertIn(f"| `{mysql}` | release | mysql |", body)
        self.assertIn("| `docker.io/up/kubectl:1.2` | Kind-only | oauth2-proxy |", body)

    def test_only_inconclusive_is_not_broken(self):
        broken, body, gh, out = self.run_main({"up/kubectl": 429, "kserve/kserve-kernelcachenode-agent": 404})
        self.assertFalse(broken)
        self.assertEqual(gh, "broken=false\nattention=false\ninconclusive=true\nnot_checked=1\n"
                             "throttled_hosts=registry-1.docker.io\n")
        self.assertIn("### Not checked (HTTP 429 after retries)", body)
        self.assertIn("0 of 4 checked release image(s) and 0 of 0 checked Kind-only image(s) do not resolve now. "
                      "1 image(s) could not be checked", body)
        self.assertIn("It is not a failure. The next weekly run asks again.", body)
        self.assertIn("NOT CHECKED docker.io/up/kubectl:1.2 (oauth2-proxy): ", out)
        self.assertIn("0 not resolving, 1 not checked (rate limited: registry-1.docker.io), broken=false", out)

    def test_no_all_resolve_where_an_image_was_not_checked(self):
        _, body, _, _ = self.run_main({"up/kubectl": 429, "kserve/kserve-kernelcachenode-agent": 404})
        release, kind = body.split("### Kind-only")
        kind, not_checked = kind.split("### Not checked")
        self.assertIn("All resolve.", release)
        self.assertNotIn("All resolve.", kind)
        self.assertIn("No failure. 1 not checked, see below.", kind)
        self.assertIn("only when every image was checked", body)
        self.assertIn("A 429 that outlasts the retries is listed as not checked", body)

    def test_failure_and_inconclusive_together(self):
        broken, body, gh, out = self.run_main({"up/pilot": 404, "up/kubectl": 429,
                                               "kserve/kserve-kernelcachenode-agent": 404})
        self.assertTrue(broken)
        self.assertEqual(gh, "broken=true\nattention=true\ninconclusive=true\nnot_checked=1\n"
                             "throttled_hosts=registry-1.docker.io\n")
        release, rest = body.split("### Kind-only")
        kind, not_checked = rest.split("### Not checked")
        self.assertIn("| `ghcr.io/up/pilot:1.0` | istio, kserve |", release)
        self.assertNotIn("kubectl", release + kind)
        self.assertIn("| `docker.io/up/kubectl:1.2` | Kind-only | oauth2-proxy |", not_checked)
        self.assertNotIn("pilot", not_checked)
        self.assertIn("FAIL release image ghcr.io/up/pilot:1.0", out)
        self.assertIn("NOT CHECKED docker.io/up/kubectl:1.2", out)

    def test_bad_input_exits(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "r.json"
            p.write_text("[]")
            with self.assertRaises(SystemExit) as cm:
                image_watch.main(["--release", str(p), "--kind", str(p), "--body", str(pathlib.Path(d) / "b")])
            self.assertIn("bad input", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
