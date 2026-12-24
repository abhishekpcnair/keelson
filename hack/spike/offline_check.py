#!/usr/bin/env python3
"""SPIKE (#369): the Flux objects build the same workloads as the Argo CD Applications, checked offline.

Usage: offline_check.py OUT_DIR UPSTREAM_DIR SCHEMA_DIR     (needs flux, kustomize, helm, kubeconform)

1. Copy only what source-controller would put in the artifact: the sparse-checkout directories, minus its default
   ignore patterns (*.png, *.zip, .github/, ...).
2. For each Kustomization, `flux build kustomization --dry-run` (the controller's own build code) and compare
   object by object with the Argo render: `kustomize build` plus the Application's own patches, or `helm template`.
   Allowed differences, and only these: Flux's two owner labels, Prune=false -> prune: disabled, and an empty
   Secret stringData value that the CLI (not the controller) prints as null. The last one is printed.
3. kubeconform every generated Flux object against the CRD schemas of the Flux release.
"""
import difflib
import fnmatch
import pathlib
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from argo2flux import KEEP, OPTS, WAVE, build_objs, component_objs, docs  # noqa: E402

out, upstream, schemas = map(pathlib.Path, sys.argv[1:4])
IGNORED = ["*.jpg", "*.jpeg", "*.gif", "*.png", "*.wmv", "*.flv", "*.tar.gz", "*.zip", ".goreleaser.yml", ".sops.yaml",
           ".flux.yaml", ".git", ".gitignore", ".gitmodules", ".gitattributes", ".github", ".circleci", ".travis.yml",
           ".gitlab-ci.yml", "appveyor.yml", ".drone.yml", "cloudbuild.yaml", "codeship-services.yml", "codeship-steps.yml"]


def norm(objs, flux):
    res = {}
    for o in objs:
        md = o["metadata"]
        ann, lab = md.get("annotations") or {}, md.get("labels") or {}
        if flux:
            for k in ("name", "namespace"):
                assert lab.pop(f"kustomize.toolkit.fluxcd.io/{k}", None), f"no Flux owner label on {md['name']}"
            if ann.pop(KEEP, None) == "disabled":
                ann["keep"] = "yes"
        else:
            ann.pop(WAVE, None)
            if "Prune=false" in ann.pop(OPTS, ""):
                ann["keep"] = "yes"
        for k, v in (("annotations", ann), ("labels", lab)):
            if v:
                md[k] = v
            else:
                md.pop(k, None)
        if flux and o["kind"] == "Secret":
            for f, v in (o.get("stringData") or {}).items():
                if v is None:   # the CLI's SOPS masking (internal/build maskSopsData) prints "" as null; the controller does not mask
                    print(f"note {md['name']}.stringData.{f}: null from `flux build`, read as an empty string")
                    o["stringData"][f] = ""
        key = (o["apiVersion"], o["kind"], md.get("namespace", ""), md["name"])
        assert key not in res, f"duplicate {key}"
        res[key] = yaml.safe_dump(o, sort_keys=True)
    return res


def flux_build(k, src):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
        yaml.safe_dump(k, f)
        f.flush()
        r = subprocess.run(["flux", "build", "kustomization", k["metadata"]["name"], "--dry-run", "--kustomization-file",
                            f.name, "--path", str(src / k["spec"]["path"])], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"flux build {k['metadata']['name']}: {r.stderr}")
    return docs(r.stdout)


ks = {k["metadata"]["name"]: k for k in docs((out / "artifact/cluster/kustomizations.yaml").read_text())}
sources = docs((out / "artifact/cluster/sources.yaml").read_text())
bad, total = 0, 0
with tempfile.TemporaryDirectory() as t:
    git = pathlib.Path(t) / "git"
    for d in next(s for s in sources if s["kind"] == "GitRepository")["spec"]["sparseCheckout"]:
        shutil.copytree(upstream / d, git / d, symlinks=True,
                        ignore=lambda _, names: [n for n in names if any(fnmatch.fnmatch(n, p) for p in IGNORED)])
    for f in sorted((out / "argo").glob("*.yaml")):
        app = docs(f.read_text())[0]
        name, src = app["metadata"]["name"], app["spec"]["source"]
        if "path" in src:
            want = norm(build_objs(upstream, src["path"], src.get("kustomize", {}).get("patches", [])), False)
            got = norm(flux_build(ks[name], git), True)
        else:
            want = norm(component_objs(app), False)
            parts = [k for n, k in ks.items() if n == name or n.startswith(name + "-wave")]
            got = norm([o for k in parts for o in flux_build(k, out / "artifact")], True)
            if any(k[1] == "HelmRelease" for k in got):
                print(f"skip {name}: a HelmRelease renders in the cluster")
                continue
        diff = []
        for key in sorted(set(want) | set(got)):
            diff += difflib.unified_diff(want.get(key, "").splitlines(), got.get(key, "").splitlines(),
                                         f"argo {key}", f"flux {key}", lineterm="", n=1)
        kept = sum("keep: 'yes'" in v for v in got.values())
        total += len(got)
        print(f"{'ok  ' if not diff else 'DIFF'} {name}: {len(want)} Argo objects, {len(got)} Flux objects, {kept} never pruned")
        if diff:
            bad = 1
            print("\n".join(diff[:80]))
print(f"{total} objects compared")
files = [out / "root.yaml", *sorted((out / "artifact/cluster").glob("*.yaml")), *sorted((out / "artifact/components").glob("*/helmrelease.yaml"))]
if not shutil.which("kubeconform"):
    print("no kubeconform here: e2e.sh validates the Flux objects with a strict server-side dry run instead")
    sys.exit(bad)
r = subprocess.run(["kubeconform", "-strict", "-summary", "-schema-location",
                    str(schemas) + "/{{ .ResourceKind }}{{ .KindSuffix }}.json", *map(str, files)],
                   capture_output=True, text=True)
print(r.stdout + r.stderr, end="")
sys.exit(bad or r.returncode)
