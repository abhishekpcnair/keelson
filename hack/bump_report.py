#!/usr/bin/env python3
"""Print the mechanical /upstream-bump checks for two upstream tags as one Markdown report (#282).

Usage:
  hack/bump_report.py <old-tag> <new-tag> [--cache .cache/upstream] [--chart charts/keelson]
                      [--golden-diff <file>]

Reads .cache/upstream/<tag> for both tags (`make upstream-cache TAG=<tag>`). Sections follow
.claude/commands/upstream-bump.md:
  2   added and removed resources in example/kustomization.yaml
  4   each kustomize module's source.path, at both tags
  5   KIND_VERSION, the KIND_NODE_IMAGE image (either line form, #284) and the kind cluster config
  5a  each ignoreDifferences resource in its module's build at the new tag (needs the pinned
      kustomize; skipped without it)
  5d  the ml_metadata_store_server image tag
  5e  the `pip install` line of tests/trainer_test.sh
  5f  the kfp and kfp-kubernetes pins, and the default jupyter-scipy image of the Workspaces sample
With --golden-diff, it also lists every changed line of a unified diff of tests/golden that is not
a `targetRevision:` line. The report is information for the bump PR: a change is not a failure.
Exit 0 with the report; exit 2 when a tag is not cached.
"""
import argparse
import difflib
import os
import pathlib
import re
import shutil
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import kustomize_run  # noqa: E402
from kustomize_check import VersionError, check_version  # noqa: E402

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
    for f in sorted((chart / "modules").glob("*.yaml")):
        doc = yaml.safe_load(f.read_text()) or {}
        src = doc.get("source") or {}
        if src.get("type", "kustomize") == "kustomize" and src.get("path"):
            yield f.name, src["path"], doc.get("ignoreDifferences") or []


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
    kustomize = os.environ.get("KUSTOMIZE", "kustomize")
    if not shutil.which(kustomize):
        return out + ["- skipped: kustomize not found"]
    try:
        check_version(n)   # the pinned kustomize, as make kustomize-check uses
    except (VersionError, OSError) as e:
        return out + [f"- skipped: {e}"]
    for name, path, entries in modules(chart):
        if not entries:
            continue
        r = kustomize_run.build(kustomize, str(n / path))
        if r.returncode:
            out.append(f"- `{name}`: build of `{path}` fails: {(r.stderr.strip().splitlines() or ['no output'])[-1]}")
            continue
        built = {(d.get("kind"), (d.get("metadata") or {}).get("name"), (d.get("metadata") or {}).get("namespace"))
                 for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)}
        for e in entries:
            # An entry without a namespace matches the resource in any namespace (ArgoCD does the same).
            if not any(k == e.get("kind") and nm == e.get("name") and (not e.get("namespace") or ns == e["namespace"])
                       for k, nm, ns in built):
                where = f" in {e['namespace']}" if e.get("namespace") else ""
                out.append(f"- `{name}`: {e.get('kind')}/{e.get('name')}{where} not in the build")
    return out if len(out) > 1 else out + ["- every resource is in its build"]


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


def golden_lines(diff: str):
    """Changed lines of a unified diff that are not `targetRevision:` lines."""
    return [line for line in diff.splitlines()
            if line[:1] in ("+", "-") and not line.startswith(("+++ ", "--- "))
            and not re.match(r"^[+-]\s*targetRevision:\s", line)]


def report(cache, chart, old, new, golden_diff=None):
    o, n = cache / old, cache / new
    out = [f"## Upstream bump report: {old} → {new}", ""]
    for part in (step_2(o, n, old, new), step_4(o, n, old, new, chart), step_5(o, n, old, new),
                 step_5a(n, new, chart), step_5d_e_f(o, n, old, new)):
        out += part + [""]
    if golden_diff is not None:
        rest = golden_lines(golden_diff)
        out += ["### Golden diff", "- only `targetRevision` lines change" if not rest else
                f"- {len(rest)} changed line(s) other than `targetRevision`:", *(f"  - `{x}`" for x in rest[:50])]
    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--cache", type=pathlib.Path, default=pathlib.Path(".cache/upstream"))
    ap.add_argument("--chart", type=pathlib.Path, default=pathlib.Path("charts/keelson"))
    ap.add_argument("--golden-diff", type=pathlib.Path)
    a = ap.parse_args(argv)
    for t in (a.old, a.new):
        if not (a.cache / t).is_dir():
            print(f"bump_report: {a.cache / t} missing; run 'make upstream-cache TAG={t}'", file=sys.stderr)
            return 2
    print(report(a.cache, a.chart, a.old, a.new, a.golden_diff.read_text() if a.golden_diff else None), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
