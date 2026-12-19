#!/usr/bin/env python3
"""Find the Deployments whose running pods have no istio-proxy sidecar (#12, #143, #277).

Usage:
  kubectl get pods -A -o json | hack/sidecar_check.py <namespace>...

Reads a pod list (JSON) on stdin. Prints one line per Deployment, sorted: "<namespace>\t<name>".
Only pods in the namespaces given as arguments count; with no arguments, every pod counts.
`make status` (hack/status.sh) passes the namespaces labelled istio-injection=enabled. The smoke
tests use tests/e2e/lib/no_sidecar.py, a thin wrapper around deployments_without_sidecar().

The rule, in one place: a pod counts only if a ReplicaSet owns it, it is Running and not being
deleted, and it does not opt out of injection. Upstream opts out some pods in kubeflow on purpose
with sidecar.istio.io/inject: "false" (upstream-fact: at 26.10.0: kubeflow-pipelines-profile-controller,
metadata-envoy-deployment, poddefaults-webhook-deployment). The sidecar may be a regular container
or a native sidecar (an init container).
"""
import json
import sys

OPT_OUT = "sidecar.istio.io/inject"


def missing(pods, namespaces=None):
    """Return the sorted (namespace, deployment) pairs whose counted pods have no sidecar."""
    found = set()
    for p in pods.get("items", []):
        meta = p.get("metadata") or {}
        owners = meta.get("ownerReferences") or [{}]
        if owners[0].get("kind") != "ReplicaSet" or (p.get("status") or {}).get("phase") != "Running":
            continue
        if meta.get("deletionTimestamp"):
            continue
        ns = meta.get("namespace") or ""
        if namespaces is not None and ns not in namespaces:
            continue
        if "false" in ((meta.get("labels") or {}).get(OPT_OUT), (meta.get("annotations") or {}).get(OPT_OUT)):
            continue
        spec = p.get("spec") or {}
        containers = [c.get("name") for c in (spec.get("containers") or []) + (spec.get("initContainers") or [])]
        if "istio-proxy" not in containers:
            # A ReplicaSet is named <deployment>-<pod-template-hash>.
            found.add((ns, owners[0]["name"].rsplit("-", 1)[0]))
    return sorted(found)


def deployments_without_sidecar(pods):
    """Return the sorted, unique Deployment names (any namespace) whose pods have no sidecar."""
    return sorted({name for _, name in missing(pods)})


def main(argv):
    try:
        pods = json.load(sys.stdin)
        if not isinstance(pods.get("items"), list):
            raise TypeError("items is not a list")
    except (ValueError, AttributeError, TypeError) as e:
        print(f"sidecar_check: stdin is not a pod list: {e}", file=sys.stderr)
        return 2
    for ns, name in missing(pods, set(argv) if argv else None):
        print(f"{ns}\t{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
