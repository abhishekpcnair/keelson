#!/usr/bin/env python3
"""Check the Flux data of the module files (#390, ADR 0012 points 3, 4 and 9.5).

Only modules with a `flux:` key are read. Under Flux a `kustomize` module is a Kustomization; a `helm`
or `keelson` module is one HelmRelease per `flux.releases` entry.

  F5  cross-kind edges (point 4). Flux `dependsOn` works only inside one kind, so an edge
      (`dependsOn` or `flux.after`) between the two kinds is not rendered. Each one must be in
      hack/flux_edges.yaml as {from, to, install, upgrade}: `from` waits for `to`, and the two
      reasons say why no gate is needed on install and on upgrade. A missing edge fails, and so
      does an entry that is not an edge.
  F6  release cover (point 3), for each `helm` and `keelson` module:
      - `flux.releases` is set, names are unique, the first name is the module name (its ArgoCD
        Application name), and `kinds: all` is used only with one release;
      - each kind the chart renders is in exactly one release. The kinds come from the component
        goldens (`keelson`) or from the cached chart, rendered as helm_check does (`helm`);
      - `keep` holds only kinds of its own release, and every kind of ALWAYS_KEEP that is there;
      - a HelmRelease in the rendered output has exactly these post-render patches: a delete patch
        for each kind of the other releases and a keep patch for each `keep` kind. The target of a
        patch is only a `kind`; `keep: all` is the kind `.*`. Any other patch fails: it could undo
        a keep. So does `commonMetadata`: Flux applies it after the patches, so it could add or undo
        a keep. With `instances`, the release name ends in `-<instance>`.

Without a cached chart a `helm` module prints SKIP, and fails with CI=true (run `make chart-cache`).

Usage:
  hack/check_flux_registry.py --rendered .cache/render [--modules DIR] [--golden DIR] [--edges FILE]
"""
import argparse
import os
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import helm_check  # noqa: E402
import rendered_modules  # noqa: E402

ALWAYS_KEEP = {"PersistentVolumeClaim", "StatefulSet", "Deployment", "Namespace", "Profile", "CustomResourceDefinition"}
KEEP = "helm.sh/resource-policy"


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def flux_kind(module: dict) -> str:
    return "Kustomization" if _dict(module.get("source")).get("type") == "kustomize" else "HelmRelease"


def load_modules(folder: pathlib.Path) -> dict:
    """name -> module, for every module file."""
    found = [_dict(yaml.safe_load(f.read_text())) for f in sorted(folder.glob("*.yaml"))]
    return {m.get("name"): m for m in found}


def cross_kind_edges(modules: dict, errors: list) -> set:
    """(from, to) of every edge of a ported module that leaves its Flux kind."""
    edges = set()
    for name, m in modules.items():
        if "flux" not in m:
            continue
        for to in [*(m.get("dependsOn") or []), *(_dict(m["flux"]).get("after") or [])]:
            if to not in modules:
                errors.append(f"F5 {name}: waits for {to}, which is not a module")
            elif flux_kind(m) != flux_kind(modules[to]):
                edges.add((name, to))
    return edges


def check_edges(modules: dict, table, errors: list) -> int:
    """F5. Returns the cross-kind edges found."""
    edges, listed = cross_kind_edges(modules, errors), set()
    if not isinstance(table, list) or not all(isinstance(e, dict) for e in table):
        errors.append("F5 the edge table is not a list of {from, to, install, upgrade} entries")
        table = []
    for e in table:
        edge = (e.get("from"), e.get("to"))
        where = f"{edge[0]} after {edge[1]}"
        if edge in listed:
            errors.append(f"F5 {where}: listed twice")
        listed.add(edge)
        for key in ("install", "upgrade"):
            if not (isinstance(e.get(key), str) and e[key].strip()):
                errors.append(f"F5 {where}: no {key} reason")
        if edge not in edges:
            errors.append(f"F5 {where}: stale entry, the module files have no such cross-kind edge")
    for a, b in sorted(edges - listed):
        errors.append(f"F5 {a} after {b}: cross-kind edge is not in the edge table; add it with an install and an upgrade reason")
    return len(edges)


def component_kinds(component: str, golden: pathlib.Path, errors: list) -> set:
    """Every kind in the goldens whose values set `component: <component>`."""
    kinds = set()
    for values in sorted(golden.glob("*/values.yaml")):
        if component and _dict(yaml.safe_load(values.read_text())).get("component") == component:
            expected = values.with_name("expected.yaml")
            render = rendered_modules.read_text(expected, expected.read_text())
            errors += [f"F6 {e}" for e in render.errors]
            kinds |= {doc.get("kind") for _, doc in render.resources}
    return kinds


def chart_kinds(name: str, module: dict, rendered: pathlib.Path, cache: pathlib.Path, errors: list):
    """Every kind the module's cached chart renders, over its Applications. None: skipped, no cached chart."""
    kinds, helm = set(), _dict(module["source"].get("helm"))
    for where, app, src, namespace in helm_check.chart_apps(rendered):
        if (src["repoURL"].rstrip("/"), src["chart"]) != (str(helm.get("repo")).rstrip("/"), helm.get("chart")):
            continue
        tgz = helm_check.cache_file(cache, src["chart"], str(src.get("targetRevision")))
        if not tgz.exists():
            if os.environ.get("CI") == "true":
                errors.append(f"F6 {name}: {tgz} missing; run 'make chart-cache' (CI=true needs the chart)")
            else:
                print(f"SKIP flux-registry: F6 {name}: {tgz} missing; run 'make chart-cache'")
            return None
        settings = _dict(src.get("helm"))
        rc, out = helm_check.render_chart(tgz, settings.get("releaseName") or app, namespace, settings.get("valuesObject"))
        if rc:
            errors.append(f"F6 {name}: {where}: helm template fails: {out.strip()}")
            continue
        render = rendered_modules.read_text(where, out)
        errors += [f"F6 {name}: {e}" for e in render.errors]
        kinds |= {doc.get("kind") for _, doc in render.resources}
    return kinds


def check_releases(name: str, module: dict, rendered, errors: list) -> list:
    """F6 on the module file. `rendered` holds the kinds the chart renders, or None when that is not known.
    Returns the module's releases, or [] when their shape is wrong."""
    releases = _dict(module["flux"]).get("releases")
    if not (isinstance(releases, list) and releases and all(isinstance(r, dict) for r in releases)):
        errors.append(f"F6 {name}: flux.releases is missing or is not a list of {{name, kinds, keep}} entries")
        return []
    bad = [f"F6 {name}: release {r.get('name')}: {key} must be all or a list of kinds" for r in releases
           for key in ("kinds", "keep") if r.get(key) != "all" and not (
               isinstance(r.get(key), list) and all(isinstance(k, str) for k in r[key]) and (r[key] or key == "keep"))]
    names = [r.get("name") for r in releases]
    unnamed = [i for i, n in enumerate(names) if not (isinstance(n, str) and n)]
    bad += [f"F6 {name}: flux.releases[{i}] has no name, or its name is not a string" for i in unnamed]
    if not unnamed and len(set(names)) != len(names):
        bad.append(f"F6 {name}: release names are not unique: {names}")
    if 0 not in unnamed and names[0] != name:
        bad.append(f"F6 {name}: the first release must be named {name}, got {names[0]}")
    if len(releases) > 1 and any(r.get("kinds") == "all" for r in releases):
        bad.append(f"F6 {name}: kinds: all is allowed only with one release")
    if bad:
        errors += bad
        return []
    for kind in sorted((rendered or set()).union(*(r["kinds"] for r in releases if r["kinds"] != "all"))):
        holders = [r["name"] for r in releases if r["kinds"] == "all" or kind in r["kinds"]]
        if len(holders) != 1:
            errors.append(f"F6 {name}: kind {kind} is in {'no release' if not holders else 'more than one release: ' + ', '.join(holders)}")
    for r in releases:
        listed = set() if r["keep"] == "all" else set(r["keep"])
        held = set(r["kinds"]) if r["kinds"] != "all" else listed if rendered is None else rendered
        keep = held if r["keep"] == "all" else listed
        for kind in sorted(keep - held):
            errors.append(f"F6 {name}: release {r['name']} keeps {kind}, a kind it does not hold")
        for kind in sorted(held & ALWAYS_KEEP - keep):
            errors.append(f"F6 {name}: release {r['name']} holds {kind} and must keep it")
    return releases


def patch_action(entry: dict) -> tuple:
    """("delete" or "keep", kind) of a post-render patch, or (None, None) for any other patch."""
    target = entry.get("target")
    try:
        patch = _dict(yaml.safe_load(str(entry.get("patch", ""))))
    except yaml.YAMLError:
        patch = {}
    if not isinstance(target, dict) or set(target) != {"kind"}:
        return None, None
    if patch.get("$patch") == "delete":
        return "delete", target["kind"]
    body = {k: v for k, v in patch.items() if k not in ("apiVersion", "kind")}
    meta = {k: v for k, v in _dict(body.get("metadata")).items() if k != "name"}
    if set(body) == {"metadata"} and meta == {"annotations": {KEEP: "keep"}}:
        return "keep", target["kind"]
    return None, None


def check_rendered(render, releases: dict, modules: dict, errors: list) -> int:
    """F6 on every rendered HelmRelease. `releases` maps a module to its flux.releases. Returns the count."""
    groups = {}
    for m in render.modules:
        if m.kind == "HelmRelease":
            groups.setdefault((m.file, m.module, m.instance), []).append(m)
    for (file, name, instance), found in groups.items():
        where = f"F6 {pathlib.Path(file).name}"
        if "flux" not in modules.get(name, {}) or flux_kind(modules[name]) != "HelmRelease":
            errors += [f"{where}:{m.name}: {name} is not a helm or keelson module with a flux: key" for m in found]
            continue
        if not releases.get(name):
            continue  # check_releases reported it
        want = {r["name"] + (f"-{instance}" if instance else ""): r for r in releases[name]}
        got = sorted(m.name for m in found)
        if got != sorted(want):
            errors.append(f"{where}: module {name} renders HelmReleases {got}, the module file has {sorted(want)}")
        for m in found:
            if m.name not in want:
                continue
            release, actions = want[m.name], {"delete": set(), "keep": set()}
            if m.source.raw.get("commonMetadata"):
                errors.append(f"{where}:{m.name}: commonMetadata is set; Flux applies it after the patches, so it can change what is kept")
            for i, p in enumerate(m.patches):
                action, kind = patch_action(p)
                if action:
                    actions[action].add(kind)
                else:
                    errors.append(f"{where}:{m.name}: patch {i} is not a delete or a keep patch whose target is only a kind")
            others = {k for r in releases[name] if r is not release for k in r["kinds"]}
            for action, kinds in (("delete", others), ("keep", {".*"} if release["keep"] == "all" else set(release["keep"]))):
                if actions[action] != kinds:
                    errors.append(f"{where}:{m.name}: {action} patches cover {sorted(actions[action], key=str)}, want {sorted(kinds)}")
    return sum(map(len, groups.values()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rendered", type=pathlib.Path, required=True)
    ap.add_argument("--modules", type=pathlib.Path, default=pathlib.Path("charts/keelson/modules"))
    ap.add_argument("--golden", type=pathlib.Path, default=pathlib.Path("tests/golden"))
    ap.add_argument("--edges", type=pathlib.Path, default=pathlib.Path("hack/flux_edges.yaml"))
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/charts"))
    a = ap.parse_args()
    render = rendered_modules.read(a.rendered) if a.rendered.exists() else rendered_modules.Render()
    if not render.files:
        sys.exit(f"flux-registry: no rendered file in {a.rendered}; run 'make golden-check' first")
    modules = load_modules(a.modules)
    if not modules:
        sys.exit(f"flux-registry: no module file in {a.modules}")
    errors = [f"F6 {e}" for e in render.errors]
    edges = check_edges(modules, yaml.safe_load(a.edges.read_text()), errors)
    print(f"F5 checked {edges} cross-kind edge(s) in {sum('flux' in m for m in modules.values())} ported module(s)")

    ported = {n: m for n, m in modules.items() if "flux" in m and flux_kind(m) == "HelmRelease"}
    releases, checked = {}, 0
    for name, m in ported.items():
        source = _dict(m.get("source"))
        kinds = (chart_kinds(name, m, a.rendered, a.cache, errors) if source.get("type") == "helm"
                 else component_kinds(source.get("component"), a.golden, errors))
        releases[name] = check_releases(name, m, kinds, errors)
        if kinds is None:
            continue
        if not kinds:
            errors.append(f"F6 {name}: no golden scenario renders its {'chart' if source.get('type') == 'helm' else 'component'}, "
                          "so its kinds were not checked")
            continue
        checked += 1
        print(f"F6 {name}: {len(releases[name])} release(s), {len(kinds)} kind(s): {', '.join(sorted(kinds))}")
    if ported and not checked:
        errors.append(f"F6 checked no module, but {len(ported)} helm or keelson module(s) have a flux: key")
    rendered = check_rendered(render, releases, modules, errors)
    print(f"F6 checked {checked} module(s) and {rendered} rendered HelmRelease(s)")
    for e in errors:
        print(f"FAIL {e}")
    print(f"flux-registry: {len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
