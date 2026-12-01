#!/usr/bin/env python3
"""Resolve image tags to their linux/amd64 manifest digests (#141).

The release scans each image by digest, not by tag, so the SBOM matches the bytes the
tag pointed to at release time. This module asks each registry over the OCI
distribution HTTP API (`GET /v2/<repo>/manifests/<tag>`), with an anonymous bearer
token when the registry asks for one. It needs only the Python standard library, so it
adds no tool to the release runner.

- A multi-platform index (OCI index or Docker manifest list): the digest of its
  linux/amd64 entry. No such entry is an error.
- A single manifest: the registry's Docker-Content-Digest header, or the sha256 of the
  body. Its platform is not checked here; syft's `--platform linux/amd64` checks it.
- An image already pinned by digest (`...@sha256:...`) is used as it is and never asked for.
  `check_pinned` asks the registry whether it still serves that digest (#211).

Each request is retried 3 times (after 2s, 4s and 8s, or the registry's Retry-After) on
HTTP 429, on a 5xx status, and on a network error or timeout. One rate limit or one
registry hiccup then does not fail the release.

amd64 only: ARM64 is a non-goal (design doc).
"""
import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}
ACCEPT = ", ".join(sorted(INDEX_TYPES | MANIFEST_TYPES))
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
PLATFORM = ("linux", "amd64")


class ResolveError(Exception):
    """`status` is the manifest request's HTTP status, when that request failed; otherwise None."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def is_pinned(image: str) -> bool:
    return "@sha256:" in image


def parse_ref(image: str):
    """(registry API host, repository, tag) of a tag reference. Docker Hub rules apply
    to a name with no registry part: `mysql:8.4` is registry-1.docker.io/library/mysql."""
    name, sep, tag = image.rpartition(":")
    if not sep or "/" in tag:
        raise ResolveError(f"{image}: no tag")
    return (*parse_name(name), tag)


def parse_name(name: str):
    """(registry API host, repository) of an image name with no tag or digest."""
    first, slash, rest = name.partition("/")
    if slash and ("." in first or ":" in first or first == "localhost"):
        host, repo = first, rest
    else:
        host, repo = "docker.io", name
    if host == "docker.io":
        host = "registry-1.docker.io"
        if "/" not in repo:
            repo = f"library/{repo}"
    return host, repo


def parse_digest_ref(image: str):
    """(registry API host, repository, digest) of `name[:tag]@sha256:...`. The tag is ignored:
    the registry serves the digest whatever the tag points to now."""
    name, _, digest = image.partition("@")
    if not DIGEST.match(digest):
        raise ResolveError(f"{image}: no sha256 digest")
    return (*parse_name(repository_of(name)), digest)


def repository_of(image: str) -> str:
    """The image name without its tag: `docker.io/istio/pilot:1.31.3` -> `docker.io/istio/pilot`."""
    return re.sub(r":[^:/]+$", "", image)


def parse_challenge(header: str) -> dict:
    """The parameters of a `WWW-Authenticate: Bearer realm="...",service="...",scope="..."` header."""
    scheme, _, params = header.partition(" ")
    if scheme.lower() != "bearer":
        raise ResolveError(f"unsupported auth scheme {scheme!r}")
    return dict(re.findall(r'(\w+)="([^"]*)"', params))


def token_url(challenge: dict, repo: str) -> str:
    if "realm" not in challenge:
        raise ResolveError("auth challenge has no realm")
    query = {"scope": challenge.get("scope") or f"repository:{repo}:pull"}
    if challenge.get("service"):
        query["service"] = challenge["service"]
    return challenge["realm"] + "?" + urllib.parse.urlencode(query)


def pick_digest(media_type: str, body: bytes, header_digest: str = "", platform=PLATFORM) -> str:
    """The digest to scan, from a manifest response (see the module docstring)."""
    media_type = (media_type or "").split(";")[0].strip()
    doc = json.loads(body)
    media_type = media_type or doc.get("mediaType", "")
    if media_type in INDEX_TYPES:
        for m in doc.get("manifests") or []:
            p = m.get("platform") or {}
            if (p.get("os"), p.get("architecture")) == platform and DIGEST.match(m.get("digest", "")):
                return m["digest"]
        raise ResolveError(f"index has no {'/'.join(platform)} manifest")
    if media_type in MANIFEST_TYPES:
        digest = header_digest or "sha256:" + hashlib.sha256(body).hexdigest()
        if not DIGEST.match(digest):
            raise ResolveError(f"bad digest {digest!r}")
        return digest
    raise ResolveError(f"unexpected manifest media type {media_type!r}")


RETRY_DELAYS = (2, 4, 8)
MAX_RETRY_AFTER = 60
# Network errors worth a retry: URLError, timeouts and resets are OSErrors; a cut-off
# body (IncompleteRead) is an http.client.HTTPException.
TRANSIENT_ERRORS = (OSError, http.client.HTTPException)


def get_once(url: str, headers: dict):
    """(status, headers, body). Raises nothing for HTTP error statuses."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def retryable(status: int) -> bool:
    return status == 429 or status >= 500


def retry_after(headers, default: float) -> float:
    """The Retry-After seconds, capped; `default` when the header is absent or a date."""
    value = (headers or {}).get("Retry-After", "")
    try:
        return min(max(float(value), 0), MAX_RETRY_AFTER)
    except (TypeError, ValueError):
        return default


def with_retry(get, sleep=time.sleep, delays=RETRY_DELAYS):
    """`get` with a retry on HTTP 429, on a 5xx status and on a transient network error.
    The last attempt's status is returned, or its error is raised."""
    def retrying(url: str, headers: dict):
        for delay in (*delays, None):
            try:
                status, h, body = get(url, headers)
            except TRANSIENT_ERRORS:
                if delay is None:
                    raise
                sleep(delay)
                continue
            if delay is None or not retryable(status):
                return status, h, body
            sleep(retry_after(h, delay))
    return retrying


http_get = with_retry(get_once)


def get_manifest(image: str, host: str, repo: str, ref: str, get=http_get):
    """(status, headers, body) of `GET /v2/<repo>/manifests/<ref>`, with an anonymous
    bearer token when the registry answers 401 with a challenge."""
    url = f"https://{host}/v2/{repo}/manifests/{ref}"
    headers = {"Accept": ACCEPT}
    status, h, body = get(url, headers)
    if status == 401:
        challenge = parse_challenge(h.get("WWW-Authenticate", ""))
        s, _, tbody = get(token_url(challenge, repo), {})
        if s != 200:
            raise ResolveError(f"{image}: token request returned HTTP {s}")
        try:
            t = json.loads(tbody)
        except ValueError:
            raise ResolveError(f"{image}: bad token response") from None
        token = (t.get("token") or t.get("access_token")) if isinstance(t, dict) else None
        if not token:
            raise ResolveError(f"{image}: token response has no token")
        status, h, body = get(url, {**headers, "Authorization": f"Bearer {token}"})
    return status, h, body


def resolve(image: str, get=http_get) -> str:
    """The linux/amd64 digest of a tag reference."""
    status, h, body = get_manifest(image, *parse_ref(image), get)
    if status != 200:
        raise ResolveError(f"{image}: manifest request returned HTTP {status}", status)
    try:
        return pick_digest(h.get("Content-Type", ""), body, h.get("Docker-Content-Digest", ""))
    except (ResolveError, ValueError) as e:
        raise ResolveError(f"{image}: {e}") from None


def check_pinned(image: str, get=http_get) -> None:
    """Raise ResolveError unless the registry still serves the manifest a digest reference
    names (#211). Same auth and retries as `resolve`."""
    status, _, _ = get_manifest(image, *parse_digest_ref(image), get)
    if status != 200:
        raise ResolveError(f"{image}: manifest request returned HTTP {status}", status)


def resolve_all(images, get=http_get):
    """({tag image: digest} for every image not pinned by digest, [errors])."""
    digests, errors = {}, []
    for image in sorted(set(images)):
        if is_pinned(image):
            continue
        try:
            digests[image] = resolve(image, get)
        except (ResolveError, *TRANSIENT_ERRORS) as e:
            errors.append(str(e))
    return digests, errors
