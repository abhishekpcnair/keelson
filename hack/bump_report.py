#!/usr/bin/env python3
"""Print the mechanical /upstream-bump checks for two upstream tags as one Markdown report (#282).

Usage:
  hack/bump_report.py <old-tag> <new-tag> [--cache .cache/upstream] [--chart charts/keelson]
                      [--golden-diff <file>] [--golden tests/golden]

Reads .cache/upstream/<tag> for both tags (`make upstream-cache TAG=<tag>`). Sections follow
.claude/commands/upstream-bump.md:
  2   added and removed resources in example/kustomization.yaml
  4   each kustomize module's source.path, at both tags
  5   KIND_VERSION, the KIND_NODE_IMAGE image (either line form, #284) and the kind cluster config
  5a  each ignoreDifferences resource in its module's build at the new tag (needs the pinned
      kustomize; skipped without it), then each `flux.ignore` target with its pointers and webhook
      count, and every object that is in other modules at the new tag (#400)
  5d  the ml_metadata_store_server image tag
  5e  the `pip install` line of tests/trainer_test.sh
  5f  the kfp and kfp-kubernetes pins, and the default jupyter-scipy image of the Workspaces sample
With --golden-diff, it also lists every changed line of a unified diff of tests/golden that is not
a `targetRevision:` line. In a Flux scenario (its values.yaml under --golden sets `gitops.engine: flux`)
the expected lines are the pin lines instead: the source name `keelson-upstream-<slug>` in the
GitRepository and in each `sourceRef`, and `ref.tag`, with the old tag removed and the new tag added.
The report is information for the bump PR: a change is not a failure.
Exit 0 with the report; exit 2 when a tag is not cached.
"""
import argparse
import difflib
import functools
import os
import pathlib
import re
import shutil
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import kustomize_run  # noqa: E402
from check_rules import pin_slug  # noqa: E402
from kustomize_check import KEEP_KINDS, VersionError, check_version, load_all, pointer_resolves  # noqa: E402
from rendered_modules import is_flux  # noqa: E402

KIND_SCRIPT = "tests/install_KinD_create_KinD_cluster_install_kustomize.sh"   # hack/lib/prereqs.sh
EXAMPLE = "example/kustomization.yaml"
TRAINER_TEST = "tests/trainer_test.sh"
KFP_WORKFLOW = ".github/workflows/pipeline_test.yaml"
WORKSPACE_KIND = "applications/workspaces/upstream/controller/samples/jupyterlab_v1beta1_workspacekind.yaml"
MLMD = re.compile(r"ml_metadata_store_server:([\w.-]+)")
NODE_IMAGE = (re.compile(r'^KIND_NODE_IMAGE="\$\{KIND_NODE_IMAGE:-([^}"]+)\}"', re.M),
              re.compile(r'^KIND_NODE_IMAGE="([^$"]+)"', re.M))


def read(tree: pathlib.Path, rel: str):
    p = tree / rel
    return p.read_text() if p.is_file() else None


def first(pattern, text, flags=re.M):
    m = re.search(pattern, text or "", flags)
    return m.group(1) if m else None


def node_image(text):
    for rx in NODE_IMAGE:
        m = rx.search(text or "")
        if m:
            return m.group(1)
    return None


def kind_config(text):
    """The cluster config upstream pipes into `kind create cluster`: an `echo "..." |` block (upstream-fact: 26.10.0)
    or a heredoc."""
    for rx in (r'^echo "\n(apiVersion: kind\.x-k8s\.io.*?)^"\s*\|\s*kind create cluster',
               r"kind create cluster[^\n]*<<\s*'?EOF'?\n(.*?)^EOF"):
        m = re.search(rx, text or "", re.S | re.M)
        if m:
            return m.group(1)
    return None


def compare(label, old, new, a, b):
    """One line: ok / changed / missing, for a value read at both tags."""
    if a is None or b is None:
        where = ", ".join(t for t, v in ((old, a), (new, b)) if v is None)
        return f"- **{label}:** missing at {where}"
    return f"- **{label}:** `{a}` (unchanged)" if a == b else f"- **{label}:** changed `{a}` → `{b}`"


def resources(text):
    data = yaml.safe_load(text or "") or {}
    return [str(r) for r in data.get("resources") or []]


def modules(chart: pathlib.Path):
    """(file name, source.path, module) of each kustomize module."""
    for f in sorted((chart / "modules").glob("*.yaml")):
        doc = yaml.safe_load(f.read_text()) or {}
        src = doc.get("source") or {}
        if src.get("type", "kustomize") == "kustomize" and src.get("path"):
            yield f.name, src["path"], doc


def kustomize_problem(tree):
    """Why the kustomize modules can't be built, or None."""
    if not shutil.which(os.environ.get("KUSTOMIZE", "kustomize")):
        return "kustomize not found"
    try:
        check_version(tree)   # the pinned kustomize, as make kustomize-check uses
    except (VersionError, OSError) as e:
        return str(e)
    return None


@functools.cache
def build(path: pathlib.Path):
    """(error or None, objects) of one kustomize build. Cached: two sections read the same builds."""
    r = kustomize_run.build(os.environ.get("KUSTOMIZE", "kustomize"), str(path))
    if r.returncode:
        return (r.stderr.strip().splitlines() or ["no output"])[-1], []
    return None, [d for d in load_all(r.stdout) if isinstance(d, dict)]


def ident(d):
    """(group, kind, namespace, name) of an object."""
    meta = d.get("metadata") or {}
    return str(d.get("apiVersion", "")).rpartition("/")[0], d.get("kind"), meta.get("namespace"), meta.get("name")


def step_2(o, n, old, new):
    a, b = resources(read(o, EXAMPLE)), resources(read(n, EXAMPLE))
    out = [f"### Step 2: `{EXAMPLE}`"]
    out += [f"- removed `{r}`" for r in a if r not in b] + [f"- added `{r}`" for r in b if r not in a]
    return out if len(out) > 1 else out + ["- no change"]


def step_4(o, n, old, new, chart):
    out = ["### Step 4: module `source.path`"]
    for name, path, _ in modules(chart):
        missing = [t for t, tree in ((old, o), (new, n)) if not (tree / path).is_dir()]
        if missing:
            out.append(f"- `{name}`: `{path}` missing at {', '.join(missing)}")
    return out if len(out) > 1 else out + ["- every path exists at both tags"]


def step_5(o, n, old, new):
    a, b = read(o, KIND_SCRIPT), read(n, KIND_SCRIPT)
    out = ["### Step 5: Kind", compare("KIND_VERSION", old, new, first(r'^KIND_VERSION="([^"]+)"', a), first(r'^KIND_VERSION="([^"]+)"', b)),
           compare("KIND_NODE_IMAGE", old, new, node_image(a), node_image(b))]
    ca, cb = kind_config(a), kind_config(b)
    if ca is None or cb is None:
        out.append(compare("kind cluster config", old, new, ca, cb))
    elif ca == cb:
        out.append("- **kind cluster config:** unchanged")
    else:
        diff = difflib.unified_diff(ca.splitlines(), cb.splitlines(), old, new, lineterm="")
        out += ["- **kind cluster config:** changed", "```diff", *diff, "```"]
    return out


def step_5a(n, new, chart):
    out = ["### Step 5a: `ignoreDifferences` resources at " + new]
    if problem := kustomize_problem(n):
        return out + [f"- skipped: {problem}"]
    for name, path, module in modules(chart):
        entries = module.get("ignoreDifferences") or []
        if not entries:
            continue
        error, docs = build(n / path)
        if error:
            out.append(f"- `{name}`: build of `{path}` fails: {error}")
            continue
        built = {(kind, nm, ns) for _, kind, ns, nm in map(ident, docs)}
        for e in entries:
            # An entry without a namespace matches the resource in any namespace (ArgoCD does the same).
            if not any(k == e.get("kind") and nm == e.get("name") and (not e.get("namespace") or ns == e["namespace"])
                       for k, nm, ns in built):
                where = f" in {e['namespace']}" if e.get("namespace") else ""
                out.append(f"- `{name}`: {e.get('kind')}/{e.get('name')}{where} not in the build")
    return out if len(out) > 1 else out + ["- every resource is in its build"]


def step_5a_flux(n, new, chart):
    """Each flux.ignore target at the new tag. `make kustomize-check` fails on what is marked CHECK here."""
    out = [f"### Step 5a: `flux.ignore` targets at {new}"]
    if problem := kustomize_problem(n):
        return out + [f"- skipped: {problem}"]
    for name, path, module in modules(chart):
        entries = (module.get("flux") or {}).get("ignore") or []
        error, docs = build(n / path) if entries else (None, [])
        if error:
            out.append(f"- `{name}`: build of `{path}` fails: {error}")
            continue
        for e in entries:
            target, paths, injected = e.get("target") or {}, e.get("paths") or [], e.get("injected") or []
            want = (target.get("group", ""), target.get("kind"), target.get("name"))
            found = [d for d in docs if (i := ident(d)) and (i[0], i[1], i[3]) == want]
            line = f"- `{name}`: {want[1]}/{want[2]}: "
            if len(found) != 1:
                out.append(line + f"**CHECK** found {len(found)} times in the build, want 1")
                continue
            if any(p.startswith("/webhooks/0/") for p in paths):
                hooks = len(found[0].get("webhooks") or [])
                line += f"{hooks} webhook(s)" + ("" if hooks == 1 else " **CHECK** `/webhooks/0/` needs exactly 1")
            else:
                line += "found"
            out.append(line)
            for p in paths:
                resolves = pointer_resolves(found[0], p)
                out.append(f"  - `{p}` {'resolves' if resolves else 'does not resolve'}" + (", listed in `injected`" if p in injected else "")
                           + (" **CHECK**" if resolves == (p in injected) else ""))
    return out if len(out) > 1 else out + ["- no module has `flux.ignore`"]


def module_objects(tree, tag, chart):
    """({object: modules that build it}, a line for each module that can't be built) at one tag. A module with
    source.platformPaths or source.optionPaths has the objects of every path."""
    index, missing = {}, []
    for name, path, module in modules(chart):
        src = module["source"]
        for p in dict.fromkeys([path, *(src.get("platformPaths") or {}).values(), *(src.get("optionPaths") or [])]):
            error, docs = build(tree / p) if (tree / p).is_dir() else ("no such path", [])
            if error:
                missing.append(f"- `{name}`: `{p}` not built at {tag}, so compare its objects by hand: {error}")
            for d in docs:
                index.setdefault(ident(d), set()).add(name.removesuffix(".yaml"))
    return index, missing


def step_moves(o, n, old, new, chart):
    """Objects whose set of modules differs between the tags. Objects that are new or gone are not listed."""
    out = ["### Objects that change module"]
    if problem := kustomize_problem(n):
        return out + [f"- skipped: {problem}"]
    (before, missing), (after, missing_new) = module_objects(o, old, chart), module_objects(n, new, chart)
    moved = sorted((k for k in before.keys() & after.keys() if before[k] != after[k]), key=str)
    for group, kind, ns, name in moved:
        a, b = (", ".join(f"`{m}`" for m in sorted(i[group, kind, ns, name])) for i in (before, after))
        out.append(f"- `{kind}{'.' + group if group else ''}` `{ns + '/' if ns else ''}{name}`: {a} → {b}"
                   + ("" if kind in KEEP_KINDS else " **CAN BE PRUNED**"))
    if any(k[1] not in KEEP_KINDS for k in moved):
        out.append("- **CAN BE PRUNED**: under Flux, the module that reconciles first can prune the object. "
                   "Add an upgrade note or a temporary keep patch.")
    return out + ([] if moved else ["- none in the modules that were built"]) + missing + missing_new


def step_5d_e_f(o, n, old, new):
    pip = r"^\s*((?:pip3?|python3 -m pip) install .*)$"
    kfp_a, kfp_b = read(o, KFP_WORKFLOW), read(n, KFP_WORKFLOW)
    pins = lambda t: re.findall(r'"?\b(kfp(?:-kubernetes)?(?:[<>=!~][^"\s]*)?)"?(?=\s|$)', t or "", re.M)  # noqa: E731
    return ["### Steps 5d to 5f: pins",
            compare("5d ml_metadata_store_server", old, new, mlmd(o), mlmd(n)),
            compare("5e trainer pip line", old, new, first(pip, read(o, TRAINER_TEST)), first(pip, read(n, TRAINER_TEST))),
            compare("5f kfp pins", old, new, " ".join(pins(kfp_a)) if kfp_a else None, " ".join(pins(kfp_b)) if kfp_b else None),
            compare("5f default Workspace image", old, new, first(r'^\s*default: "(jupyter-scipy:[^"]+)"', read(o, WORKSPACE_KIND)),
                    first(r'^\s*default: "(jupyter-scipy:[^"]+)"', read(n, WORKSPACE_KIND)))]


def mlmd(tree):
    """The distinct ml_metadata_store_server tags in the Kustomize tree, applications/pipeline/upstream
    (not the experimental helm/ payload), joined so that two tags in one release show."""
    tags = set()
    root = tree / "applications/pipeline/upstream"
    for f in sorted(root.rglob("*.yaml")) if root.is_dir() else []:
        tags.update(MLMD.findall(f.read_text()))
    return ", ".join(sorted(tags)) or None


def golden_lines(diff: str, old: str, new: str, golden: pathlib.Path):
    """(ArgoCD lines, Flux lines, Flux pin lines): the changed lines of a unified diff that are not pin lines, for
    each engine, and the number of Flux pin lines. ArgoCD's pin line is `targetRevision:`. Flux's are the source
    name and the tag, and only with the old tag on a removed line and the new tag on an added one."""
    argo, flux, pins, in_flux = [], [], 0, False
    flux_pins = {f"{sign}{line}" for sign, tag in (("-", old), ("+", new))
                 for line in (f"name: keelson-upstream-{pin_slug(tag)}", f"tag: {tag}")}
    for line in diff.splitlines():
        if line.startswith(("+++ ", "--- ")):
            if (path := line[4:].split("\t")[0]) != "/dev/null":
                in_flux = is_flux(golden / pathlib.PurePath(path).parent.name / "values.yaml")
        elif line[:1] in ("+", "-"):
            if in_flux and line[0] + line[1:].strip().replace('"', "") in flux_pins:
                pins += 1
            elif in_flux:
                flux.append(line)
            elif not re.match(r"^[+-]\s*targetRevision:\s", line):
                argo.append(line)
    return argo, flux, pins


def report(cache, chart, old, new, golden_diff=None, golden=pathlib.Path("tests/golden")):
    o, n = cache / old, cache / new
    out = [f"## Upstream bump report: {old} → {new}", ""]
    for part in (step_2(o, n, old, new), step_4(o, n, old, new, chart), step_5(o, n, old, new),
                 step_5a(n, new, chart), step_5a_flux(n, new, chart), step_moves(o, n, old, new, chart), step_5d_e_f(o, n, old, new)):
        out += part + [""]
    if golden_diff is not None:
        rest, flux, pins = golden_lines(golden_diff, old, new, golden)
        out += ["### Golden diff", "- only `targetRevision` lines change" if not rest else
                f"- {len(rest)} changed line(s) other than `targetRevision`:", *(f"  - `{x}`" for x in rest[:50])]
        out += [f"- Flux: {len(flux)} changed line(s) other than the pin lines:" if flux else
                "- Flux: only pin lines change" if pins else "- Flux: no line changes", *(f"  - `{x}`" for x in flux[:50])]
    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/upstream"))
    ap.add_argument("--chart", type=pathlib.Path, default=pathlib.Path("charts/keelson"))
    ap.add_argument("--golden-diff", type=pathlib.Path)
    ap.add_argument("--golden", type=pathlib.Path, default=pathlib.Path("tests/golden"))
    a = ap.parse_args(argv)
    for t in (a.old, a.new):
        if not (a.cache / t).is_dir():
            print(f"bump_report: {a.cache / t} missing; run 'make upstream-cache TAG={t}'", file=sys.stderr)
            return 2
    print(report(a.cache, a.chart, a.old, a.new, a.golden_diff.read_text() if a.golden_diff else None, a.golden), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
