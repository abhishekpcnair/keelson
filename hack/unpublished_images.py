"""Upstream images that the build references but no registry serves (#179).

The release scans every image a module can reference (hack/list_images.py, hack/sbom.sh).
An image in UNPUBLISHED is not scanned, because no registry serves it. It is listed under
`unpublished` in images.json instead. An entry is allowed only while its workload cannot
run a pod by default, and check() proves that on every build:
  - present:    the named workload is in its module's build and uses the image;
  - only there: no other pod template, in any module of the run, uses the image;
  - dormant:    the pod has no nodeName, and every required nodeSelectorTerm holds the
                recorded match expression (same key, operator and values). Terms are ORed,
                so one term without it would let the pod schedule. Extra expressions in a
                term are ANDed, so they are allowed.
"Matches no node by default" is a claim about Kubernetes, Kind and AKS: none of them sets the
recorded node label, and Keelson sets no node labels. check() cannot prove that part.

Every entry needs its own issue and an Advisor approval comment on that issue. Remove an
entry when upstream publishes the image (list_images.py --resolve-digests prints a NOTE).
"""

UNPUBLISHED = {
    "kserve/kserve-kernelcachenode-agent:v0.21.0": {
        "module": "kserve",
        "workload": "DaemonSet/kserve-kernelcachenode-agent",
        "requiredNodeAffinity": {"key": "serving.kserve.io/kernelcache-agent", "operator": "In", "values": ["disabled"]},
        "issue": 179,
    },
}

CONTAINER_LISTS = ("containers", "initContainers", "ephemeralContainers")


def reason(image: str, table=UNPUBLISHED) -> str:
    """The images.json `unpublished` value for an entry."""
    e = table[image]
    return f"{e['module']} {e['workload']}: not published by upstream; workload dormant (#{e['issue']})"


def pod_specs(node):
    """Every dict under `node` that has a container list (a pod spec)."""
    if isinstance(node, dict):
        if any(isinstance(node.get(k), list) for k in CONTAINER_LISTS):
            yield node
        for v in node.values():
            yield from pod_specs(v)
    elif isinstance(node, list):
        for v in node:
            yield from pod_specs(v)


def uses(spec: dict, image: str) -> bool:
    return any(isinstance(c, dict) and c.get("image") == image for k in CONTAINER_LISTS for c in spec.get(k) or [])


def dormancy_errors(where: str, spec: dict, expr: dict):
    if spec.get("nodeName"):
        return [f"{where}: sets nodeName {spec['nodeName']!r}"]
    required = (((spec.get("affinity") or {}).get("nodeAffinity") or {})
                .get("requiredDuringSchedulingIgnoredDuringExecution") or {})
    node_terms = required.get("nodeSelectorTerms") or []
    if not node_terms:
        return [f"{where}: no required node affinity, so the pod can schedule"]
    return [f"{where}: nodeSelectorTerms[{i}] lacks the recorded expression {expr}, so the pod can schedule"
            for i, t in enumerate(node_terms)
            if not any(m == expr for m in (t or {}).get("matchExpressions") or [])]


def check(builds: dict, table=UNPUBLISHED):
    """Errors for each entry. `builds` maps each module of the run to its parsed build (with
    Keelson's patches). An entry whose module is not in the run is checked only for "only there"."""
    errors = []
    for image, e in table.items():
        fix = f"(#{e['issue']}; update hack/unpublished_images.py)"
        found = False
        for module, docs in builds.items():
            for d in docs:
                if not isinstance(d, dict):
                    continue
                name = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
                specs = [s for s in pod_specs(d) if uses(s, image)]
                if not specs:
                    continue
                if module == e["module"] and name == e["workload"]:
                    found = True
                    for s in specs:
                        errors += [f"{x} {fix}" for x in dormancy_errors(
                            f"{module} {name}: unpublished image {image}", s, e["requiredNodeAffinity"])]
                else:
                    errors.append(f"{module} {name} also uses unpublished image {image} {fix}")
        if e["module"] in builds and not found:
            errors.append(f"{e['module']}: {e['workload']} does not use {image}; the entry is stale, remove it {fix}")
    return errors
