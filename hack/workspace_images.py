#!/usr/bin/env python3
"""Print the notebook image that upstream's test Workspace starts (#276), for kind-up to pre-pull.

Builds the workspace-kinds module's `source.path` (from <tree>/charts/keelson/modules/) with `kubectl kustomize`
($KUBECTL; not kustomize_check.py's pinned kustomize: kind-up needs only kubectl; the module's patches only
delete objects, so they are skipped). For each Workspace in upstream's tests/workspace.test.kubeflow-user-example-com.yaml
it prints `image: <ref>` (for prepull.sh's manifest_images) of the option it selects: WorkspaceKind `spec.kind`,
option `podTemplate.options.imageConfig`, then `imageConfig.values[id].spec.image`. No tag is hard-coded.
An option's `redirect` is not followed: upstream's jupyterlab sample WorkspaceKind says "users must
explicitly update their Workspace via the API to apply redirects". hack/list_images.py workspacekind_images()
lists every option, so the lookup is its own. Exits 2 with a message when anything is missing.
Usage: hack/workspace_images.py --tree <repo dir> --upstream <.cache/upstream/<tag>>
"""
import argparse
import os
import pathlib
import subprocess
import sys

import yaml

class Missing(Exception):
    pass


def selected_images(kind_docs, workspaces) -> list:
    """The image of the imageConfig option each Workspace selects, distinct and sorted."""
    kinds = {d["metadata"]["name"]: d for d in kind_docs if isinstance(d, dict) and d.get("kind") == "WorkspaceKind"}
    images = set()
    for ws in (w for w in workspaces if isinstance(w, dict) and w.get("kind") == "Workspace"):
        spec = ws.get("spec") or {}
        kind, option = spec.get("kind"), ((spec.get("podTemplate") or {}).get("options") or {}).get("imageConfig")
        options = ((((kinds.get(kind) or {}).get("spec") or {}).get("podTemplate") or {}).get("options") or {})
        found = [v["spec"]["image"] for v in (options.get("imageConfig") or {}).get("values") or []
                 if v.get("id") == option and isinstance((v.get("spec") or {}).get("image"), str)]
        if not found:
            raise Missing(f"Workspace {ws['metadata']['name']} selects imageConfig '{option}' of WorkspaceKind "
                          f"'{kind}', which the module's build does not have")
        images.add(found[0])
    if not images:
        raise Missing("no Workspace in the test fixture")
    return sorted(images)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tree", required=True, type=pathlib.Path)
    p.add_argument("--upstream", required=True, type=pathlib.Path)
    a = p.parse_args(argv)
    try:
        module = yaml.safe_load((a.tree / "charts/keelson/modules/workspace-kinds.yaml").read_text())
        path = a.upstream / module["source"]["path"]
        r = subprocess.run([os.environ.get("KUBECTL", "kubectl"), "kustomize", str(path)], capture_output=True, text=True)
        if r.returncode:
            raise Missing(f"kubectl kustomize {path} failed: {r.stderr.strip()}")
        images = selected_images(yaml.safe_load_all(r.stdout), yaml.safe_load_all(
            (a.upstream / "tests/workspace.test.kubeflow-user-example-com.yaml").read_text()))
    except (Missing, OSError, KeyError, TypeError, AttributeError, yaml.YAMLError) as e:
        print(f"workspace_images: {e}", file=sys.stderr)
        return 2
    print("".join(f"image: {i}\n" for i in images), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
