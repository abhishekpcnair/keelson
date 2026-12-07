#!/usr/bin/env python3
"""Measure the compressed linux/amd64 size of the images of each e2e scope (#252).

Investigation only; the report is docs/decisions/2026-12-07-e2e-image-sizes.md. A scope is a
MODULES case of tests/e2e/run.sh that names a golden scenario (`tls` is kind-core plus an overlay,
so it is `core`). Each Application is built as hack/list_images.py does, without changing it
(#252 amendment 1), and each image gets one category:
  deployed   in a workload's container list (wins over the others)
  config     only in a controller's config (hack/config_images.py), pulled per workload
  on-demand  only in a Serving/Training runtime or a WorkspaceKind option, pulled when used
Unpublished images (hack/unpublished_images.py) are skipped. The size is config.size plus the sum
of layers[].size of the linux/amd64 manifest (hack/image_digests.py: anonymous token, retries).

Usage: hack/image_sizes.py --out DIR [--scope S ...] [--argocd-images FILE] [--allow-missing]
Writes DIR/image-sizes.json and prints Markdown. Exits 1 on a missing size unless --allow-missing.
"""
import argparse
import json
import pathlib
import re
import shutil
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import config_images  # noqa: E402
import image_digests as d  # noqa: E402
import kind_cache  # noqa: E402
import kustomize_check as kc  # noqa: E402
import list_images as li  # noqa: E402
import unpublished_images  # noqa: E402

CASE = re.compile(r'^  ([a-z0-9-]+)\) SCENARIO="\$E2E_ROOT/tests/golden/([a-z0-9-]+)/values\.yaml"', re.M)
ON_DEMAND_KINDS = {"ServingRuntime", "ClusterServingRuntime", "TrainingRuntime", "ClusterTrainingRuntime"}
# The only scopes the `kind` job runs, so the only ones a cache can serve (#250 condition 7).
CACHE_SCOPES = ("core", "profiles")
RATE_LIMITED = ("docker.io",)  # registries that have rate-limited Keelson CI (#269)
FLOATING = {"latest", "main", "master", "HEAD"}
CACHE_BYTES = 10 * 10**9
HEADROOM = 0.10
GB = 10**9


def scopes(run_sh: str) -> dict:
    """{scope: golden scenario} of each run.sh MODULES case that names one."""
    return dict(CASE.findall(run_sh))


def manifest_size(image: str, get=d.http_get) -> int:
    """Compressed bytes of the linux/amd64 manifest of a tag or digest reference."""
    host, repo, ref = d.parse_digest_ref(image) if d.is_pinned(image) else d.parse_ref(image)
    for _ in range(2):  # an index, then its amd64 manifest
        status, h, body = d.get_manifest(image, host, repo, ref, get)
        if status != 200:
            raise d.ResolveError(f"{image}: manifest request returned HTTP {status}", status)
        doc = json.loads(body)
        media = (h.get("Content-Type", "") or "").split(";")[0].strip() or doc.get("mediaType", "")
        if media in d.INDEX_TYPES:
            ref = d.pick_digest(media, body)
            continue
        if media not in d.MANIFEST_TYPES:
            raise d.ResolveError(f"{image}: unexpected manifest media type {media!r}")
        return doc["config"]["size"] + sum(layer["size"] for layer in doc.get("layers") or [])
    raise d.ResolveError(f"{image}: index points to another index")


def classify(docs) -> dict:
    """{image: deployed | on-demand} of the built manifests of one Application."""
    deployed, on_demand = set(), set()
    for doc in docs:
        kind = doc.get("kind") if isinstance(doc, dict) else None
        if kind in ON_DEMAND_KINDS:
            on_demand |= li.images_in_docs([doc])
        elif kind == "WorkspaceKind":
            options = li.workspacekind_images(doc)
            on_demand |= options
            deployed |= li.images_in_docs([doc]) - options
        else:
            deployed |= li.images_in_docs([doc])
    return {**{i: "on-demand" for i in on_demand}, **{i: "deployed" for i in deployed}}


def merge(into: dict, found: dict) -> None:
    """Add found categories; `deployed` wins over `config`, which wins over `on-demand`."""
    rank = {"deployed": 0, "config": 1, "on-demand": 2}
    for image, cat in found.items():
        if image not in into or rank[cat] < rank[into[image]]:
            into[image] = cat


def scope_images(values: pathlib.Path, chart: str, cache: pathlib.Path, charts: pathlib.Path, trees: dict) -> dict:
    """{image: category} of one scenario."""
    out = {}
    for app in li.rendered_applications(chart, [values]):
        name, src = app["metadata"]["name"], li.upstream_source(app)
        if src is None:
            images, err = li.chart_images(app, charts) if app["spec"]["source"].get("chart") else (None, None)
            if err:
                sys.exit(f"image_sizes: {name}: {err}")
            merge(out, {i: "deployed" for i in images or []})
            continue
        tag = str(src["targetRevision"])
        if tag not in trees:
            if not (cache / tag).is_dir():
                sys.exit(f"image_sizes: {cache / tag} missing; run 'make upstream-cache TAG={tag}'")
            kc.check_version(cache / tag)
            trees[tag] = pathlib.Path(tempfile.mkdtemp()) / tag
            shutil.copytree(cache / tag, trees[tag], ignore=shutil.ignore_patterns(".git"))
        rc, built = kc.build(trees[tag], src["path"], (src.get("kustomize") or {}).get("patches") or [])
        if rc:
            sys.exit(f"image_sizes: {name}: build fails: {built.strip()}")
        docs = list(yaml.safe_load_all(built))
        merge(out, classify(docs))
        merge(out, {i: "config" for i in config_images.extract(name, docs)[0]})
    return {i: c for i, c in out.items() if i not in unpublished_images.UNPUBLISHED}


def measure(images, get=d.http_get):
    """({image: bytes}, {image: error})."""
    sizes, missing = {}, {}
    for image in sorted(set(images)):
        try:
            sizes[image] = manifest_size(image, get)
        except (d.ResolveError, ValueError, KeyError, *d.TRANSIENT_ERRORS) as e:
            missing[image] = str(e)
    return sizes, missing


def floating(image: str) -> bool:
    """A tag in FLOATING. An untagged reference fails parse_ref, so it shows as missing, not floating."""
    return not d.is_pinned(image) and image.rpartition(":")[2] in FLOATING


def budget(argocd_bytes: int) -> int:
    """Bytes one Kubeflow entry may use: two monthly keys of each cache may live at once."""
    return int((CACHE_BYTES / 2 - argocd_bytes) * (1 - HEADROOM))


def proposal(by_scope: dict, sizes: dict, limit: int):
    """[(image, bytes)] by the proposed rule: deployed or config images of the kind job's scopes,
    no floating tag, rate-limited registries first, then by size; skip what doesn't fit the budget."""
    pool = {i for s in CACHE_SCOPES for i, c in by_scope.get(s, {}).items()
            if c != "on-demand" and i in sizes and not floating(i)}
    order = sorted(pool, key=lambda i: (kind_cache.registry_of(i) not in RATE_LIMITED, -sizes[i], i))
    picked, total = [], 0
    for image in order:
        if total + sizes[image] <= limit:
            picked.append((image, sizes[image]))
            total += sizes[image]
    return picked


def gb(n) -> str:
    return f"{n / GB:.2f}"


def report(by_scope, sizes, missing, argocd, limit, picked) -> str:
    lines = ["| Scope | Deployed (n, GB) | Config (n, GB) | On-demand (n, GB) | Missing | Pulled |", "|---|---|---|---|---|---|"]
    for scope, images in by_scope.items():
        cols = []
        for cat in ("deployed", "config", "on-demand"):
            imgs = [i for i, c in images.items() if c == cat]
            cols.append(f"{len(imgs)}, {gb(sum(sizes.get(i, 0) for i in imgs))}")
        lines.append(f"| {scope} | {' | '.join(cols)} | {sum(i in missing for i in images)} | not measured |")
    lines += ["", "| Image | MB | Category | Scopes | Tag | Proposed |", "|---|---|---|---|---|---|"]
    order = {i: n for n, (i, _) in enumerate(picked, 1)}
    rows = {i for s in CACHE_SCOPES for i in by_scope.get(s, {})}
    for image in sorted(rows, key=lambda i: (-sizes.get(i, -1), i)):
        cat = next(by_scope[s][image] for s in CACHE_SCOPES if image in by_scope.get(s, {}))
        used = sum(image in imgs for imgs in by_scope.values())
        mb = f"{sizes[image] / 10**6:.0f}" if image in sizes else "missing"
        lines.append(f"| `{image}` | {mb} | {cat} | {used}/{len(by_scope)} | "
                     f"{'floating' if floating(image) else 'pinned'} | {order.get(image, 'no')} |")
    lines += ["", f"ArgoCD entry: {gb(argocd)} GB. Budget per Kubeflow entry: (10 / 2 - {gb(argocd)}) x 0.9 = {gb(limit)} GB. "
              f"Proposed: {len(picked)} images, {gb(sum(b for _, b in picked))} GB."]
    if missing:
        lines += ["", "Missing sizes:", ""] + [f"- `{i}`: {e}" for i, e in sorted(missing.items())]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=pathlib.Path, required=True)
    ap.add_argument("--scope", action="append", default=[], help="run.sh MODULES case (default: all)")
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/upstream"))
    ap.add_argument("--charts", type=pathlib.Path, default=pathlib.Path(".cache/charts"))
    ap.add_argument("--argocd-images", type=pathlib.Path, help="file with the ArgoCD cache's images, one per line")
    ap.add_argument("--allow-missing", action="store_true")
    a = ap.parse_args(argv)

    cases = scopes(pathlib.Path("tests/e2e/run.sh").read_text())
    if unknown := sorted(set(a.scope) - set(cases)):
        sys.exit(f"image_sizes: unknown scope(s) {unknown}; known: {sorted(cases)}")
    trees, by_scope = {}, {}
    try:
        for scope in a.scope or cases:
            by_scope[scope] = scope_images(pathlib.Path("tests/golden") / cases[scope] / "values.yaml",
                                           "charts/keelson", a.cache, a.charts, trees)
    finally:
        for tree in trees.values():
            shutil.rmtree(tree.parent, ignore_errors=True)
    argocd_images = a.argocd_images.read_text().split() if a.argocd_images else []
    sizes, missing = measure({i for imgs in by_scope.values() for i in imgs} | set(argocd_images))
    argocd = sum(sizes.get(i, 0) for i in argocd_images)
    limit = budget(argocd)
    picked = proposal(by_scope, sizes, limit)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "image-sizes.json").write_text(json.dumps(
        {"scopes": by_scope, "sizes": sizes, "missing": missing, "argocd": {i: sizes.get(i) for i in argocd_images},
         "budget": limit, "proposal": [i for i, _ in picked]}, indent=2, sort_keys=True) + "\n")
    print(report(by_scope, sizes, missing, argocd, limit, picked), end="")
    if missing and not a.allow_missing:
        sys.exit(f"image_sizes: {len(missing)} size(s) missing; rerun with --allow-missing to report them")


if __name__ == "__main__":
    main()
