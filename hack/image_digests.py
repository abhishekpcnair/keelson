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

amd64 only: ARM64 is a non-goal (design doc).
"""
import hashlib
import json
import re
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
    pass


def is_pinned(image: str) -> bool:
    return "@sha256:" in image


def parse_ref(image: str):
    """(registry API host, repository, tag) of a tag reference. Docker Hub rules apply
    to a name with no registry part: `mysql:8.4` is registry-1.docker.io/library/mysql."""
    name, sep, tag = image.rpartition(":")
    if not sep or "/" in tag:
        raise ResolveError(f"{image}: no tag")
    first, slash, rest = name.partition("/")
    if slash and ("." in first or ":" in first or first == "localhost"):
        host, repo = first, rest
    else:
        host, repo = "docker.io", name
    if host == "docker.io":
        host = "registry-1.docker.io"
        if "/" not in repo:
            repo = f"library/{repo}"
    return host, repo, tag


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


def http_get(url: str, headers: dict):
    """(status, headers, body). Raises nothing for HTTP error statuses."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def resolve(image: str, get=http_get) -> str:
    """The linux/amd64 digest of a tag reference."""
    host, repo, tag = parse_ref(image)
    url = f"https://{host}/v2/{repo}/manifests/{tag}"
    headers = {"Accept": ACCEPT}
    status, h, body = get(url, headers)
    if status == 401:
        challenge = parse_challenge(h.get("WWW-Authenticate", ""))
        s, _, tbody = get(token_url(challenge, repo), {})
        if s != 200:
            raise ResolveError(f"{image}: token request returned HTTP {s}")
        t = json.loads(tbody)
        token = t.get("token") or t.get("access_token")
        if not token:
            raise ResolveError(f"{image}: token response has no token")
        status, h, body = get(url, {**headers, "Authorization": f"Bearer {token}"})
    if status != 200:
        raise ResolveError(f"{image}: manifest request returned HTTP {status}")
    try:
        return pick_digest(h.get("Content-Type", ""), body, h.get("Docker-Content-Digest", ""))
    except (ResolveError, ValueError) as e:
        raise ResolveError(f"{image}: {e}") from None


def resolve_all(images, get=http_get):
    """({tag image: digest} for every image not pinned by digest, [errors])."""
    digests, errors = {}, []
    for image in sorted(set(images)):
        if is_pinned(image):
            continue
        try:
            digests[image] = resolve(image, get)
        except (ResolveError, OSError) as e:
            errors.append(str(e))
    return digests, errors
