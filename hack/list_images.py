#!/usr/bin/env python3
"""List the container images a Keelson release references.

Renders the chart (for a release: with hack/release-values.yaml, which turns on every
module and every WorkspaceKind, #141), builds every Application's upstream path (with
the Application's inline patches) from .cache/upstream/<tag>, and collects the `image:`
field of every container. Writes:
  <out>/images.txt   sorted, unique, one image per line, as upstream writes it
  <out>/images.json  {"modules": {module: [images]}, "digests": {image: digest},
                      "unpublished": {image: reason}, "config": {image: where}}

`digests` maps each image tag to its linux/amd64 manifest digest at release time
(--resolve-digests, hack/image_digests.py). hack/sbom.sh scans `repo@digest`. An image
that upstream already pins by digest is not in `digests`; it is scanned as it is.
Without --resolve-digests, `digests` is empty.

`unpublished` holds the images in hack/unpublished_images.py: upstream references them, but no
registry serves them, so they are not in `modules` or images.txt and are not scanned (#179).
Its guard runs on each build with Keelson's patches, and a failure fails the run. With
--resolve-digests, each one is still asked for. A 401 or 404 from its manifest request keeps it
unpublished. A 200 moves it into `modules` and `digests` with a NOTE to remove its entry. Any
other error fails, as does a 401 or 404 for any other image.

Backstop for hard rule 2 (no forked images): the build WITH Keelson's patches may not
contain an image that the build WITHOUT them lacks. R5 already stops patches from
setting images; this checks the built result.

A third-party Helm chart Application (ADR 0005) is rendered from --charts with its
valuesObject instead; its images must be the chart's defaults (hack/helm_check.py).

Scope: `image:` fields in container specs of the built manifests, and the image options of
a WorkspaceKind (`spec.podTemplate.options.imageConfig.values[].spec.image`). Images that a
module names only in its config, in a container's env or in its args (KServe, Knative, Katib,
Pipelines, cert-manager) are listed from hack/config_images.py (#180, #222). hack/sbom.sh makes a full SBOM for each listed image (#61).

Not listed, on purpose: the notebook images in upstream's `spawner_ui_config.yaml` (a
ConfigMap of the notebooks-v1 Jupyter web app). Keelson does not offer notebooks-v1, so
that ConfigMap is never deployed. Keelson's notebook images are the WorkspaceKind image
options above, and those are listed (#141, item 2).

Applications that pull the Keelson chart itself (`source.chart`, component mode, ADR 0004)
are skipped: they hold Keelson-owned resources and no upstream image.

The render is read with hack/rendered_modules.py (#380): a delivery kind that the reader does not
know, a render with no Keelson delivery object, or a module without exactly one source (#409) fails the
run instead of giving a short list.

Usage:
  hack/list_images.py --out dist [--values FILE ...] [--cache .cache/upstream] [--charts .cache/charts] [--resolve-digests]
--values may be given more than once; later files win, as with `helm template -f`.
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
import config_images  # noqa: E402
import image_digests  # noqa: E402
import kustomize_check as kc  # noqa: E402
import rendered_modules as rm  # noqa: E402
import unpublished_images  # noqa: E402


def images_in(manifests: str) -> set:
    """Every string `image` value under a container list, and WorkspaceKind image options."""
    return images_in_docs(yaml.safe_load_all(manifests))


def images_in_docs(docs) -> set:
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

    for doc in docs:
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


def source_errors(modules) -> list:
    """An error per module without exactly one source that names a path or a chart (#409); an empty string names none (#389). Only the first
    source is read, so the images of another one would be missing from the list."""
    errors = []
    for m in modules:
        if len(m.sources) != 1:
            errors.append(f"{m.name}: {len(m.sources)} sources; want exactly one")
        elif not m.source.path and not m.source.chart:
            errors.append(f"{m.name}: its source has no path and no chart")
    return errors


def rendered_modules(chart: str, values=(), tool="list_images") -> list:
    """The module records (hack/rendered_modules.py) of a parent render. Exits on a kind the reader
    does not know, on a render with no Keelson delivery object, and on source_errors: a short image list is never right."""
    cmd = ["helm", "template", "keelson", chart] + [x for v in values or () for x in ("-f", str(v))]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"{tool}: helm template failed: {r.stderr.strip()}")
    render = rm.read_text("helm template", r.stdout)
    if errors := render.errors + rm.count_errors(render) + source_errors(render.modules):
        sys.exit("".join(f"{tool}: {e}\n" for e in errors).rstrip())
    print(f"{tool}: read {len(render.modules)} module(s)", file=sys.stderr)  # image_sizes prints Markdown on stdout
    return render.modules


def upstream_source(mod):
    """The module's upstream kustomize source, or None for a chart source (a Keelson component or a Helm module)."""
    src = mod.source
    return None if src is None or src.chart is not None or src.path is None else src


def images_document(by_module: dict, digests: dict, unpublished=(), config=None) -> dict:
    """The images.json content."""
    return {"modules": dict(sorted(by_module.items())), "digests": dict(sorted(digests.items())),
            "unpublished": {i: unpublished_images.reason(i) for i in sorted(unpublished)},
            "config": dict(sorted((config or {}).items()))}


def config_found(name, docs, base_docs, config):
    """Config images of `name` (hack/config_images.py) and errors, with a rule 2 backstop against the base."""
    images, errs = config_images.extract(name, docs)
    up_images, _ = config_images.extract(name, base_docs)
    errs = [f"config image guard: {name}: {e}" for e in errs]
    # A pair's tag may differ from the base (#223 pins it; kustomize-check ties it to the controller tag),
    # but its repository may not.
    up_at = {loc: i.rsplit(":", 1)[0] for i, locs in up_images.items() for loc in locs}
    errs += [f"{name}: config image '{i}' is not in the upstream build (rule 2: no forked images)"
             for i in sorted(set(images) - set(up_images))
             if not all(" + " in loc and up_at.get(loc) == i.rsplit(":", 1)[0] for loc in images[i])]
    for i, locs in images.items():
        config[i] = " | ".join(filter(None, [config.get(i), config_images.describe(name, locs)]))
    return set(images), errs


def resolve_digests(images, get=image_digests.http_get, table=unpublished_images.UNPUBLISHED):
    """({image: digest}, [images still unpublished], [notes], [errors]) for the release images.
    Only an image in `table` may answer 401 or 404 on its manifest request (#179)."""
    listed = sorted(set(images) & set(table))
    digests, errors = image_digests.resolve_all(set(images) - set(listed), get)
    still, notes = [], []
    for image in listed:
        try:
            digests[image] = image_digests.resolve(image, get)
            notes.append(f"{image} is published now; remove its entry in hack/unpublished_images.py")
        except image_digests.ResolveError as e:
            if e.status not in (401, 404):
                errors.append(str(e))
                continue
            still.append(image)
            notes.append(f"unpublished: {image} (HTTP {e.status}, #{table[image]['issue']})")
        except image_digests.TRANSIENT_ERRORS as e:
            errors.append(f"{image}: {e}")
    return digests, still, notes, errors


def chart_images(mod, cache: pathlib.Path):
    """Images of a Helm chart Application: (sorted images, None), (None, error) or (None, None).

    This chart's own components (ADR 0004) render no image (R5), so they are skipped. A
    third-party chart (ADR 0005) is rendered from the chart cache (`make chart-cache`), and
    every image must be one of the chart's defaults in helm_check.CHART_EXPECT.
    """
    import helm_check  # lazy: helm_check imports this module too
    src = mod.source
    repo, chart, version = src.repo, src.chart, src.version
    if chart not in helm_check.CHART_REPOS.get(repo, set()):
        return None, None
    tgz = helm_check.cache_file(cache, chart, version)
    if not tgz.exists():
        return None, f"{tgz} missing; run 'make chart-cache'"
    rc, out = helm_check.render_chart(tgz, src.release or mod.name, mod.namespace, src.values)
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
    ap.add_argument("--values", type=pathlib.Path, action="append", default=[])
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/upstream"))
    ap.add_argument("--resolve-digests", action="store_true",
                    help="ask each registry for the linux/amd64 digest of each tag (network)")
    ap.add_argument("--charts", type=pathlib.Path, default=pathlib.Path(".cache/charts"),
                    help="chart cache for helm modules (make chart-cache)")
    a = ap.parse_args()

    by_module, errors, trees, builds, config = {}, [], {}, {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        for mod in rendered_modules(a.chart, a.values):
            name = mod.name
            src = upstream_source(mod)
            if src is None:
                images, err = chart_images(mod, a.charts) if mod.source and mod.source.chart else (None, None)
                if err:
                    errors.append(f"{name}: {err}")
                elif images is not None:
                    by_module[name] = images
                else:
                    print(f"list_images: {name}: Keelson chart component, no upstream images")
                continue
            tag = src.revision
            if tag not in trees:
                upstream = a.cache / tag
                if not upstream.is_dir():
                    sys.exit(f"list_images: {upstream} missing; run 'make upstream-cache TAG={tag}'")
                kc.check_version(upstream)
                trees[tag] = pathlib.Path(tmp) / tag
                shutil.copytree(upstream, trees[tag], ignore=shutil.ignore_patterns(".git"))
            patches = src.patches
            rc, base = kc.build(trees[tag], src.path, [])
            if rc:
                errors.append(f"{name}: build fails: {base.strip()}")
                continue
            rc, patched = kc.build(trees[tag], src.path, patches) if patches else (0, base)
            if rc:
                errors.append(f"{name}: build with patches fails: {patched.strip()}")
                continue
            base_docs = list(yaml.safe_load_all(base))
            builds[name] = list(yaml.safe_load_all(patched)) if patches else base_docs
            ours, upstream_images = images_in_docs(builds[name]), images_in_docs(base_docs)
            found, errs = config_found(name, builds[name], base_docs, config)
            errors += errs
            for image in sorted(ours - upstream_images):
                errors.append(f"{name}: image '{image}' is not in the upstream build (rule 2: no forked images)")
            by_module[name] = sorted(ours | found)
    errors += [f"unpublished image guard: {e}" for e in unpublished_images.check(builds)]
    del builds  # frees the parsed builds (kserve alone is ~157k lines) before the network phase

    for e in errors:
        print(f"FAIL {e}", file=sys.stderr)
    if errors:
        sys.exit(1)
    unique = sorted({i for imgs in by_module.values() for i in imgs})
    digests, still = {}, sorted(set(unique) & set(unpublished_images.UNPUBLISHED))
    if a.resolve_digests:
        digests, still, notes, errors = resolve_digests(unique)
        for n in notes:
            print(f"NOTE {n}")
        for e in errors:
            print(f"FAIL digest: {e}", file=sys.stderr)
        if errors:
            sys.exit(1)
    by_module = {m: [i for i in imgs if i not in still] for m, imgs in by_module.items()}
    unique = [i for i in unique if i not in still]
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "images.txt").write_text("".join(f"{i}\n" for i in unique))
    (a.out / "images.json").write_text(json.dumps(images_document(by_module, digests, still, config), indent=2) + "\n")
    print(f"list_images: {len(unique)} unique image(s) from {len(by_module)} module(s), 0 not from upstream, "
          f"{len(digests)} tag(s) resolved to a digest, {len(still)} unpublished (not scanned)")


if __name__ == "__main__":
    main()
