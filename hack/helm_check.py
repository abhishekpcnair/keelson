#!/usr/bin/env python3
"""Pull and render the third-party Helm charts that Keelson wraps (ADR 0005, #161).

Two commands:

  hack/helm_check.py pull --modules charts/keelson/modules [--out .cache/charts]
      For each `source.type: helm` module, `helm pull oci://<repo>/<chart> --version <v>`
      (or `helm pull <chart> --repo <repo>` for an https:// repo) into --out (gitignored,
      never committed). The digest must equal the module's `source.helm.digest`: an OCI tag
      can move, the digest can't. OCI: the manifest digest helm prints. https://: the
      sha256 of the archive (the index.yaml `digest`). On a mismatch the file is deleted
      and the command fails.

  hack/helm_check.py check --rendered .cache/render [--cache .cache/charts]
      For each Application whose source is a chart in check_rules.CHART_REPOS, render the
      cached chart offline the way ArgoCD does (release name = helm.releaseName or the
      Application name, namespace = the destination, values = helm.valuesObject), run
      `kubeconform -strict`, and assert:
        H1  every container image is the chart's own default image (CHART_EXPECT)
        H2  the chart-specific args are present (MLflow: --static-prefix=/mlflow/<namespace>)
        H3  the expected Service and port exist (MLflow: Service mlflow, port 5000)
        H4  no cluster-scoped object is rendered, and every kind is in NAMESPACED
        H5  no object carries sidecar.istio.io/inject: "false" (the profile's
            AuthorizationPolicies only work with the Istio sidecar)
      A missing cache file prints `SKIP helm-check: ...` and passes, except with CI=true,
      where it fails. Run `make chart-cache` first.
      Flux scenarios (#381) are skipped or rejected by kustomize_check.flux_scenarios. No
      scenario built is an error, except when the missing cache above is the reason.
$HELM and $KUBECONFORM override the tool names.
"""
import argparse
import hashlib
import os
import pathlib
import re
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_rules import CHART_REPOS  # noqa: E402
from kustomize_check import flux_scenarios, report_scenarios  # noqa: E402

HELM = os.environ.get("HELM", "helm")
KUBECONFORM = os.environ.get("KUBECONFORM", "kubeconform")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
# What each allowlisted chart must render. {version} and {namespace} are filled in.
CHART_EXPECT = {
    ("ghcr.io/mlflow/charts", "mlflow"): {
        "images": ["ghcr.io/mlflow/mlflow:v{version}-full"],
        "args": ["--static-prefix=/mlflow/{namespace}"],
        "service": ("mlflow", 5000),
    },
}
CLUSTER_SCOPED = {
    "APIService", "CertificateSigningRequest", "ClusterIssuer", "ClusterRole", "ClusterRoleBinding",
    "CustomResourceDefinition", "IngressClass", "MutatingWebhookConfiguration", "Namespace",
    "PersistentVolume", "PriorityClass", "RuntimeClass", "StorageClass", "ValidatingAdmissionPolicy",
    "ValidatingAdmissionPolicyBinding", "ValidatingWebhookConfiguration", "VolumeSnapshotClass",
}
# H4 also fails on any kind outside this list, so a cluster-scoped CRD kind can't slip through.
# Add a kind here only after checking that it is namespaced.
NAMESPACED = {
    "ConfigMap", "CronJob", "Deployment", "HorizontalPodAutoscaler", "Ingress", "Job", "NetworkPolicy",
    "PersistentVolumeClaim", "PodDisruptionBudget", "Role", "RoleBinding", "Secret", "Service",
    "ServiceAccount", "StatefulSet",
}


def helm_modules(modules_dir: pathlib.Path):
    for f in sorted(modules_dir.glob("*.yaml")):
        m = yaml.safe_load(f.read_text()) or {}
        if (m.get("source") or {}).get("type") == "helm":
            yield f, m["source"].get("helm") or {}


def cache_file(cache: pathlib.Path, chart: str, version: str) -> pathlib.Path:
    return cache / f"{chart}-{version}.tgz"


def pull(modules_dir: pathlib.Path, out: pathlib.Path) -> list:
    errors = []
    out.mkdir(parents=True, exist_ok=True)
    for f, h in helm_modules(modules_dir):
        repo, chart, version, want = h.get("repo"), h.get("chart"), str(h.get("version")), h.get("digest")
        if not (isinstance(want, str) and DIGEST_RE.match(want)):
            errors.append(f"{f}: source.helm.digest must be sha256:<64 hex>")
            continue
        dest = cache_file(out, chart, version)
        if dest.exists():
            dest.unlink()  # always re-pull, so the digest is checked every time
        https = repo.startswith("https://")
        where = [chart, "--repo", repo] if https else [f"oci://{repo}/{chart}"]
        r = subprocess.run([HELM, "pull", *where, "--version", version, "--destination", str(out)],
                           capture_output=True, text=True)
        text = r.stdout + r.stderr
        if r.returncode:
            errors.append(f"{f}: helm pull {' '.join(where)} {version} failed: {text.strip()}")
            continue
        if https:
            # An https:// Helm repo has no manifest digest: the pin is the archive's sha256,
            # the same value as the `digest` of that version in the repo's index.yaml.
            got = "sha256:" + hashlib.sha256(dest.read_bytes()).hexdigest() if dest.exists() else None
        else:
            m = re.search(r"Digest:\s*(sha256:[0-9a-f]{64})", text)
            got = m.group(1) if m else None
        if got != want:
            dest.unlink(missing_ok=True)
            errors.append(f"{f}: {repo}/{chart} {version} has digest {got or '<none>'}, the module pins {want}")
            continue
        print(f"chart-cache: {repo}/{chart} {version} {want} -> {dest}")
    return errors


def chart_apps(rendered: pathlib.Path):
    """(where, app name, source, namespace) for each Application with an allowlisted chart source."""
    files = sorted(rendered.glob("*.yaml")) if rendered.is_dir() else [rendered]
    for f in files:
        for doc in yaml.safe_load_all(f.read_text()):
            if not isinstance(doc, dict) or doc.get("kind") != "Application":
                continue
            spec = doc.get("spec") or {}
            src = spec.get("source") or {}
            repo = (src.get("repoURL") or "").rstrip("/")
            if src.get("chart") in CHART_REPOS.get(repo, set()):
                name = doc["metadata"]["name"]
                yield f"{f.name}:{name}", name, src, (spec.get("destination") or {}).get("namespace", "")


def render_chart(tgz: pathlib.Path, release: str, namespace: str, values: dict):
    """helm template of a cached chart. Returns (returncode, stdout or stderr)."""
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as vf:
        yaml.safe_dump(values or {}, vf)
    try:
        r = subprocess.run([HELM, "template", release, str(tgz), "--namespace", namespace, "-f", vf.name],
                           capture_output=True, text=True)
    finally:
        os.unlink(vf.name)
    return r.returncode, r.stdout if r.returncode == 0 else r.stderr


def labels_and_annotations(node):
    if isinstance(node, dict):
        for key in ("labels", "annotations"):
            if isinstance(node.get(key), dict):
                yield from node[key].items()
        for v in node.values():
            yield from labels_and_annotations(v)
    elif isinstance(node, list):
        for v in node:
            yield from labels_and_annotations(v)


def container_args(node):
    if isinstance(node, dict):
        for key in ("containers", "initContainers"):
            for c in node.get(key) or []:
                if isinstance(c, dict):
                    yield from (str(a) for a in (c.get("args") or []) + (c.get("command") or []))
        for v in node.values():
            yield from container_args(v)
    elif isinstance(node, list):
        for v in node:
            yield from container_args(v)


def check_output(where: str, manifests: str, expect: dict, version: str, namespace: str) -> list:
    """H1-H5 on one rendered chart."""
    from list_images import images_in  # lazy: list_images imports this module too
    errors = []
    docs = [d for d in yaml.safe_load_all(manifests) if isinstance(d, dict)]
    fill = {"version": version, "namespace": namespace}
    want_images = {i.format(**fill) for i in expect.get("images", [])}
    for image in sorted(images_in(manifests) - want_images):
        errors.append(f"H1 {where}: image '{image}' is not the chart's default {sorted(want_images)}")
    args = set(container_args(docs))
    for a in expect.get("args", []):
        if a.format(**fill) not in args:
            errors.append(f"H2 {where}: no container has the arg '{a.format(**fill)}'")
    if expect.get("service"):
        name, port = expect["service"]
        ok = any(d.get("kind") == "Service" and (d.get("metadata") or {}).get("name") == name
                 and any(p.get("port") == port for p in (d.get("spec") or {}).get("ports") or [])
                 for d in docs)
        if not ok:
            errors.append(f"H3 {where}: no Service {name} with port {port}")
    for d in docs:
        kind, name = d.get("kind"), (d.get("metadata") or {}).get("name")
        if kind in CLUSTER_SCOPED:
            errors.append(f"H4 {where}: renders cluster-scoped {kind}/{name}")
        elif kind not in NAMESPACED:
            errors.append(f"H4 {where}: renders {kind}/{name}, a kind not in helm_check.NAMESPACED")
    for k, v in labels_and_annotations(docs):
        if k == "sidecar.istio.io/inject" and str(v).lower() == "false":
            errors.append(f"H5 {where}: an object sets sidecar.istio.io/inject: \"false\"")
            break
    return errors


def kubeconform(where: str, manifests: str) -> list:
    r = subprocess.run([KUBECONFORM, "-strict", "-summary", "-"], input=manifests, capture_output=True, text=True)
    return [] if r.returncode == 0 else [f"H0 {where}: kubeconform: {(r.stdout + r.stderr).strip()}"]


def check(rendered: pathlib.Path, cache: pathlib.Path, ci: bool) -> tuple:
    """Return (errors, checked, skipped)."""
    errors, checked, skipped = [], 0, 0
    for where, name, src, namespace in chart_apps(rendered):
        repo, chart, version = src["repoURL"].rstrip("/"), src["chart"], str(src.get("targetRevision"))
        tgz = cache_file(cache, chart, version)
        if not tgz.exists():
            msg = f"{where}: {tgz} missing; run 'make chart-cache'"
            if ci:
                errors.append(f"H0 {msg} (CI=true needs the chart)")
            else:
                print(f"SKIP helm-check: {msg}")
                skipped += 1
            continue
        helm = src.get("helm") or {}
        rc, out = render_chart(tgz, helm.get("releaseName") or name, namespace, helm.get("valuesObject") or {})
        if rc:
            errors.append(f"H0 {where}: helm template fails: {out.strip()}")
            continue
        errors += kubeconform(where, out)
        errors += check_output(where, out, CHART_EXPECT.get((repo, chart), {}), version, namespace)
        checked += 1
    return errors, checked, skipped


def built_scenarios(rendered: pathlib.Path, cache: pathlib.Path) -> set:
    """Names of the rendered files with a chart Application whose chart is in the cache (#381)."""
    return {where.split(":")[0] for where, _, src, _ in chart_apps(rendered)
            if cache_file(cache, src["chart"], str(src.get("targetRevision"))).exists()}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull")
    p.add_argument("--modules", type=pathlib.Path, default=pathlib.Path("charts/keelson/modules"))
    p.add_argument("--out", type=pathlib.Path, default=pathlib.Path(".cache/charts"))
    c = sub.add_parser("check")
    c.add_argument("--rendered", type=pathlib.Path, required=True)
    c.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/charts"))
    c.add_argument("--golden", type=pathlib.Path, default=pathlib.Path("tests/golden"))
    a = ap.parse_args()
    if a.cmd == "pull":
        errors = pull(a.modules, a.out)
        for e in errors:
            print(f"FAIL {e}")
        sys.exit(1 if errors else 0)
    errors, checked, skipped = check(a.rendered, a.cache, os.environ.get("CI") == "true")
    flux_errors, flux_skipped = flux_scenarios(a.rendered, a.golden)
    errors += flux_errors
    scenarios = len(built_scenarios(a.rendered, a.cache))
    if not scenarios and not skipped:
        errors.append(f"{a.rendered}: no scenario with a chart Application was built")
    for e in errors:
        print(f"FAIL {e}")
    report_scenarios("helm_check", scenarios, flux_skipped)
    print(f"helm_check: {checked} chart Application(s) rendered, {skipped} skipped, {len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
