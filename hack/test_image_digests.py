"""Unit tests for hack/image_digests.py. Run: python3 -m unittest hack/test_image_digests.py

Offline: the fixtures below have the shape of real registry responses (trimmed), and a
fake `get` stands in for the HTTP calls.
"""
import hashlib
import json
import pathlib
import http.client
import sys
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import image_digests as d  # noqa: E402

AMD64 = "sha256:" + "a" * 64
ARM64 = "sha256:" + "b" * 64
ATTEST = "sha256:" + "c" * 64

# An OCI index as ghcr.io returns it for a multi-arch tag, with a BuildKit attestation entry.
OCI_INDEX = json.dumps({
    "schemaVersion": 2,
    "mediaType": "application/vnd.oci.image.index.v1+json",
    "manifests": [
        {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": ARM64, "size": 1,
         "platform": {"architecture": "arm64", "os": "linux", "variant": "v8"}},
        {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": AMD64, "size": 1,
         "platform": {"architecture": "amd64", "os": "linux"}},
        {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": ATTEST, "size": 1,
         "platform": {"architecture": "unknown", "os": "unknown"},
         "annotations": {"vnd.docker.reference.type": "attestation-manifest"}},
    ],
}).encode()

# A Docker manifest list as Docker Hub returns it.
DOCKER_LIST = json.dumps({
    "schemaVersion": 2,
    "mediaType": "application/vnd.docker.distribution.manifest.list.v2+json",
    "manifests": [
        {"digest": ARM64, "platform": {"architecture": "arm64", "os": "linux"}},
        {"digest": AMD64, "platform": {"architecture": "amd64", "os": "linux"}},
    ],
}).encode()

# A single-platform manifest.
SINGLE = json.dumps({
    "schemaVersion": 2,
    "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
    "config": {"digest": "sha256:" + "d" * 64},
    "layers": [],
}).encode()

CHALLENGE = 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",scope="repository:library/mysql:pull"'


class ParseRef(unittest.TestCase):
    def test_docker_hub_official_image(self):
        self.assertEqual(d.parse_ref("mysql:8.4"), ("registry-1.docker.io", "library/mysql", "8.4"))

    def test_docker_hub_with_explicit_host(self):
        self.assertEqual(d.parse_ref("docker.io/istio/pilot:1.31.3"), ("registry-1.docker.io", "istio/pilot", "1.31.3"))

    def test_other_registry_with_nested_repo(self):
        self.assertEqual(
            d.parse_ref("ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter-scipy:v1.9.2"),
            ("ghcr.io", "kubeflow/kubeflow/notebook-servers/jupyter-scipy", "v1.9.2"),
        )

    def test_registry_with_port(self):
        self.assertEqual(d.parse_ref("localhost:5000/x/y:1"), ("localhost:5000", "x/y", "1"))

    def test_no_tag_is_an_error(self):
        for image in ("ghcr.io/x/y", "localhost:5000/x/y"):
            with self.assertRaises(d.ResolveError):
                d.parse_ref(image)


class ParseDigestRef(unittest.TestCase):
    def test_tag_and_digest(self):
        self.assertEqual(d.parse_digest_ref("gcr.io/knative-releases/x/queue:v1@sha256:" + "c" * 64),
                         ("gcr.io", "knative-releases/x/queue", "sha256:" + "c" * 64))

    def test_docker_hub_digest_only(self):
        self.assertEqual(d.parse_digest_ref("mysql@sha256:" + "c" * 64),
                         ("registry-1.docker.io", "library/mysql", "sha256:" + "c" * 64))

    def test_bad_digest_is_an_error(self):
        with self.assertRaises(d.ResolveError):
            d.parse_digest_ref("ghcr.io/x/y@sha256:abc")


class CheckPinned(unittest.TestCase):
    IMAGE = "ghcr.io/x/y:1@sha256:" + "c" * 64

    def test_served_digest_passes(self):
        calls = []
        d.check_pinned(self.IMAGE, lambda url, headers: (calls.append(url), (200, {}, b"{}"))[1])
        self.assertEqual(calls, ["https://ghcr.io/v2/x/y/manifests/sha256:" + "c" * 64])

    def test_missing_digest_fails_with_status(self):
        with self.assertRaises(d.ResolveError) as cm:
            d.check_pinned(self.IMAGE, lambda url, headers: (404, {}, b""))
        self.assertEqual(cm.exception.status, 404)


class RepositoryOf(unittest.TestCase):
    def test_drops_only_the_tag(self):
        self.assertEqual(d.repository_of("localhost:5000/x/y:1"), "localhost:5000/x/y")
        self.assertEqual(d.repository_of("mysql:8.4"), "mysql")


class PickDigest(unittest.TestCase):
    def test_oci_index_picks_linux_amd64(self):
        self.assertEqual(d.pick_digest("application/vnd.oci.image.index.v1+json", OCI_INDEX), AMD64)

    def test_docker_manifest_list_picks_linux_amd64(self):
        self.assertEqual(
            d.pick_digest("application/vnd.docker.distribution.manifest.list.v2+json; charset=utf-8", DOCKER_LIST), AMD64)

    def test_media_type_from_the_body_when_the_header_is_missing(self):
        self.assertEqual(d.pick_digest("", OCI_INDEX), AMD64)

    def test_index_without_amd64_is_an_error(self):
        body = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json",
                           "manifests": [{"digest": ARM64, "platform": {"os": "linux", "architecture": "arm64"}}]}).encode()
        with self.assertRaisesRegex(d.ResolveError, "linux/amd64"):
            d.pick_digest("", body)

    def test_single_manifest_uses_the_header_digest(self):
        header = "sha256:" + "e" * 64
        self.assertEqual(d.pick_digest("application/vnd.docker.distribution.manifest.v2+json", SINGLE, header), header)

    def test_single_manifest_without_header_hashes_the_body(self):
        self.assertEqual(d.pick_digest("application/vnd.docker.distribution.manifest.v2+json", SINGLE),
                         "sha256:" + hashlib.sha256(SINGLE).hexdigest())

    def test_unknown_media_type_is_an_error(self):
        with self.assertRaises(d.ResolveError):
            d.pick_digest("application/vnd.docker.distribution.manifest.v1+prettyjws", b"{}")


class Challenge(unittest.TestCase):
    def test_parses_bearer_parameters(self):
        self.assertEqual(d.parse_challenge(CHALLENGE), {
            "realm": "https://auth.docker.io/token", "service": "registry.docker.io",
            "scope": "repository:library/mysql:pull"})

    def test_token_url(self):
        self.assertEqual(d.token_url(d.parse_challenge(CHALLENGE), "library/mysql"),
                         "https://auth.docker.io/token?scope=repository%3Alibrary%2Fmysql%3Apull&service=registry.docker.io")

    def test_token_url_without_scope_asks_for_pull(self):
        self.assertIn("scope=repository%3Ax%2Fy%3Apull", d.token_url({"realm": "https://r/token"}, "x/y"))

    def test_basic_auth_is_not_supported(self):
        with self.assertRaises(d.ResolveError):
            d.parse_challenge('Basic realm="x"')


class FakeRegistry:
    """Answers 401 with a challenge until the request carries the token."""

    def __init__(self, body=DOCKER_LIST, content_type="application/vnd.docker.distribution.manifest.list.v2+json",
                 failures=(), token_body=None):
        self.body, self.content_type, self.calls = body, content_type, []
        # Answers (or exceptions) given before the normal ones, one per request.
        self.failures = list(failures)
        self.token_body = json.dumps({"token": "t0k"}).encode() if token_body is None else token_body

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if self.failures:
            f = self.failures.pop(0)
            if isinstance(f, Exception):
                raise f
            return f
        if url.startswith("https://auth.docker.io/token"):
            return 200, {}, self.token_body
        if headers.get("Authorization") != "Bearer t0k":
            return 401, {"WWW-Authenticate": CHALLENGE}, b""
        return 200, {"Content-Type": self.content_type}, self.body


class Resolve(unittest.TestCase):
    def test_anonymous_token_flow(self):
        get = FakeRegistry()
        self.assertEqual(d.resolve("mysql:8.4", get), AMD64)
        self.assertEqual(get.calls[0][0], "https://registry-1.docker.io/v2/library/mysql/manifests/8.4")
        self.assertIn("application/vnd.oci.image.index.v1+json", get.calls[0][1]["Accept"])
        self.assertEqual(len(get.calls), 3)

    def test_http_error_names_the_image(self):
        with self.assertRaisesRegex(d.ResolveError, r"ghcr.io/x/gone:1: manifest request returned HTTP 404"):
            d.resolve("ghcr.io/x/gone:1", lambda url, headers: (404, {}, b""))

    def test_manifest_status_is_kept(self):
        # #179: list_images.py tolerates 401 or 404 only from the manifest request of an unpublished image.
        with self.assertRaises(d.ResolveError) as cm:
            d.resolve("ghcr.io/x/gone:1", lambda url, headers: (404, {}, b""))
        self.assertEqual(cm.exception.status, 404)

    def test_manifest_401_after_the_token_keeps_status_401(self):
        get = FakeRegistry(failures=[(401, {"WWW-Authenticate": CHALLENGE}, b""), (200, {}, json.dumps({"token": "t0k"}).encode()),
                                     (401, {}, b"")])
        with self.assertRaises(d.ResolveError) as cm:
            d.resolve("mysql:8.4", get)
        self.assertEqual(cm.exception.status, 401)

    def test_token_failure_has_no_status(self):
        get = FakeRegistry(failures=[(401, {"WWW-Authenticate": CHALLENGE}, b""), (404, {}, b"")])
        with self.assertRaisesRegex(d.ResolveError, "token request returned HTTP 404") as cm:
            d.resolve("mysql:8.4", get)
        self.assertIsNone(cm.exception.status)

    def test_resolve_all_skips_pinned_and_collects_errors(self):
        pinned = "ghcr.io/x/p:1@sha256:" + "f" * 64

        def get(url, headers):
            if "/bad/" in url:
                return 404, {}, b""
            return 200, {"Content-Type": "application/vnd.oci.image.index.v1+json"}, OCI_INDEX

        digests, errors = d.resolve_all([pinned, "ghcr.io/x/ok:1", "ghcr.io/x/ok:1", "ghcr.io/bad/b:2"], get)
        self.assertEqual(digests, {"ghcr.io/x/ok:1": AMD64})
        self.assertEqual(len(errors), 1)
        self.assertIn("ghcr.io/bad/b:2", errors[0])

    def test_non_json_token_response(self):
        get = FakeRegistry(token_body=b"<html>busy</html>")
        with self.assertRaisesRegex(d.ResolveError, r"^mysql:8.4: bad token response$"):
            d.resolve("mysql:8.4", get)

    def test_resolve_all_collects_http_exceptions(self):
        def get(url, headers):
            if "/cut/" in url:
                raise http.client.IncompleteRead(b"")
            return 200, {"Content-Type": "application/vnd.oci.image.index.v1+json"}, OCI_INDEX

        digests, errors = d.resolve_all(["ghcr.io/cut/a:1", "ghcr.io/x/ok:1"], get)
        self.assertEqual(digests, {"ghcr.io/x/ok:1": AMD64})
        self.assertEqual(len(errors), 1)


class Retry(unittest.TestCase):
    def test_503_then_200(self):
        sleeps = []
        reg = FakeRegistry(failures=[(503, {}, b"")])
        self.assertEqual(d.resolve("mysql:8.4", d.with_retry(reg, sleep=sleeps.append)), AMD64)
        self.assertEqual(sleeps, [2])
        self.assertEqual(len(reg.calls), 4)

    def test_429_honours_retry_after(self):
        sleeps = []
        reg = FakeRegistry(failures=[(429, {"Retry-After": "5"}, b"")])
        self.assertEqual(d.resolve("mysql:8.4", d.with_retry(reg, sleep=sleeps.append)), AMD64)
        self.assertEqual(sleeps, [5])

    def test_network_error_then_200(self):
        sleeps = []
        reg = FakeRegistry(failures=[urllib.error.URLError("timed out"), TimeoutError()])
        self.assertEqual(d.resolve("mysql:8.4", d.with_retry(reg, sleep=sleeps.append)), AMD64)
        self.assertEqual(sleeps, [2, 4])

    def test_gives_up_after_three_retries(self):
        sleeps = []
        get = d.with_retry(lambda url, headers: (502, {}, b""), sleep=sleeps.append)
        with self.assertRaisesRegex(d.ResolveError, r"returned HTTP 502"):
            d.resolve("ghcr.io/x/a:1", get)
        self.assertEqual(sleeps, [2, 4, 8])

    def test_no_retry_on_404(self):
        sleeps = []
        get = d.with_retry(lambda url, headers: (404, {}, b""), sleep=sleeps.append)
        with self.assertRaises(d.ResolveError):
            d.resolve("ghcr.io/x/a:1", get)
        self.assertEqual(sleeps, [])

    def test_retry_after_is_capped_and_ignores_dates(self):
        self.assertEqual(d.retry_after({"Retry-After": "3600"}, 2), d.MAX_RETRY_AFTER)
        self.assertEqual(d.retry_after({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, 4), 4)
        self.assertEqual(d.retry_after({}, 8), 8)


if __name__ == "__main__":
    unittest.main()
