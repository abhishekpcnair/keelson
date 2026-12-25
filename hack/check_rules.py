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
      A file with no scenario is read as a parent. --rendered with no *.yaml
      file fails: the rule checks did not run. Run `make golden-check` first.
  R1 to R5 run on every module record, ArgoCD or Flux (#386). For Flux, the
      repo and revision are those of the GitRepository or OCIRepository that the
      object names, and the patches are `spec.patches` (Kustomization) and
      `spec.postRenderers[].kustomize.patches` (HelmRelease).
  R1  Every ArgoCD Application source points to an allowed repo: the upstream
      repo under either name (UPSTREAM_REPOS: kubeflow/manifests or its new name,
      kubeflow/community-distribution, #201), this chart's own OCI repo, a
      CHART_REPOS repo or an --allow-repo URL. Exact match only. A third-party
      chart source (ADR 0005: any chart source except this chart's own `keelson`
      chart) must be a repo and chart listed in CHART_REPOS. A module file can't
      add one: a new chart needs a change here and a row in ADR 0005 point 4.
      The URL of a Flux source that no object names is checked too (#400).
  R2  No floating revisions (HEAD, master, main, latest, empty) in Applications.
      A Helm chart source (`chart:` set, e.g. keelson.selfSource) needs an exact
      SemVer version: ArgoCD resolves anything else as a semver constraint, and
      it has no digest form for Helm OCI charts. A third-party chart source
      needs a stable version (X.Y.Z: no -prerelease, no +build, ADR 0005
      point 3). The self-source may be a prerelease (0.1.0-alpha.1).
  R3  Every Application has an argocd.argoproj.io/sync-wave annotation. Flux has
      no waves: a Flux object passes R3 when its file passes F4.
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
      Flux: `spec.values` is read like valuesObject, `valuesFrom` fails (it
      can't be read), and `images` fails on a Kustomization or a post-renderer.
  R7  No rendered document is a Secret, in either engine or in component mode
      (hard rule 6, #445). Values only name a Secret that already exists.
  F1  Flux Kustomization (ADR 0012 points 1 and 3): `deletionPolicy: Orphan`,
      `prune: true`, `wait: true`, `retryInterval` and `timeout` set, no
      `postBuild`, and `force` absent or false.
  F2  Flux HelmRelease (points 3, 4 and 7): `install.strategy.name` and
      `upgrade.strategy.name` are `RetryOnFailure`, no `remediation.retries`,
      no `storageNamespace`, and `releaseName` set, at most 53 characters.
  F3  Flux sources (point 2): `spec.ref` holds only `tag` (GitRepository) or
      `tag` and `digest` (OCIRepository), the tag is not a floating name, and
      the object's name ends in `-<pin slug>`: the lower-cased tag (or the
      digest, when there is no tag) with every run of other characters turned
      into `-`. An OCIRepository URL starts with `oci://`. Every Kustomization
      `sourceRef` and HelmRelease `chartRef` names a source in the same file,
      and a `chartRef` names an OCIRepository. `secretRef` (both kinds) and
      `certSecretRef` (OCIRepository) hold only a non-empty `name` (#445).
      `provider`, `serviceAccountName`, `proxySecretRef` and `verify` fail.
  F4  Flux graph (point 4): every `dependsOn` entry names an object of the same
      kind in the same file and namespace, and there is no cycle.
  Each of F1 to F4 prints how many objects it checked. When a rendered file
      is a Flux scenario (it holds a Flux object, or its scenario sets
      `gitops.engine: flux`), a count of zero fails with "guard did not run".
      F2 may be zero when no Flux scenario has a top-level `kind: HelmRelease` line.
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
# Flux (#386). What R2 and R5 call the revision and the values, per engine.
WORDS = {"argocd": ("targetRevision", "helm.valuesObject"), "flux": ("ref", "spec.values")}
FLUX_REF_KEYS = {"GitRepository": {"tag"}, "OCIRepository": {"tag", "digest"}}
# Fields that name a Secret, per source kind (#445). The other access fields fail until an issue plans them.
FLUX_SECRET_KEYS = {"GitRepository": {"secretRef"}, "OCIRepository": {"secretRef", "certSecretRef"}}
FLUX_ACCESS_KEYS = ("certSecretRef", "provider", "proxySecretRef", "secretRef", "serviceAccountName", "verify")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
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
    mod = rm.argocd_application(f, app)
    errors += [f"R0 {e}" for e in mod.errors]
    check_module(mod, allowed, errors)


def check_module(mod, allowed, errors):
    """R1 to R5 on one module record (hack/rendered_modules.py)."""
    where, argo = f"{mod.file}:{mod.name}", mod.engine == "argocd"
    revision, values_key = WORDS[mod.engine]
    if argo and mod.order is None:  # Flux: R3 is F4 (check_flux)
        errors.append(f"R3 {where}: missing sync-wave annotation")
    if not mod.sources:
        errors.append(f"R1 {where}: no source")
    for s in mod.sources:
        repo, rev, values = s.repo, s.revision, s.values
        if not argo and s.raw.get("valuesFrom"):
            errors.append(f"R5 {where}: valuesFrom is not allowed: its values can't be read")
        if not argo and not s.origin:
            continue  # F3 reports a Flux object whose source is not rendered; its patches are still checked below
        if not any(repo == a.rstrip("/") for a in allowed):
            errors.append(f"R1 {where}: repo not allowed: {repo or '<empty>'}")
        if rev.lower() in FLOATING:
            errors.append(f"R2 {where}: floating {revision} '{rev}'")
        elif s.chart and not EXACT_SEMVER.match(rev):
            errors.append(f"R2 {where}: chart {revision} '{rev}' is not an exact SemVer version")
        if argo and s.chart and (repo.startswith("oci://") or "path" in s.raw):
            errors.append(f"R1 {where}: chart source must be Helm OCI form (no oci:// scheme, no path)")
        if s.chart and (s.chart != SELF_CHART or repo in CHART_REPOS):
            check_third_party_chart(where, repo, s.chart, rev, values, errors, revision, values_key)
    for s in mod.sources:
        if any(k == "image" for k, _ in walk(s.values)):
            errors.append(f"R5 {where}: {values_key} sets an image")
        kz = s.kustomize
        for i, p in enumerate(s.patches):
            check_header(f"{where}:patches[{i}]", str((p or {}).get("patch", "")), errors)
        # R5 skips only the patches that match a R5_PINNED_CONFIG row (#223). R4 ran on them above.
        if s.patches:
            source = {"repoURL": s.repo, "path": s.path}
            kz = {**kz, "patches": [p for p in s.patches if not pinned_config_exempt(source, p)]}
        for k, v in walk(kz):
            if k == "patch" and isinstance(v, str) and patch_sets_image(v):
                errors.append(f"R5 {where}: inline patch sets an image")
            if k == "images":
                errors.append(f"R5 {where}: kustomize.images override is not allowed")


def check_third_party_chart(where, repo, chart, rev, values, errors, revision="targetRevision", values_key="helm.valuesObject"):
    """R1, R2 and R5 for a chart source that is not this chart's own (ADR 0005)."""
    if chart not in CHART_REPOS.get(repo, set()):
        errors.append(f"R1 {where}: chart {repo}/{chart} is not in CHART_REPOS (ADR 0005 point 4)")
    if not STABLE_SEMVER.match(rev):
        errors.append(f"R2 {where}: third-party chart {revision} '{rev}' is not a stable X.Y.Z version")
    for k in sorted({k for k, _ in walk(values) if k in THIRD_PARTY_FORBIDDEN}):
        errors.append(f"R5 {where}: {values_key} sets '{k}' (not allowed for a third-party chart)")


def _spec(doc, *keys) -> dict:
    """doc.spec, or a mapping below it. Anything that is not a mapping reads as empty."""
    node = doc.get("spec")
    for k in keys:
        node = node.get(k) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def check_flux_kustomization(mod, errors):
    """F1 on one Flux Kustomization record."""
    where, spec = f"{mod.file}:{mod.name}", _spec(mod.doc)
    for key, want in (("deletionPolicy", "Orphan"), ("prune", True), ("wait", True)):
        if spec.get(key) is not want and (want is True or spec.get(key) != want):
            errors.append(f"F1 {where}: {key} must be {'true' if want is True else want}, got {spec.get(key)!r}")
    for key in ("retryInterval", "timeout"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            errors.append(f"F1 {where}: {key} is not set")
    if "postBuild" in spec:
        errors.append(f"F1 {where}: postBuild is not allowed (upstream objects hold ${{...}} text)")
    if spec.get("force", False) is not False:
        errors.append(f"F1 {where}: force is not allowed")


def check_flux_helmrelease(mod, errors):
    """F2 on one Flux HelmRelease record."""
    where, spec = f"{mod.file}:{mod.name}", _spec(mod.doc)
    for phase in ("install", "upgrade"):
        name = _spec(mod.doc, phase, "strategy").get("name")
        if name != "RetryOnFailure":
            errors.append(f"F2 {where}: {phase}.strategy.name must be RetryOnFailure, got {name!r}")
        if "retries" in _spec(mod.doc, phase, "remediation"):
            errors.append(f"F2 {where}: {phase}.remediation.retries is not allowed (it uninstalls a slow install)")
    if "storageNamespace" in spec:
        errors.append(f"F2 {where}: storageNamespace is not allowed (the release record stays in the Flux namespace)")
    release = spec.get("releaseName")
    if not isinstance(release, str) or not release:
        errors.append(f"F2 {where}: releaseName is not set")
    elif len(release) > 53:
        errors.append(f"F2 {where}: releaseName has {len(release)} characters; the limit is 53")


def pin_slug(pin: str) -> str:
    """A pin as a Flux source name carries it (ADR 0012 point 2): v1.2.3 -> v1-2-3."""
    return re.sub(r"[^a-z0-9]+", "-", pin.lower())


def check_flux_sources(render, errors) -> int:
    """F3 on every Flux source of a render, and on every reference to one. Returns the sources checked."""
    for o in render.origins:
        where, tag, digest = f"{o.file}:{o.kind}/{o.name}", o.ref.get("tag"), o.ref.get("digest")
        for key in sorted(set(o.ref) - FLUX_REF_KEYS[o.kind]):
            errors.append(f"F3 {where}: ref.{key} is not a pin; use ref.tag" + (" or ref.digest" if o.kind == "OCIRepository" else ""))
        if not o.pin:
            errors.append(f"F3 {where}: no ref.tag" + (" or ref.digest" if o.kind == "OCIRepository" else ""))
        elif tag is not None and str(tag).strip().lower() in FLOATING:
            errors.append(f"F3 {where}: floating ref.tag '{tag}'")
        elif digest is not None and not DIGEST.fullmatch(str(digest)):
            errors.append(f"F3 {where}: ref.digest '{digest}' is not sha256:<64 hex digits>")
        elif not o.name.endswith("-" + pin_slug(o.pin)):
            errors.append(f"F3 {where}: the name must end in -{pin_slug(o.pin)}, the slug of its pin '{o.pin}'")
        if o.kind == "OCIRepository" and not o.url.startswith("oci://"):
            errors.append(f"F3 {where}: url must start with oci://, got '{o.url}'")
        for key in (k for k in FLUX_ACCESS_KEYS if k in _spec(o.doc)):
            value = _spec(o.doc)[key]
            if key not in FLUX_SECRET_KEYS[o.kind]:
                errors.append(f"F3 {where}: {key} is not allowed on this source (ADR 0012 point 2)")
            elif not (isinstance(value, dict) and set(value) == {"name"} and isinstance(value["name"], str) and value["name"].strip()):
                errors.append(f"F3 {where}: {key} must be a map with only a non-empty name")  # never print it: it may hold a login
    for mod in (m for m in render.modules if m.engine == "flux"):
        key, src = "chartRef" if mod.kind == "HelmRelease" else "sourceRef", mod.source
        if not src.ref:
            errors.append(f"F3 {mod.file}:{mod.name}: no spec.{key}")
        elif mod.kind == "HelmRelease" and src.ref[0] != "OCIRepository":
            errors.append(f"F3 {mod.file}:{mod.name}: chartRef must name an OCIRepository, got {src.ref[0]}")
        elif not src.origin:
            errors.append(f"F3 {mod.file}:{mod.name}: {key} {src.ref[0]}/{src.ref[2]} is not a source rendered in this file"
                          f" (namespace {src.ref[1]})")
    return len(render.origins)


def check_unused_sources(render, allowed, errors):
    """R1 on the URL of each Flux source that no module record names; check_module reads the others.
    An OCIRepository holds a chart, so its URL is read as oci://<repo>/<chart>."""
    used = {id(m.source.origin) for m in render.modules if m.engine == "flux"}
    for o in (o for o in render.origins if id(o) not in used):
        repo, chart = o.url, None
        if o.kind == "OCIRepository":
            repo, _, chart = o.url.removeprefix("oci://").rpartition("/")  # F3 asks for the oci:// scheme
        charts = CHART_REPOS.get(repo, {SELF_CHART})
        if repo not in {a.rstrip("/") for a in allowed} or (chart is not None and chart not in charts):
            errors.append(f"R1 {o.file}:{o.kind}/{o.name}: url not allowed: {o.url or '<empty>'}")


def check_flux_graph(mods, errors):
    """F4 on the Flux records of a render: `dependsOn` stays inside one kind, file and namespace, with no cycle."""
    def key(m, d=None):
        ns = (m.doc.get("metadata") or {}).get("namespace")
        return (m.file, m.kind, (d or {}).get("namespace") or ns, d.get("name") if d else m.name)
    graph = {key(m): [] for m in mods}
    for m in mods:
        deps = _spec(m.doc).get("dependsOn") or []
        if not isinstance(deps, list) or not all(isinstance(d, dict) for d in deps):
            errors.append(f"F4 {m.file}:{m.name}: dependsOn is not a list of {{name}} entries")
            continue
        for d in deps:
            if key(m, d) in graph:
                graph[key(m)].append(key(m, d))
            else:
                other = sorted({k[1] for k in graph if (k[0], k[2], k[3]) == (m.file, key(m, d)[2], d.get("name"))})
                errors.append(f"F4 {m.file}:{m.name}: dependsOn {d.get('name')} is not a rendered {m.kind} in namespace {key(m, d)[2]}"
                              + (f" (it is a {other[0]}: dependsOn can't cross kinds)" if other else ""))
    state = {}  # node -> 1 while on the walk, 2 when done

    def walk_from(node, trail):
        state[node] = 1
        for nxt in graph[node]:
            if state.get(nxt) == 1:
                names = [n[3] for n in trail[trail.index(nxt):] + [nxt]]
                errors.append(f"F4 {node[0]}: {node[1]} dependsOn cycle: {' -> '.join(names)}")
            elif nxt not in state:
                walk_from(nxt, trail + [nxt])
        state[node] = 2
    for node in graph:
        if node not in state:
            walk_from(node, [node])


def check_flux(render, scenarios, errors):
    """F1 to F4 on a render, each with its count. A Flux scenario with a count of zero fails (ADR 0012 point 9.6)."""
    flux = [m for m in render.modules if m.engine == "flux"]
    ks, hrs = ([m for m in flux if m.kind == k] for k in ("Kustomization", "HelmRelease"))
    for m in ks:
        check_flux_kustomization(m, errors)
    for m in hrs:
        check_flux_helmrelease(m, errors)
    check_flux_graph(flux, errors)
    counts = {"R1 to R5": (len(flux), "Flux module(s)"), "F1": (len(ks), "Kustomization(s)"), "F2": (len(hrs), "HelmRelease(s)"),
              "F3": (check_flux_sources(render, errors), "source(s)"), "F4": (len(flux), "Flux module(s)")}
    files = sorted({m.file for m in flux} | {o.file for o in render.origins}
                   | {f for f in render.files if scenarios and rm.is_flux(scenarios / pathlib.Path(f).stem / "values.yaml")})
    if not files:
        return
    helm = any(re.search(r"^kind:\s*HelmRelease\s*$", pathlib.Path(f).read_text(), re.M) for f in files if pathlib.Path(f).is_file())
    for rule, (n, what) in counts.items():
        print(f"check_rules: {rule} checked {n} {what} in {len(files)} Flux scenario(s)")
        if not n and (rule != "F2" or helm):
            errors.append(f"{rule} guard did not run: {len(files)} Flux scenario(s), but 0 {what} checked")


def check_resource(f, doc, errors):
    """R5 and R7 for a document that is no delivery object, e.g. component mode: Keelson renders no workloads and no Secret."""
    if doc.get("kind") in ("Secret", "SecretList"):  # a SecretList that reaches this has items the reader could not read
        name = (doc.get("metadata") or {}).get("name", "<unnamed>")
        errors.append(f"R7 {f}:{doc['kind']}/{name}: Keelson never renders a Secret (hard rule 6); name an existing one with secretRef")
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
    errors, apps, flux = [], 0, 0
    if a.rendered:
        render = rm.read(a.rendered) if a.rendered.exists() else rm.Render()
        if not render.files:
            errors.append(f"R0 {a.rendered}: no rendered file (*.yaml), so no rule ran on rendered output; run 'make golden-check' first")
        else:
            check_kind_cache_rendered(a.rendered, errors)
        scenarios = a.scenarios or (a.repo / "tests/golden" if a.repo else None)
        errors += [f"R0 {e}" for e in render.errors + rm.count_errors(render, scenarios)]
        flux = sum(m.engine == "flux" for m in render.modules)
        apps = len(render.modules) - flux
        for mod in render.modules:
            check_module(mod, allowed, errors)
        check_unused_sources(render, allowed, errors)
        for f, doc in render.resources:
            check_resource(f, doc, errors)
        print(f"check_rules: R0 read {len(render.modules)} module(s) from {len(render.files)} rendered file(s)")
        check_flux(render, scenarios, errors)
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
    print(f"check_rules: {apps} Applications" + (f" and {flux} Flux modules" if flux else "") + f" checked, {len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
