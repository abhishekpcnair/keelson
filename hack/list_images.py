#!/usr/bin/env python3
"""List the container images a Keelson release references.

Renders the chart (for a release: with hack/release-values.yaml, which turns on every
module and every WorkspaceKind, #141), builds every Application's upstream path (with
the Application's inline patches) from .cache/upstream/<tag>, and collects the `image:`
field of every container. Writes:
  <out>/images.txt   sorted, unique, one image per line, as upstream writes it
  <out>/images.json  {"modules": {module: [images]}, "digests": {image: digest}}

`digests` maps each image tag to its linux/amd64 manifest digest at release time
(--resolve-digests, hack/image_digests.py). hack/sbom.sh scans `repo@digest`. An image
that upstream already pins by digest is not in `digests`; it is scanned as it is.
Without --resolve-digests, `digests` is empty.

Backstop for hard rule 2 (no forked images): the build WITH Keelson's patches may not
contain an image that the build WITHOUT them lacks. R5 already stops patches from
setting images; this checks the built result.

A third-party Helm chart Application (ADR 0005) is rendered from --charts with its
valuesObject instead; its images must be the chart's defaults (hack/helm_check.py).

Scope: `image:` fields in container specs of the built manifests, and the image options of
a WorkspaceKind (`spec.podTemplate.options.imageConfig.values[].spec.image`). Images that a
controller reads from its own ConfigMap or env at run time are not listed. hack/sbom.sh
makes a full SBOM for each listed image (#61).

Not listed, on purpose: the notebook images in upstream's `spawner_ui_config.yaml` (a
ConfigMap of the notebooks-v1 Jupyter web app). Keelson does not offer notebooks-v1, so
that ConfigMap is never deployed. Keelson's notebook images are the WorkspaceKind image
options above, and those are listed (#141, item 2).

Applications that pull the Keelson chart itself (`source.chart`, component mode, ADR 0004)
are skipped: they hold Keelson-owned resources and no upstream image.

Usage:
  hack/list_images.py --out dist [--values FILE] [--cache .cache/upstream] [--charts .cache/charts] [--resolve-digests]
The kustomize binary ($KUSTOMIZE, default `kustomize`) must match upstream's pin
(see hack/kustomize_check.py).
"""
import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import image_digests  # noqa: E402
import kustomize_check as kc  # noqa: E402


def images_in(manifests: str) -> set:
    """Every string `image` value under a containers or initContainers list."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            for key in ("containers", "initContainers", "ephemeralContainers"):
                for c in node.get(key) or []:
                    if isinstance(c, dict) and isinstance(c.get("image"), str):
                        found.add(c["image"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for doc in yaml.safe_load_all(manifests):
        walk(doc)
        found |= workspacekind_images(doc)
    return found


def workspacekind_images(doc) -> set:
    """The image of each imageConfig option of a WorkspaceKind. These are not in a container list."""
    if not isinstance(doc, dict) or doc.get("kind") != "WorkspaceKind":
        return set()
    spec = doc.get("spec") if isinstance(doc.get("spec"), dict) else {}
    options = ((spec.get("podTemplate") or {}).get("options") or {})
    values = (options.get("imageConfig") or {}).get("values") or []
    return {v["spec"]["image"] for v in values
            if isinstance(v, dict) and isinstance(v.get("spec"), dict) and isinstance(v["spec"].get("image"), str)}


def rendered_applications(chart: str, values):
    cmd = ["helm", "template", "keelson", chart] + (["-f", str(values)] if values else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"list_images: helm template failed: {r.stderr.strip()}")
    for doc in yaml.safe_load_all(r.stdout):
        if isinstance(doc, dict) and doc.get("kind") == "Application":
            yield doc


def upstream_source(app):
    """The Application's upstream kustomize source, or None for a Keelson chart component."""
    src = app["spec"]["source"]
    return None if "chart" in src or "path" not in src else src


def images_document(by_module: dict, digests: dict) -> dict:
    """The images.json content."""
    return {"modules": dict(sorted(by_module.items())), "digests": dict(sorted(digests.items()))}


def chart_images(app, cache: pathlib.Path):
    """Images of a Helm chart Application: (sorted images, None), (None, error) or (None, None).

    This chart's own components (ADR 0004) render no image (R5), so they are skipped. A
    third-party chart (ADR 0005) is rendered from the chart cache (`make chart-cache`), and
    every image must be one of the chart's defaults in helm_check.CHART_EXPECT.
    """
    import helm_check  # lazy: helm_check imports this module too
    src = app["spec"]["source"]
    repo, chart, version = src["repoURL"].rstrip("/"), src["chart"], str(src["targetRevision"])
    if chart not in helm_check.CHART_REPOS.get(repo, set()):
        return None, None
    tgz = helm_check.cache_file(cache, chart, version)
    if not tgz.exists():
        return None, f"{tgz} missing; run 'make chart-cache'"
    helm = src.get("helm") or {}
    rc, out = helm_check.render_chart(tgz, helm.get("releaseName") or app["metadata"]["name"],
                                      app["spec"]["destination"]["namespace"], helm.get("valuesObject") or {})
    if rc:
        return None, f"helm template fails: {out.strip()}"
    want = {i.format(version=version) for i in helm_check.CHART_EXPECT.get((repo, chart), {}).get("images", [])}
    images = images_in(out)
    if extra := sorted(images - want):
        return None, f"images {extra} are not the chart's defaults (rule 2: no forked images)"
    return sorted(images), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=pathlib.Path, required=True)
    ap.add_argument("--chart", default="charts/keelson")
    ap.add_argument("--values", type=pathlib.Path)
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/upstream"))
    ap.add_argument("--resolve-digests", action="store_true",
                    help="ask each registry for the linux/amd64 digest of each tag (network)")
    ap.add_argument("--charts", type=pathlib.Path, default=pathlib.Path(".cache/charts"),
                    help="chart cache for helm modules (make chart-cache)")
    a = ap.parse_args()

    by_module, errors, trees = {}, [], {}
    with tempfile.TemporaryDirectory() as tmp:
        for app in rendered_applications(a.chart, a.values):
            name = app["metadata"]["name"]
            src = upstream_source(app)
            if src is None:
                images, err = chart_images(app, a.charts) if app["spec"]["source"].get("chart") else (None, None)
                if err:
                    errors.append(f"{name}: {err}")
                elif images is not None:
                    by_module[name] = images
                else:
                    print(f"list_images: {name}: Keelson chart component, no upstream images")
                continue
            tag = str(src["targetRevision"])
            if tag not in trees:
                upstream = a.cache / tag
                if not upstream.is_dir():
                    sys.exit(f"list_images: {upstream} missing; run 'make upstream-cache TAG={tag}'")
                kc.check_version(upstream)
                trees[tag] = pathlib.Path(tmp) / tag
                shutil.copytree(upstream, trees[tag], ignore=shutil.ignore_patterns(".git"))
            patches = (src.get("kustomize") or {}).get("patches") or []
            rc, base = kc.build(trees[tag], src["path"], [])
            if rc:
                errors.append(f"{name}: build fails: {base.strip()}")
                continue
            rc, patched = kc.build(trees[tag], src["path"], patches) if patches else (0, base)
            if rc:
                errors.append(f"{name}: build with patches fails: {patched.strip()}")
                continue
            ours, upstream_images = images_in(patched), images_in(base)
            for image in sorted(ours - upstream_images):
                errors.append(f"{name}: image '{image}' is not in the upstream build (rule 2: no forked images)")
            by_module[name] = sorted(ours)

    for e in errors:
        print(f"FAIL {e}", file=sys.stderr)
    if errors:
        sys.exit(1)
    unique = sorted({i for imgs in by_module.values() for i in imgs})
    digests = {}
    if a.resolve_digests:
        digests, errors = image_digests.resolve_all(unique)
        for e in errors:
            print(f"FAIL digest: {e}", file=sys.stderr)
        if errors:
            sys.exit(1)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "images.txt").write_text("".join(f"{i}\n" for i in unique))
    (a.out / "images.json").write_text(json.dumps(images_document(by_module, digests), indent=2) + "\n")
    print(f"list_images: {len(unique)} unique image(s) from {len(by_module)} module(s), 0 not from upstream, "
          f"{len(digests)} tag(s) resolved to a digest")


if __name__ == "__main__":
    main()
