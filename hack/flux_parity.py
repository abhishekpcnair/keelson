#!/usr/bin/env python3
"""Prove that each Flux golden scenario equals its ArgoCD twin (#389, ADR 0012 point 9.3).

kustomize-check and helm-check skip a Flux scenario that names a twin (tests/golden/<name>/twin). This
gate proves the claim: both values.yaml files are equal apart from `gitops.engine` and `gitops.flux`, and
the module records of both expected.yaml files (hack/rendered_modules.py) match. Records are matched by
module and instance label. These differences are allowed, and no others:

  1. the keep annotation of a keep patch (same position, target and rest of the patch; same keep kinds)
  2. the ignore encoding: `.webhooks[].x` and `/webhooks/0/x` are the same field. Only there does index 0
     stand for every item: kustomize_check.py proves that such a target has exactly one webhook
  3. `order`: a wave on ArgoCD, nothing on Flux
  4. `edges`: ArgoCD has none, so they are checked against the module files. The edges of a record are the
     records of the same kind whose module is in `dependsOn` or `flux.after`
  5. `namespace` of a Kustomization: unset on Flux, set on ArgoCD. kustomize_check.py's Flux namespace guard
     proves that the twin's build leaves nothing for ArgoCD to place
  6. `patches` and `keep` of a HelmRelease (check_flux_registry.py F6 checks them), and one Application
     against several HelmReleases
  7. the release name of a HelmRelease that is not named as the Application (F6 again)

A setting that changes the build and has no counterpart on the other engine fails: a port issue rules on it.
`images` is not allowed on either side, equal or not.

Parity does not read every field. These gates cover the rest:
  check_rules.py R1 to R5          repos, pins, sync wave, patch headers, images and `valuesFrom`, on both engines
  check_rules.py F1 and F2         `prune`, `deletionPolicy`, `wait`, `force`, `postBuild`, `retryInterval`, `timeout`;
                                   install and upgrade strategy, `storageNamespace`
  check_rules.py F3 and F4         the source objects and their names; `dependsOn` targets and cycles
  check_flux_registry.py F5, F6    cross-kind edges; post-render patches and `commonMetadata` of a HelmRelease
  kustomize_check.py               the namespace guard (5), and each ignore pointer against the upstream build
No gate reads the others, such as `interval` or `suspend`: review them in the golden diff.

Usage:
  hack/flux_parity.py [--golden tests/golden] [--modules charts/keelson/modules]
"""
import argparse
import pathlib
import re
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rendered_modules as rm  # noqa: E402
from check_flux_registry import load_modules  # noqa: E402
from kustomize_check import twin_error  # noqa: E402

KEEP_KEYS = {"argocd": "argocd.argoproj.io/sync-options", "flux": "kustomize.toolkit.fluxcd.io/prune"}
KEEP_RES = {"argocd": rm.KEEP_RE, "flux": rm.FLUX_KEEP_RE}
FLUX_ONLY = ("commonMetadata", "components", "namePrefix", "nameSuffix")  # Kustomization fields that change the build
JQ_PATH = re.compile(r"(\.[A-Za-z_][A-Za-z0-9_]*(\[\]\??)*)+")
MISSING = object()


def diff(a, b, path="") -> list:
    """The paths at which two YAML values differ. Strict about types: 1 is not true."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [p for k in sorted({*a, *b}, key=str)
                for p in diff(a.get(k, MISSING), b.get(k, MISSING), f"{path}.{k}" if path else str(k))]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [p for i, (x, y) in enumerate(zip(a, b)) for p in diff(x, y, f"{path}[{i}]")]
    return [] if type(a) is type(b) and a == b else [path or "<all>"]


def without_engine(values: dict) -> dict:
    """The values without gitops.engine and gitops.flux, and without a `gitops` that is then empty."""
    gitops = {k: v for k, v in (values.get("gitops") or {}).items() if k not in ("engine", "flux")}
    return {**{k: v for k, v in values.items() if k != "gitops"}, **({"gitops": gitops} if gitops else {})}


def field_path(field: str) -> str:
    """One spelling for an ignored field. A plain jq path becomes a JSON pointer, and an "every item" step
    (`[]` in jq, a leading `/webhooks/0/` in a pointer) becomes `*`. Anything else matches only itself."""
    if JQ_PATH.fullmatch(field):
        return re.sub(r"\[\]\??", "/*", field.replace(".", "/"))
    return re.sub(r"^/webhooks/0/", "/webhooks/*/", field)


def ignored(module) -> set:
    return {(group, kind, name, field_path(f)) for group, kind, name, fields in module.ignore for f in fields}


def without_keep(patch: dict, engine: str):
    """(is a keep patch, the patch as it is compared). A keep patch is parsed and loses its keep annotation."""
    text = str(patch.get("patch", ""))
    if not KEEP_RES[engine].search(text):
        return False, patch
    body = yaml.safe_load(text)
    if isinstance(body, dict):
        ((body.get("metadata") or {}).get("annotations") or {}).pop(KEEP_KEYS[engine], None)
    return True, {**patch, "patch": body}


def compare_patches(app, ks) -> list:
    if len(app.patches) != len(ks.patches):
        return [f"patches: {len(ks.patches)} under Flux, {len(app.patches)} in the twin"]
    out = []
    for i, (a, k) in enumerate(zip(app.patches, ks.patches)):
        (a_keep, a_rest), (k_keep, k_rest) = without_keep(a, "argocd"), without_keep(k, "flux")
        if a_keep != k_keep:
            out.append(f"patches[{i}]: a keep patch {'only in the twin' if a_keep else 'only under Flux'}")
        else:
            out += [f"patches[{i}].{p}: differs from the twin" for p in diff(a_rest, k_rest)]
    return out


def compare_source(app, flux, fields) -> list:
    pairs = [(f, getattr(app.source, f), getattr(flux.source, f)) for f in fields]
    return [f"{f}: {k!r} under Flux, {a!r} in the twin" for f, a, k in pairs if a != k]


def check_images(*sides) -> list:
    """`images` is not allowed on either side, so equal settings fail too."""
    return [f"images: not allowed on either side (check_rules.py R5), but {m.kind} {m.name} sets it"
            for m in sides if "images" in m.source.kustomize]


def compare_kustomization(app, ks) -> list:
    out = compare_source(app, ks, ("repo", "revision", "path", "chart")) + compare_patches(app, ks) + check_images(app, ks)
    if set(app.keep) != set(ks.keep):
        out.append(f"keep: {ks.keep} under Flux, {app.keep} in the twin")
    if ignored(app) != ignored(ks):
        out.append(f"ignore: only under Flux {sorted(ignored(ks) - ignored(app), key=str)}, "
                   f"only in the twin {sorted(ignored(app) - ignored(ks), key=str)}")
    if ks.namespace is not None:
        out.append(f"namespace: a Kustomization must not set targetNamespace, got {ks.namespace!r}")
    if not app.namespace:
        out.append("namespace: the twin's Application has no destination namespace")
    if extra := sorted(set(app.source.kustomize) - {"patches", "images"}):
        out.append(f"kustomize: the twin sets {', '.join(extra)}, which Flux has no rendered counterpart for")
    if extra := [k for k in FLUX_ONLY if k in ks.source.raw]:
        out.append(f"kustomize: Flux sets {', '.join(extra)}, which the twin has no counterpart for")
    return out


def compare_releases(app, releases) -> list:
    out = check_images(app, *releases)
    if extra := sorted(set(app.source.raw.get("helm") or {}) - {"releaseName", "valuesObject"}):
        out.append(f"helm: the twin sets {', '.join(extra)}, which this check can't compare")
    if app.ignore:
        out.append("ignore: the twin ignores fields, and the reader gives no ignore rules for a HelmRelease")
    for hr in releases:
        found = compare_source(app, hr, ("repo", "chart", "version", "path"))
        if app.namespace != hr.namespace:
            found.append(f"namespace: {hr.namespace!r} under Flux, {app.namespace!r} in the twin")
        found += [f"values.{p}: differs from the twin" for p in diff(app.source.values, hr.source.values)]
        out += [f"HelmRelease {hr.name}: {f}" for f in found]
    named = next((hr for hr in releases if hr.name == app.name), None)
    if named is None:
        out.append(f"release: no HelmRelease is named {app.name}, as the twin's Application is")
    elif named.source.release != (want := app.source.release or app.name):
        out.append(f"release: releaseName is {named.source.release!r}, want {want!r}")
    return out


def compare_edges(record, records, registry) -> list:
    if record.module not in registry:
        return ["edges: no module file, so its edges can't be checked"]
    entry = registry[record.module]
    wanted = {*(entry.get("dependsOn") or []), *((entry.get("flux") or {}).get("after") or [])}
    want = {r.name for r in records if r.kind == record.kind and r.module in wanted}
    got = set(record.edges)
    return ([f"edges: {record.name} does not wait for {n}, but the module file asks for it" for n in sorted(want - got)]
            + [f"edges: {record.name} waits for {n}, which the module file does not ask for" for n in sorted(got - want, key=str)])


def by_module(modules) -> dict:
    out = {}
    for m in modules:
        out.setdefault((m.module, m.instance), []).append(m)
    return out


def compare_renders(argo, flux, registry) -> tuple:
    """(modules compared, errors) for the module records of a twin and of its Flux scenario."""
    errors, compared, apps, ported = [], 0, by_module(argo), by_module(flux)
    for key in sorted({*apps, *ported}, key=str):
        a, f = apps.get(key, []), ported.get(key, [])
        where = f"module {key[0]}" + (f" ({key[1]})" if key[1] else "")
        if key[0] is None:
            found = [f"{', '.join(m.name for m in a + f)} has no {rm.MODULE_LABEL} label"]
        elif not f:
            found = ["missing: the twin has it, the Flux scenario does not"]
        elif len(a) != 1:
            found = [f"{len(a)} Applications in the twin, want exactly one"]
        elif len(a[0].sources) != 1:
            found = [f"source: {len(a[0].sources)} sources in the twin, want exactly one"]
        elif {m.kind for m in f} != {want := "HelmRelease" if a[0].source.chart else "Kustomization"}:
            found = [f"kind: {sorted({m.kind for m in f})} under Flux, want {want}"]
        elif want == "HelmRelease":
            found, compared = compare_releases(a[0], f), compared + 1
        elif [m.name for m in f] != [a[0].name]:
            found = [f"name: {[m.name for m in f]} under Flux, {a[0].name} in the twin"]
        else:
            found, compared = compare_kustomization(a[0], f[0]), compared + 1
        found += [e for m in f for e in compare_edges(m, flux, registry)]
        errors += [f"{where}: {e}" for e in found]
    return compared, errors


def load_values(path: pathlib.Path) -> dict:
    return yaml.safe_load(path.read_text()) or {}


def check_scenario(folder: pathlib.Path, golden: pathlib.Path, registry: dict) -> tuple:
    """(modules compared, errors) for one Flux scenario."""
    twin = (folder / "twin").read_text().strip()
    if problem := twin_error(golden, twin):
        return 0, [problem]
    twin_values, values = golden / twin / "values.yaml", folder / "values.yaml"
    errors = [f"{f}: missing" for f in (twin_values, values, folder / "expected.yaml") if not f.is_file()]
    if errors:
        return 0, errors
    if not rm.is_flux(values):
        errors.append("values: gitops.engine is not flux, but the scenario has a twin file")
    errors += [f"values: {p} differs from twin {twin}"
               for p in diff(without_engine(load_values(twin_values)), without_engine(load_values(values)))]
    argo, flux = rm.read(golden / twin / "expected.yaml"), rm.read(folder / "expected.yaml")
    errors += argo.errors + flux.errors
    errors += [f"{m.kind} {m.name} belongs to the other engine" for r, engine in ((argo, "argocd"), (flux, "flux"))
               for m in r.modules if m.engine != engine]
    if errors:
        return 0, errors
    compared, errors = compare_renders(argo.modules, flux.modules, registry)
    return compared, errors + ([] if compared else ["no module compared"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden", type=pathlib.Path, default=pathlib.Path("tests/golden"))
    ap.add_argument("--modules", type=pathlib.Path, default=pathlib.Path("charts/keelson/modules"))
    a = ap.parse_args()
    if not any(a.golden.glob("*/values.yaml")):
        sys.exit(f"flux-parity: no golden scenario in {a.golden}")
    twins = sorted(a.golden.glob("*/twin"))
    if not twins:
        print("flux-parity: no Flux scenario yet")
        return 0
    registry, total, failed = load_modules(a.modules), 0, 0
    for t in twins:
        compared, errors = check_scenario(t.parent, a.golden, registry)
        total, failed = total + compared, failed + len(errors)
        for e in errors:
            print(f"FAIL {t.parent.name}: {e}")
    print(f"flux-parity: {len(twins)} scenarios, {total} modules compared, {failed} problem(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
