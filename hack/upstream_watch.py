#!/usr/bin/env python3
"""Detect a newer release of the upstream Kubeflow Community Distribution (kubeflow/manifests,
renamed kubeflow/community-distribution) than the one Keelson pins.

upstream.manifestsRepo must be in check_rules.UPSTREAM_REPOS (#201): the old or the new repo name.

Prints the newest release tag and exits 0. With --github-output, also writes
`current`, `latest` and `newer=true|false` to $GITHUB_OUTPUT for the workflow.
Release tags look like 26.03.1 (YY.MM.patch). Release candidates are ignored.

With --tool-pins <file> (for example hack/kind-up.sh), it checks only the tool pins in
TOOL_PINS: one `pin NAME current=... latest=... newer=...` line each. With
--github-output it writes `pins_newer=true|false`, and a Markdown table to pins.md.
Only vX.Y.Z tags count (no -rc, -alpha, -beta). A pin that is not in the file gets a NOTE.

With --charts <modules dir> (ADR 0005 point 6), it checks every `source.type: helm`
module: one `chart NAME current=... latest=... newer=... [digest=sha256:...]` line each.
An OCI repo (no scheme, for example ghcr.io/mlflow/charts) is read with the registry API
and an anonymous pull token; an https:// repo with its index.yaml. Only X.Y.Z versions
count (no -rc, no +build, no other tags). The digest of a newer version is printed when
the registry gives it. With --github-output it writes `charts_newer=true|false`, and a
Markdown table to charts.md.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.parse
import urllib.request

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_rules import UPSTREAM_REPOS  # noqa: E402

TAG_RE = re.compile(r"^(\d{2})\.(\d{2})(?:\.(\d+))?$")
SEMVER_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
# Variable in the pins file -> upstream repo.
TOOL_PINS = {
    "ARGOCD_VERSION": "https://github.com/argoproj/argo-cd",
    "FLUX_VERSION": "https://github.com/fluxcd/flux2",
    "METRICS_SERVER_VERSION": "https://github.com/kubernetes-sigs/metrics-server",
}


def parse(tag):
    m = TAG_RE.match(tag)
    return tuple(int(x or 0) for x in m.groups()) if m else None


def check_repo(repo):
    """Exit unless repo is the upstream repo under one of its names (#201). Same match as R1."""
    if repo.rstrip("/") not in UPSTREAM_REPOS:
        sys.exit(f"upstream_watch: upstream.manifestsRepo is {repo}, not an upstream repo: "
                 f"use one of {', '.join(UPSTREAM_REPOS)}")


def remote_tags(repo):
    out = subprocess.run(["git", "ls-remote", "--tags", repo], check=True,
                         capture_output=True, text=True).stdout
    return {line.split("refs/tags/")[1].removesuffix("^{}")
            for line in out.splitlines() if "refs/tags/" in line}


def latest_tag(repo):
    releases = [t for t in remote_tags(repo) if parse(t)]
    return max(releases, key=parse)


def semver(tag):
    m = SEMVER_RE.match(tag)
    return tuple(int(x) for x in m.groups()) if m else None


def check_pins(pins_file):
    """Return (rows, any_newer). rows: (name, current, latest, newer); NOTE lines are printed."""
    text = pathlib.Path(pins_file).read_text()
    rows = []
    for name, repo in TOOL_PINS.items():
        m = re.search(rf'^{name}="([^"]*)"', text, re.M)
        if not m:
            print(f"NOTE pin {name} not found in {pins_file}; skipped")
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"::warning::pin {name} not found in {pins_file}")
            continue
        current = m.group(1)
        if not semver(current):
            sys.exit(f"upstream_watch: {name} in {pins_file} is '{current}', expected vX.Y.Z")
        latest = max((t for t in remote_tags(repo) if semver(t)), key=semver)
        rows.append((name, current, latest, semver(latest) > semver(current)))
    return rows, any(r[3] for r in rows)


CHART_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"


def chart_version(v):
    m = CHART_VERSION_RE.match(str(v))
    return tuple(int(x) for x in m.groups()) if m else None


def http_get(url, headers=None, method="GET"):
    """Return (body bytes, response headers). Tests replace this."""
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (fixed https URLs)
        return r.read(), dict(r.headers)


def oci_parts(repo, chart):
    registry, _, path = repo.partition("/")
    return registry, f"{path}/{chart}" if path else chart


def oci_token(registry, name):
    scope = urllib.parse.quote(f"repository:{name}:pull", safe=":/")
    body, _ = http_get(f"https://{registry}/token?scope={scope}")
    return json.loads(body)["token"]


def chart_tags(repo, chart):
    """Every published version string of one chart (an OCI repo or an https:// Helm repo)."""
    if repo.startswith("https://"):
        body, _ = http_get(repo.rstrip("/") + "/index.yaml")
        entries = (yaml.safe_load(body) or {}).get("entries") or {}
        return {str(e.get("version")) for e in entries.get(chart) or []}
    registry, name = oci_parts(repo, chart)
    token = oci_token(registry, name)
    tags, url = set(), f"https://{registry}/v2/{name}/tags/list?n=1000"
    for _ in range(100):  # follow the registry's Link pagination, so a busy chart can't hide its newest tag
        body, headers = http_get(url, {"Authorization": f"Bearer {token}"})
        tags |= set(json.loads(body).get("tags") or [])
        link = {k.lower(): v for k, v in (headers or {}).items()}.get("link", "")
        nxt = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', link)
        if not nxt:
            return tags
        url = urllib.parse.urljoin(f"https://{registry}/", nxt.group(1))
    raise RuntimeError(f"{registry}/{name}: more than 100 pages of tags")


def chart_digest(repo, chart, version):
    """The manifest digest of an OCI chart version, or None (https:// repos, or no header)."""
    if repo.startswith("https://"):
        return None
    registry, name = oci_parts(repo, chart)
    token = oci_token(registry, name)
    _, headers = http_get(f"https://{registry}/v2/{name}/manifests/{version}",
                          {"Authorization": f"Bearer {token}", "Accept": OCI_MANIFEST}, method="HEAD")
    lower = {k.lower(): v for k, v in headers.items()}
    return lower.get("docker-content-digest")


def check_charts(modules_dir):
    """Return (rows, any_newer). rows: (name, chart, current, latest, newer, digest)."""
    rows = []
    for f in sorted(pathlib.Path(modules_dir).glob("*.yaml")):
        m = yaml.safe_load(f.read_text()) or {}
        src = m.get("source") or {}
        if src.get("type") != "helm":
            continue
        h = src.get("helm") or {}
        repo, chart, current = h.get("repo"), h.get("chart"), str(h.get("version"))
        if not chart_version(current):
            sys.exit(f"upstream_watch: {f}: source.helm.version is '{current}', expected X.Y.Z")
        stable = [t for t in chart_tags(repo, chart) if chart_version(t)]
        if not stable:
            sys.exit(f"upstream_watch: {repo}/{chart} has no X.Y.Z version")
        latest = max(stable, key=chart_version)
        newer = chart_version(latest) > chart_version(current)
        digest = None
        if newer:
            try:
                digest = chart_digest(repo, chart, latest)
            except OSError as e:
                print(f"NOTE chart {m['name']}: digest of {latest} not read: {e}")
        rows.append((m["name"], f"{repo}/{chart}", current, latest, newer, digest))
    return rows, any(r[4] for r in rows)


def charts_main(a):
    rows, any_newer = check_charts(a.charts)
    for name, _, current, latest, newer, digest in rows:
        extra = f" digest={digest}" if digest else ""
        print(f"chart {name} current={current} latest={latest} newer={str(newer).lower()}{extra}")
    if not rows:
        print("upstream_watch: no helm modules")
    if a.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"charts_newer={str(any_newer).lower()}\n")
        lines = ["| Module | Chart | Current | Latest | Digest |", "|---|---|---|---|---|"]
        lines += [f"| `{n}` | `{c}` | `{cur}` | `{l}`{' (newer)' if new else ''} | {f'`{d}`' if d else '-'} |"
                  for n, c, cur, l, new, d in rows]
        pathlib.Path("charts.md").write_text("\n".join(lines) + "\n")


def pins_main(a):
    rows, any_newer = check_pins(a.tool_pins)
    for name, current, latest, newer in rows:
        print(f"pin {name} current={current} latest={latest} newer={str(newer).lower()}")
    if a.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"pins_newer={str(any_newer).lower()}\n")
        lines = ["| Pin | Current | Latest |", "|---|---|---|"]
        lines += [f"| `{n}` | `{c}` | `{l}`{' (newer)' if new else ''} |" for n, c, l, new in rows]
        pathlib.Path("pins.md").write_text("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--values", default="charts/keelson/values.yaml")
    ap.add_argument("--github-output", action="store_true")
    ap.add_argument("--tool-pins", help="check the tool pins in this file instead (for example hack/kind-up.sh)")
    ap.add_argument("--charts", help="check the helm modules in this directory instead (charts/keelson/modules)")
    a = ap.parse_args()
    if a.charts:
        charts_main(a)
        return
    if a.tool_pins:
        pins_main(a)
        return
    values = yaml.safe_load(pathlib.Path(a.values).read_text())
    repo = values["upstream"]["manifestsRepo"]
    current = str(values["upstream"]["manifestsRef"])
    check_repo(repo)
    latest = latest_tag(repo)
    newer = parse(latest) > parse(current)
    print(f"current={current} latest={latest} newer={str(newer).lower()}")
    if a.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"current={current}\nlatest={latest}\nnewer={str(newer).lower()}\n")


if __name__ == "__main__":
    main()
