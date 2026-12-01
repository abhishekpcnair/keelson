#!/usr/bin/env python3
"""Machine-check Keelson's hard rules (CLAUDE.md) on rendered chart output, patch files and the git index.

Usage:
  hack/check_rules.py --rendered <file-or-dir> [--patches <dir>] [--repo <dir>] [--templates <dir>]
                      [--modules <dir>] [--allow-repo URL ...]

Checks:
  R1  Every ArgoCD Application source points to an allowed repo. A third-party
      chart source (ADR 0005: any chart source except this chart's own `keelson`
      chart) must be a repo and chart listed in CHART_REPOS. A module file can't
      add one: a new chart needs a change here and a row in ADR 0005 point 4.
  R2  No floating revisions (HEAD, master, main, latest, empty) in Applications.
      A Helm chart source (`chart:` set, e.g. keelson.selfSource) needs an exact
      SemVer version: ArgoCD resolves anything else as a semver constraint, and
      it has no digest form for Helm OCI charts. A third-party chart source
      needs a stable version (X.Y.Z: no -prerelease, no +build, ADR 0005
      point 3). The self-source may be a prerelease (0.1.0-alpha.1).
  R3  Every Application has an argocd.argoproj.io/sync-wave annotation.
  R4  Every patch file and inline kustomize patch starts with purpose/upstream/
      remove-when header lines. A strict JSON patch file can't hold # lines,
      so a *.json file in --patches always fails R4. Use YAML.
  R5  No image references outside the upstream images pulled by Kubeflow.
      Keelson must not set images: a YAML, JSON or JSON6902 patch fails if it
      has an `image` key at any depth or a JSON6902 path ending in /image.
      Same rule as keelson.checkPatchImage in the chart.
      Component-mode output (ADR 0004) and helm.valuesObject may hold no
      `image` key at all. A third-party valuesObject may also hold none of
      THIRD_PARTY_FORBIDDEN (extra containers, pull secrets, pod annotations
      and labels that could drop the Istio sidecar, RBAC, ingress, volumes).
  R6  No tracked symlinks in the git repo given by --repo (a symlinked .cache
      once leaked a local path). Skipped with a note if git is not installed;
      fails if --repo is not a git repository.
  K1  The opt-in Kind image cache (#251, KIND_CACHE=1) stays dev only. Its
      names (KIND_CACHE_TOKENS) may appear only in KIND_CACHE_ALLOWED files of
      the git index given by --repo (its own hack/ files, listed one by one
      because CI runs other hack/ scripts; the Makefile, its dev docs and the
      changelog), never in --rendered output. So the chart, modules, golden
      tests and CI workflows can't turn it on, and a CI proof run never uses it.
  T1  In --templates *.tpl, a `keelson.<name>:` doc comment comes directly
      before its own `define "keelson.<name>"` (CLAUDE.md lesson, #80).
  M1  Every --modules *.yaml file has `stability` set to the string
      `experimental` or `ga` (#190). Fails on a missing field, any other value
      (`GA`, `beta`, `true`, empty, a list) and a folder with no *.yaml file.
      The engine never reads the field. hack/gen_values_ref.py calls the same
      check before it writes the module stability table.
Exit code 1 if any rule fails.
"""
import argparse
import pathlib
import re
import subprocess
import sys

import yaml

FLOATING = {"", "head", "master", "main", "latest"}
# kubeflow/manifests, and this chart's own OCI repo (release.yaml) for component Applications.
DEFAULT_ALLOWED = ["https://github.com/kubeflow/manifests", "ghcr.io/abhishekpcnair/charts"]
# Third-party Helm chart sources (ADR 0005 point 4): repo -> chart names. Each repo is also allowed by R1.
CHART_REPOS = {"ghcr.io/mlflow/charts": {"mlflow"}}
# The chart name of this chart's own source (keelson.selfSource). Any other chart is third-party.
SELF_CHART = "keelson"
# valuesObject keys a third-party chart source may not set, at any depth (#161, advisor amendment 7).
THIRD_PARTY_FORBIDDEN = {
    "extraContainers", "extraInitContainers", "imagePullSecrets",
    "podAnnotations", "podLabels", "cluster_rbac", "namespace_rbac", "ingress", "extraVolumes",
}
STABLE_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
EXACT_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
HEADER_KEYS = ("# purpose:", "# upstream:", "# remove-when:")
# Raw-text check. Same regex as keelson.checkPatchImage in _engine.tpl.
IMAGE_RE = re.compile(r"""(^|[^A-Za-z0-9_])["']?image["']?\s*:|/image($|[^A-Za-z0-9_])""", re.M)
# K1 (#251): the names of the dev-only Kind image cache, and the only tracked files that may hold them.
KIND_CACHE_TOKENS = ("KIND_CACHE", "keelson-cache-", "keelson-kind-cache", "io.keelson.kind-cache")
# Explicit hack/ files, not the directory: CI runs other hack/ scripts, which must never turn it on.
# hack/kind-up.sh is the one CI-called script here; it only acts on KIND_CACHE=1, which CI never sets.
KIND_CACHE_ALLOWED_DIRS = ("changes/",)
KIND_CACHE_ALLOWED_FILES = (
    "Makefile", "tests/e2e/README.md", "CHANGELOG.md",
    "hack/lib/kind_cache.sh", "hack/kind-up.sh", "hack/kind-cache-down.sh", "hack/kind-cache-status.sh",
    "hack/kind_cache.py", "hack/kind_cache_registries.txt", "hack/test_kind_cache.sh", "hack/test_kind_cache.py",
    "hack/check_rules.py", "hack/test_check_rules.py",
)
# Module stability levels (M1, #190). The roadmap graduation rule moves a module to `ga`.
STABILITY = ("experimental", "ga")


def load_docs(path: pathlib.Path):
    files = sorted(path.rglob("*.yaml")) if path.is_dir() else [path]
    for f in files:
        for doc in yaml.safe_load_all(f.read_text()):
            if isinstance(doc, dict):
                yield f, doc


def walk(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v)


def dicts(obj):
    """Every dict in obj, at any depth (including obj itself)."""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from dicts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from dicts(v)


def patch_sets_image(text: str) -> bool:
    """True if a YAML, JSON or JSON6902 patch sets or changes an image."""
    # Like keelson.checkPatchImage: always check the raw text, then the parsed structure.
    if IMAGE_RE.search(text):
        return True
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return False
    for d in (d for doc in docs for d in dicts(doc)):
        if "image" in d:
            return True
        if "op" in d and str(d.get("path", "")).rstrip("/").endswith("/image"):
            return True
    return False


def check_app(f, app, allowed, errors):
    name = app.get("metadata", {}).get("name", "<unnamed>")
    where = f"{f}:{name}"
    ann = app.get("metadata", {}).get("annotations") or {}
    if "argocd.argoproj.io/sync-wave" not in ann:
        errors.append(f"R3 {where}: missing sync-wave annotation")
    spec = app.get("spec", {})
    sources = spec.get("sources") or ([spec["source"]] if "source" in spec else [])
    if not sources:
        errors.append(f"R1 {where}: no source")
    for s in sources:
        repo = (s.get("repoURL") or "").rstrip("/")
        if not any(repo == a.rstrip("/") for a in allowed):
            errors.append(f"R1 {where}: repo not allowed: {repo or '<empty>'}")
        rev = str(s.get("targetRevision", "")).strip()
        if rev.lower() in FLOATING:
            errors.append(f"R2 {where}: floating targetRevision '{rev}'")
        elif s.get("chart") and not EXACT_SEMVER.match(rev):
            errors.append(f"R2 {where}: chart targetRevision '{rev}' is not an exact SemVer version")
        if s.get("chart") and (repo.startswith("oci://") or "path" in s):
            errors.append(f"R1 {where}: chart source must be Helm OCI form (no oci:// scheme, no path)")
        values = (s.get("helm") or {}).get("valuesObject") or {}
        if any(k == "image" for k, _ in walk(values)):
            errors.append(f"R5 {where}: helm.valuesObject sets an image")
        if s.get("chart") and (s["chart"] != SELF_CHART or repo in CHART_REPOS):
            check_third_party_chart(where, repo, s["chart"], rev, values, errors)
        for i, p in enumerate((s.get("kustomize") or {}).get("patches") or []):
            check_header(f"{where}:patches[{i}]", str((p or {}).get("patch", "")), errors)
        for k, v in walk(s.get("kustomize", {})):
            if k == "patch" and isinstance(v, str) and patch_sets_image(v):
                errors.append(f"R5 {where}: inline patch sets an image")
            if k == "images":
                errors.append(f"R5 {where}: kustomize.images override is not allowed")


def check_third_party_chart(where, repo, chart, rev, values, errors):
    """R1, R2 and R5 for a chart source that is not this chart's own (ADR 0005)."""
    if chart not in CHART_REPOS.get(repo, set()):
        errors.append(f"R1 {where}: chart {repo}/{chart} is not in CHART_REPOS (ADR 0005 point 4)")
    if not STABLE_SEMVER.match(rev):
        errors.append(f"R2 {where}: third-party chart targetRevision '{rev}' is not a stable X.Y.Z version")
    for k in sorted({k for k, _ in walk(values) if k in THIRD_PARTY_FORBIDDEN}):
        errors.append(f"R5 {where}: helm.valuesObject sets '{k}' (not allowed for a third-party chart)")


def check_resource(f, doc, errors):
    """R5 for non-Application output, i.e. component mode: Keelson renders no workloads."""
    if any(k == "image" for k, _ in walk(doc)):
        meta = doc.get("metadata") or {}
        errors.append(f"R5 {f}:{doc.get('kind')}/{meta.get('name', '<unnamed>')}: Keelson-owned resource sets an image")


def check_header(where, text, errors):
    head = text.splitlines()[:6]
    for key in HEADER_KEYS:
        if not any(line.strip().lower().startswith(key) for line in head):
            errors.append(f"R4 {where}: missing header line '{key}'")


def check_patches(pdir: pathlib.Path, errors):
    for f in sorted([*pdir.rglob("*.yaml"), *pdir.rglob("*.json")]):
        text = f.read_text()
        check_header(f, text, errors)
        if patch_sets_image(text):
            errors.append(f"R5 {f}: patch sets an image")


def check_symlinks(repo: pathlib.Path, errors):
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-s", "-z"],
            capture_output=True, text=True, check=True,
        ).stdout
    except FileNotFoundError:
        print("NOTE R6 skipped: git is not installed")
        return
    except OSError as e:
        errors.append(f"R6 {repo}: git cannot run: {e}")
        return
    except subprocess.CalledProcessError as e:
        errors.append(f"R6 {repo}: git ls-files failed: {(e.stderr or '').strip()}")
        return
    for entry in filter(None, out.split("\0")):
        meta, _, path = entry.partition("\t")
        if meta.split()[0] == "120000":
            errors.append(f"R6 {path}: tracked symlink")


def kind_cache_token(text: str):
    """The first K1 token in text, or None."""
    return next((t for t in KIND_CACHE_TOKENS if t in text), None)


def kind_cache_allowed(path: str) -> bool:
    return path in KIND_CACHE_ALLOWED_FILES or path.startswith(KIND_CACHE_ALLOWED_DIRS)


def check_kind_cache_repo(repo: pathlib.Path, errors):
    """K1 on the tracked files of repo. Return the number of files read."""
    try:
        out = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"],
                             capture_output=True, text=True, check=True).stdout
    except FileNotFoundError:
        print("NOTE K1 skipped: git is not installed")
        return 0
    except (OSError, subprocess.CalledProcessError) as e:
        errors.append(f"K1 {repo}: git ls-files failed: {e}")
        return 0
    n = 0
    for path in filter(None, out.split("\0")):
        f = repo / path
        if kind_cache_allowed(path) or f.is_symlink() or not f.is_file():
            continue
        try:
            text = f.read_text()
        except (UnicodeDecodeError, OSError):
            continue  # binary files hold no settings
        n += 1
        tok = kind_cache_token(text)
        if tok:
            errors.append(f"K1 {path} mentions '{tok}'; the Kind image cache is dev only (KIND_CACHE_ALLOWED_FILES in hack/check_rules.py, #251)")
    return n


def check_kind_cache_rendered(path: pathlib.Path, errors):
    """K1 on rendered output: no file may mention the Kind image cache."""
    for f in (sorted(path.rglob("*.yaml")) if path.is_dir() else [path]):
        tok = kind_cache_token(f.read_text())
        if tok:
            errors.append(f"K1 {f}: rendered output mentions '{tok}'; the Kind image cache is dev only (#251)")


DOC_RE = re.compile(r"^\s*(keelson\.[A-Za-z0-9_.]+):")


def check_templates(tdir: pathlib.Path, errors):
    """Check T1 in tdir/*.tpl. Return (doc comments checked, files read)."""
    if not tdir.is_dir():
        errors.append(f"T1 {tdir}: not a directory")
        return 0, 0
    files = sorted(tdir.glob("*.tpl"))
    if not files:
        errors.append(f"T1 {tdir}: no *.tpl files")
        return 0, 0
    checked = 0
    for f in files:
        lines = f.read_text().splitlines()
        i = 0
        while i < len(lines):
            m = re.match(r"^\s*\{\{-?\s*/\*(.*)$", lines[i])
            if not m:
                i += 1
                continue
            start, end = i, i
            while "*/" not in lines[end] and end + 1 < len(lines):
                end += 1
            # The doc text is the rest of the opening line, or the next line.
            first = m.group(1) if m.group(1).strip() else (lines[start + 1] if start + 1 < len(lines) else "")
            doc = DOC_RE.match(first.split("*/")[0])
            i = end + 1
            if not doc:
                continue
            name = doc.group(1)
            checked += 1
            nxt = next((j for j in range(end + 1, len(lines)) if lines[j].strip()), None)
            want = re.compile(r'^\s*\{\{-?\s*define\s+"' + re.escape(name) + r'"\s*-?\}\}')
            if nxt is None or not want.match(lines[nxt]):
                errors.append(f"T1 {f}:{start + 1}: doc comment for {name} is not directly above its define")
    return checked, len(files)


def check_modules(mdir: pathlib.Path, errors, root: pathlib.Path = None):
    """Check M1 in mdir/*.yaml. Return [(file, parsed module)] for every file that parses.

    Error paths are relative to root when root is given (for hack/gen_values_ref.py).
    """
    if not mdir.is_dir():
        errors.append(f"M1 {mdir}: not a directory")
        return []
    files = sorted(mdir.glob("*.yaml"))
    if not files:
        errors.append(f"M1 {mdir}: no module files (*.yaml)")
        return []
    out = []
    for f in files:
        where = f.relative_to(root) if root else f
        try:
            doc = yaml.safe_load(f.read_text())
        except yaml.YAMLError as e:
            errors.append(f"M1 {where}: not valid YAML: {e}")
            continue
        if not isinstance(doc, dict):
            errors.append(f"M1 {where}: not a YAML mapping")
            continue
        out.append((f, doc))
        if "stability" not in doc:
            errors.append(f"M1 {where}: missing stability")
        elif not isinstance(doc["stability"], str) or doc["stability"] not in STABILITY:
            errors.append(f"M1 {where}: stability must be one of {', '.join(STABILITY)}, got {doc['stability']!r}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rendered", type=pathlib.Path)
    ap.add_argument("--patches", type=pathlib.Path)
    ap.add_argument("--repo", type=pathlib.Path)
    ap.add_argument("--templates", type=pathlib.Path)
    ap.add_argument("--modules", type=pathlib.Path)
    ap.add_argument("--allow-repo", action="append", default=[])
    a = ap.parse_args()
    allowed = DEFAULT_ALLOWED + sorted(CHART_REPOS) + a.allow_repo
    errors, apps = [], 0
    if a.rendered and a.rendered.exists():
        check_kind_cache_rendered(a.rendered, errors)
        for f, doc in load_docs(a.rendered):
            if doc.get("kind") == "Application" and str(doc.get("apiVersion", "")).startswith("argoproj.io/"):
                apps += 1
                check_app(f, doc, allowed, errors)
            else:
                check_resource(f, doc, errors)
    if a.patches and a.patches.exists():
        check_patches(a.patches, errors)
    if a.repo:
        check_symlinks(a.repo, errors)
        print(f"check_rules: K1 checked {check_kind_cache_repo(a.repo, errors)} tracked file(s)")
    if a.templates:
        n, m = check_templates(a.templates, errors)
        if m:  # no summary when the folder is bad: the T1 error says why
            print(f"check_rules: T1 checked {n} doc comment(s) in {m} file(s)")
    if a.modules:
        mods = check_modules(a.modules, errors)
        if mods:
            print(f"check_rules: M1 checked {len(mods)} module file(s)")
    for e in errors:
        print(f"FAIL {e}")
    print(f"check_rules: {apps} Applications checked, {len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
