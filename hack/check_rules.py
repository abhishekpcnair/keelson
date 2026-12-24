#!/usr/bin/env python3
"""Machine-check Keelson's hard rules (CLAUDE.md) on rendered chart output, patch files and the git index.

Usage:
  hack/check_rules.py --rendered <file-or-dir> [--patches <dir>] [--repo <dir>] [--templates <dir>]
                      [--modules <dir>] [--ledger docs/verification.md] [--workflows <dir>] [--allow-repo URL ...]

Checks:
  R0  Every rendered document is read (hack/rendered_modules.py, #380). A kind
      of a GitOps engine API group (argoproj.io, toolkit.fluxcd.io) that the
      reader has no handler for fails, with the file and the kind. Each
      rendered file <name>.yaml is the scenario --scenarios/<name>: a parent
      scenario must yield at least one delivery object labelled
      `app.kubernetes.io/part-of: keelson` with `keelson.io/module`, and a
      scenario whose values.yaml sets `component:` (ADR 0004) must yield none.
      A file with no scenario is read as a parent.
  R1  Every ArgoCD Application source points to an allowed repo: the upstream
      repo under either name (UPSTREAM_REPOS: kubeflow/manifests or its new name,
      kubeflow/community-distribution, #201), this chart's own OCI repo, a
      CHART_REPOS repo or an --allow-repo URL. Exact match only. A third-party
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
      One narrow exception (#223): a patch matching a R5_PINNED_CONFIG row exactly
      (UPSTREAM_REPOS source, row path and target, one JSON6902 `replace` whose JSON
      value is the row's, with an exact vX.Y.Z tag). R4 still runs on it. A new row needs
      its own issue and an Advisor approval (ADR 0007 amendment 2).
  R6  No tracked symlinks in the git repo given by --repo (a symlinked .cache
      once leaked a local path). Skipped with a note if git is not installed;
      fails if --repo is not a git repository.
  K1  The opt-in Kind image cache (#251, KIND_CACHE=1) stays dev only. Its
      names (KIND_CACHE_TOKENS) may appear only in KIND_CACHE_ALLOWED files of
      the git index given by --repo (its own hack/ files, listed one by one
      because CI runs other hack/ scripts; the Makefile, its dev docs and the
      changelog), never in --rendered output. Chart.yaml's generated
      `artifacthub.io/changes` annotation (#204) is a copy of the changelog
      and is not read; the rest of Chart.yaml is. So the chart, modules, golden
      tests and CI workflows can't turn it on, and a CI proof run never uses it.
  T1  In --templates *.tpl, a `keelson.<name>:` doc comment comes directly
      before its own `define "keelson.<name>"` (CLAUDE.md lesson, #80).
  M1  Every --modules *.yaml file has `stability` set to the string
      `experimental` or `ga` (#190). Fails on a missing field, any other value
      (`GA`, `beta`, `true`, empty, a list) and a folder with no *.yaml file.
      The engine renders it as the Stability row of the Application's spec.info
      (#214). hack/gen_values_ref.py calls the same check before it writes the
      module stability table.
  M2  Every --modules *.yaml file has `docs`: a repo-relative path under docs/
      ending in .md (no `..`), which the engine links as the Docs row of the
      Application's spec.info (#214). With --repo, the file must exist.
  V1  With --ledger (needs --repo): every Markdown file in git (tracked, or new and not ignored) that says
      "not yet verified" is named, as a `path`, in the Docs column of a row of
      the verification ledger (docs/verification.md, #194). The ledger itself,
      docs/decisions/, CHANGELOG.md and changes/ are not checked: they record
      the rule, not a feature. V1 only checks that some row names the page, not
      which note belongs to which row: each row must name every page that holds
      a note for it.
  V2  Every ledger row has as many cells as its header and a known Status. A
      `verified` row links its run; a `failing` row links its issue (`#NNN` or
      a link) in the Last green run cell.
  W1  Every `uses:` in --workflows *.yaml/*.yml pins a full 40-character commit
      SHA (hard rule 3, #197), with the tag as a `# vX.Y.Z` comment on the same
      line for Dependabot. Block and flow (`{ uses: ... }`) mappings are both
      checked. Local `./` actions and local reusable workflows are exempt; a
      `docker://` image needs an `@sha256:` digest. One named exemption (#243):
      the two SLSA provenance generators,
      slsa-framework/slsa-github-generator/.github/workflows/generator_generic_slsa3.yml
      and generator_container_slsa3.yml, pass at an exact `@vX.Y.Z` tag and
      nothing else. The upstream README says they "MUST be referenced by tag",
      because slsa-verifier checks that tag in the builder ID; a SHA or a short
      tag fails verification. Nothing else from that repo, and nothing from any
      other repo, passes by tag. A tag can move, so release.yaml checks that the
      tag still points at the expected commit before it pushes anything. That
      check detects a moved tag; it cannot prevent GitHub from running it.
  U1  With --repo: a comment that names the pinned upstream tag
      (upstream.manifestsRef in charts/keelson/values.yaml) carries the marker
      `upstream-fact:` on the same line (#285), so `git grep upstream-fact:`
      lists every upstream fact that /upstream-bump must re-check. Scope: git
      files under charts/keelson/templates, modules and restated, hack/ (not
      the hack/test_* unit tests, whose tags are fixture data) and tests/e2e/,
      except Markdown. A comment is text after `#`, inside a `{{/* */}}`
      block, or inside a triple-quoted Python string. Code that only uses the
      tag as a value is not checked, and neither are comments in other
      languages embedded in YAML (Lua `--` in hack/argocd/). U1 does not see a
      fact left at the old tag after a bump; the /upstream-bump step does.
Exit code 1 if any rule fails.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rendered_modules as rm  # noqa: E402

FLOATING = {"", "head", "master", "main", "latest"}
# The upstream repo under both names: kubeflow/community-distribution is kubeflow/manifests renamed (#201).
# Exact match only (after rstrip("/")): no .git suffix, no other case. hack/upstream_watch.py reads this list.
UPSTREAM_REPOS = ("https://github.com/kubeflow/manifests", "https://github.com/kubeflow/community-distribution")
# The upstream repo, and this chart's own OCI repo (release.yaml) for component Applications.
DEFAULT_ALLOWED = [*UPSTREAM_REPOS, "ghcr.io/abhishekpcnair/charts"]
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
# R5 exception (#223): (source path, target kind, target name, JSON6902 path) -> the JSON value
# without its tag key, and the path of that key. The tag must match PINNED_TAG; nothing else may differ.
R5_PINNED_CONFIG = {
    ("applications/kserve/kserve", "ConfigMap", "inferenceservice-config", "/data/explainers"):
        ({"art": {"image": "kserve/art-explainer"}}, ("art", "defaultImageVersion")),
}
PINNED_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")  # fullmatch: no -rc, no digest, no newline, never latest
# Module stability levels (M1, #190). The roadmap graduation rule moves a module to `ga`.
STABILITY = ("experimental", "ga")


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


def _unique_pairs(pairs):
    if len({k for k, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def pinned_config_exempt(source, entry) -> bool:
    """True if a {patch, target} entry matches a R5_PINNED_CONFIG row exactly (#223). Fails closed."""
    target, text = (entry or {}).get("target"), (entry or {}).get("patch")
    if set(entry or {}) != {"patch", "target"} or not isinstance(target, dict) or not isinstance(text, str) \
            or (source.get("repoURL") or "").rstrip("/") not in UPSTREAM_REPOS \
            or set(target) - {"group", "version", "kind", "name"} or target.get("group", "") \
            or target.get("version", "v1") != "v1" or len(IMAGE_RE.findall(text)) != 1:
        return False
    try:
        (op,) = yaml.safe_load(text)
        row = R5_PINNED_CONFIG.get((source.get("path"), target.get("kind"), target.get("name"), op["path"]))
        value = json.loads(op["value"], object_pairs_hook=_unique_pairs)
        node = value
        for k in row[1][:-1]:
            node = node[k]
        tag = node.pop(row[1][-1])
    except (yaml.YAMLError, ValueError, TypeError, KeyError, AttributeError):
        return False
    return set(op) == {"op", "path", "value"} and op["op"] == "replace" and value == row[0] \
        and isinstance(tag, str) and bool(PINNED_TAG.fullmatch(tag))


def check_app(f, app, allowed, errors):
    """R1 to R5 on one ArgoCD Application document."""
    check_module(rm.argocd_application(f, app), allowed, errors)


def check_module(mod, allowed, errors):
    """R1 to R5 on one module record (hack/rendered_modules.py)."""
    where = f"{mod.file}:{mod.name}"
    if mod.order is None:
        errors.append(f"R3 {where}: missing sync-wave annotation")
    if not mod.sources:
        errors.append(f"R1 {where}: no source")
    for s in mod.sources:
        repo, rev, values = s.repo, s.revision, s.values
        if not any(repo == a.rstrip("/") for a in allowed):
            errors.append(f"R1 {where}: repo not allowed: {repo or '<empty>'}")
        if rev.lower() in FLOATING:
            errors.append(f"R2 {where}: floating targetRevision '{rev}'")
        elif s.chart and not EXACT_SEMVER.match(rev):
            errors.append(f"R2 {where}: chart targetRevision '{rev}' is not an exact SemVer version")
        if s.chart and (repo.startswith("oci://") or "path" in s.raw):
            errors.append(f"R1 {where}: chart source must be Helm OCI form (no oci:// scheme, no path)")
        if any(k == "image" for k, _ in walk(values)):
            errors.append(f"R5 {where}: helm.valuesObject sets an image")
        if s.chart and (s.chart != SELF_CHART or repo in CHART_REPOS):
            check_third_party_chart(where, repo, s.chart, rev, values, errors)
        kz = s.raw.get("kustomize") or {}
        for i, p in enumerate(s.patches):
            check_header(f"{where}:patches[{i}]", str((p or {}).get("patch", "")), errors)
        # R5 skips only the patches that match a R5_PINNED_CONFIG row (#223). R4 ran on them above.
        if s.patches:
            kz = {**kz, "patches": [p for p in s.patches if not pinned_config_exempt(s.raw, p)]}
        for k, v in walk(kz):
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


# K1 (#204): Chart.yaml's generated changelog copy, read as data and never acted on.
CHANGELOG_COPY = ("charts/keelson/Chart.yaml", "artifacthub.io/changes")


def without_changelog_copy(path: str, text: str) -> str:
    """Chart.yaml without the lines of its artifacthub.io/changes annotation (a copy of CHANGELOG.md).

    Only those lines go: every other line, comments included, is still checked.
    """
    if path != CHANGELOG_COPY[0]:
        return text
    out, indent = [], None
    for line in text.splitlines(keepends=True):
        if indent is not None:
            if not line.strip() or len(line) - len(line.lstrip(" ")) > indent:
                continue
            indent = None
        m = re.match(r"^( *)" + re.escape(CHANGELOG_COPY[1]) + r":", line)
        if m:
            indent = len(m.group(1))
            continue
        out.append(line)
    return "".join(out)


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
        tok = kind_cache_token(without_changelog_copy(path, text))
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


def check_module_docs(mods, errors, repo: pathlib.Path = None, root: pathlib.Path = None):
    """Check M2 on [(file, parsed module)] from check_modules. With repo, the page must exist there."""
    for f, doc in mods:
        where = f.relative_to(root) if root else f
        if "docs" not in doc:
            errors.append(f"M2 {where}: missing docs")
            continue
        page = doc["docs"]
        parts = pathlib.PurePosixPath(page).parts if isinstance(page, str) else ()
        if len(parts) < 2 or parts[0] != "docs" or ".." in parts or not page.endswith(".md"):
            errors.append(f"M2 {where}: docs must be a repo-relative path under docs/ ending in .md, got {page!r}")
        elif repo and not (repo / page).is_file():
            errors.append(f"M2 {where}: docs file not found: {page}")


NOTE_RE = re.compile(r"not\s+yet\s+verified", re.I)
LEDGER_SKIP = ("docs/decisions/", "changes/", "CHANGELOG.md")
STATUSES = {"verified", "pending-owner-run", "failing"}
PATH_RE = re.compile(r"`([^`\s]+\.md)`")
ISSUE_RE = re.compile(r"#\d+|\]\(")
BAD_CELLS = "\0cells"


def cells(line: str):
    """Cells of a Markdown table row. An escaped pipe (\\|) does not split."""
    line = line.strip()
    line = line[1:] if line.startswith("|") else line
    line = line[:-1] if line.endswith("|") and not line.endswith("\\|") else line
    return [c.strip() for c in re.split(r"(?<!\\)\|", line)]


def ledger_rows(text: str):
    """Rows of every Markdown table whose header has Docs and Status columns, as {header: cell}."""
    rows, header = [], None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            header = None
            continue
        c = cells(line)
        if header is None:
            header = c if {"Docs", "Status"} <= set(c) else []
        elif header and not all(re.fullmatch(r":?-+:?", x) for x in c):
            row = dict(zip(header, c))
            if len(c) != len(header):
                row[BAD_CELLS] = f"{len(c)} cells, header has {len(header)}"
            rows.append(row)
    return rows


def tracked_markdown(repo: pathlib.Path, errors):
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.md"],
            capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        errors.append(f"V1 {repo}: git ls-files failed: {e}")
        return []
    return sorted(filter(None, out.split("\0")))


def check_ledger(repo: pathlib.Path, ledger: str, md_files, errors):
    """Check V1 and V2. md_files are paths relative to repo. Return (notes found, ledger rows)."""
    path = repo / ledger
    if not path.is_file():
        errors.append(f"V1 {ledger}: ledger not found")
        return 0, 0
    rows = ledger_rows(path.read_text())
    if not rows:
        errors.append(f"V1 {ledger}: no ledger rows (a table with Docs and Status columns)")
    named = {p for r in rows for p in PATH_RE.findall(r.get("Docs", ""))}
    for r in rows:
        status = r.get("Status", "").strip("`* ")
        what = r.get("Feature") or "<row>"
        if BAD_CELLS in r:
            errors.append(f"V2 {ledger}: '{what}': {r[BAD_CELLS]} (escape a | inside a cell as \\|)")
        if status not in STATUSES:
            errors.append(f"V2 {ledger}: '{what}': status '{status}' is not one of {sorted(STATUSES)}")
        elif status == "verified" and "](" not in r.get("Last green run", ""):
            errors.append(f"V2 {ledger}: '{what}': a verified row needs a link to its run")
        elif status == "failing" and not ISSUE_RE.search(r.get("Last green run", "")):
            errors.append(f"V2 {ledger}: '{what}': a failing row needs its issue (#NNN or a link) in Last green run")
    notes = 0
    for rel in md_files:
        if rel == ledger or rel.startswith(LEDGER_SKIP):
            continue
        f = repo / rel
        if not f.is_file() or not NOTE_RE.search(f.read_text(errors="replace")):
            continue
        notes += 1
        if rel not in named:
            errors.append(f"V1 {rel}: says 'not yet verified' but no row of {ledger} names it in the Docs column")
    return notes, len(rows)


# Block style (`uses: x` or `- uses: x`) and flow style (`{ uses: x }`, `{ a: b, uses: x }`).
USES_RE = re.compile(r"""(?:^\s*(?:-\s+)?|[{,]\s*)uses:\s*["']?([^"'\s#,}]*)""")
PINNED_ACTION = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
PINNED_DOCKER = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")
TAG_COMMENT = re.compile(r"#\s*v?\d")
# The W1 exemption for the SLSA generators (#243): the whole uses: value, an exact vX.Y.Z tag.
# Only in release.yaml, because its tag check reads only that file.
SLSA_GENERATOR = re.compile(
    r"slsa-framework/slsa-github-generator/\.github/workflows/"
    r"generator_(?:generic|container)_slsa3\.yml@v[0-9]+\.[0-9]+\.[0-9]+")


def check_workflows(wdir: pathlib.Path, errors):
    """Check W1 in wdir/*.yaml and *.yml. Return the number of uses: keys checked."""
    if not wdir.is_dir():
        errors.append(f"W1 {wdir}: not a directory")
        return 0
    checked = 0
    for f in sorted([*wdir.glob("*.yaml"), *wdir.glob("*.yml")]):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for m in USES_RE.finditer(line):
                checked += 1
                ref = m.group(1)
                slsa = f.name == "release.yaml" and SLSA_GENERATOR.fullmatch(ref)
                if ref.startswith("./") or PINNED_DOCKER.match(ref) or slsa:
                    continue
                if not PINNED_ACTION.match(ref):
                    errors.append(f"W1 {f}:{n}: '{ref}' is not pinned to a full commit SHA (or docker digest)")
                elif not TAG_COMMENT.search(line, m.end()):
                    errors.append(f"W1 {f}:{n}: '{ref}' has no `# vX.Y.Z` tag comment for Dependabot")
    return checked


FACT_MARKER = "upstream-fact:"
FACT_DIRS = ("charts/keelson/templates/", "charts/keelson/modules/", "charts/keelson/restated/", "hack/", "tests/e2e/")


def pinned_tag(repo: pathlib.Path) -> str:
    return str(yaml.safe_load((repo / "charts/keelson/values.yaml").read_text())["upstream"]["manifestsRef"])


def unmarked_facts(path: str, text: str, tag: str):
    """U1: line numbers of comments in text that name tag without FACT_MARKER (#285)."""
    python = path.endswith(".py") or text.startswith("#!/usr/bin/env python")
    out, in_tpl, quote = [], False, None
    for i, line in enumerate(text.splitlines(), 1):
        starts_tpl = "{{/*" in line or "{{- /*" in line
        comment = in_tpl or starts_tpl
        if python:
            code = line if quote else re.split(r"(?:^|\s)#", line, maxsplit=1)[0]  # a # comment opens no string
            for q in ('"""', "'''"):
                if quote in (None, q) and q in code:
                    comment = True  # a string that opens, closes or sits on this line
                    if code.count(q) % 2:
                        quote = None if quote else q
            comment = comment or quote is not None
        if starts_tpl and "*/" not in line.split("/*", 1)[1]:
            in_tpl = True
        if in_tpl and "*/" in line and not starts_tpl:
            in_tpl = False
        at = line.find(tag)
        if at < 0 or FACT_MARKER in line:
            continue
        if comment or re.search(r"(?:^|\s)#", line[:at]):  # not ${#arr[@]} or a URL fragment
            out.append(i)
    return out


def check_upstream_facts(repo: pathlib.Path, errors):
    """U1. Returns the number of files read."""
    tag = pinned_tag(repo)
    try:
        files = subprocess.run(["git", "-C", str(repo), "ls-files", "--", *FACT_DIRS],
                               capture_output=True, text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError) as e:
        errors.append(f"U1 {repo}: git ls-files failed: {e}")
        return 0
    n = 0
    for f in files:
        if f.endswith(".md") or f.startswith("hack/test_"):
            continue
        try:
            text = (repo / f).read_text()
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        n += 1
        for line in unmarked_facts(f, text, tag):
            errors.append(f"U1 {f}:{line}: comment names upstream {tag} without '{FACT_MARKER}'")
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rendered", type=pathlib.Path)
    ap.add_argument("--patches", type=pathlib.Path)
    ap.add_argument("--repo", type=pathlib.Path)
    ap.add_argument("--templates", type=pathlib.Path)
    ap.add_argument("--modules", type=pathlib.Path)
    ap.add_argument("--ledger", help="verification ledger, relative to --repo (V1, V2)")
    ap.add_argument("--workflows", type=pathlib.Path)
    ap.add_argument("--allow-repo", action="append", default=[])
    ap.add_argument("--scenarios", type=pathlib.Path,
                    help="golden scenarios, for R0's count rule (default: tests/golden under --repo)")
    a = ap.parse_args()
    allowed = DEFAULT_ALLOWED + sorted(CHART_REPOS) + a.allow_repo
    errors, apps = [], 0
    if a.rendered and a.rendered.exists():
        check_kind_cache_rendered(a.rendered, errors)
        render = rm.read(a.rendered)
        scenarios = a.scenarios or (a.repo / "tests/golden" if a.repo else None)
        errors += [f"R0 {e}" for e in render.errors + rm.count_errors(render, scenarios)]
        apps = len(render.modules)
        for mod in render.modules:
            check_module(mod, allowed, errors)
        for f, doc in render.resources:
            check_resource(f, doc, errors)
        print(f"check_rules: R0 read {apps} module(s) from {len(render.files)} rendered file(s)")
    if a.patches and a.patches.exists():
        check_patches(a.patches, errors)
    if a.repo:
        check_symlinks(a.repo, errors)
        print(f"check_rules: K1 checked {check_kind_cache_repo(a.repo, errors)} tracked file(s)")
        print(f"check_rules: U1 checked {check_upstream_facts(a.repo, errors)} file(s) for upstream facts")
    if a.templates:
        n, m = check_templates(a.templates, errors)
        if m:  # no summary when the folder is bad: the T1 error says why
            print(f"check_rules: T1 checked {n} doc comment(s) in {m} file(s)")
    if a.modules:
        mods = check_modules(a.modules, errors)
        check_module_docs(mods, errors, repo=a.repo)
        if mods:
            print(f"check_rules: M1 and M2 checked {len(mods)} module file(s)")
    if a.ledger:
        if not a.repo:
            ap.error("--ledger needs --repo")
        n, m = check_ledger(a.repo, a.ledger, tracked_markdown(a.repo, errors), errors)
        print(f"check_rules: V1 found {n} page(s) with a 'not yet verified' note; {m} ledger row(s)")
    if a.workflows:
        print(f"check_rules: W1 checked {check_workflows(a.workflows, errors)} uses: line(s)")
    for e in errors:
        print(f"FAIL {e}")
    print(f"check_rules: {apps} Applications checked, {len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
