#!/usr/bin/env python3
# Reads the live Flux Kustomizations and HelmReleases (`kubectl get ... -o json`) on stdin. Prints a
# table of first-success times, then exits 1 if an object first succeeded before one of its
# dependsOn dependencies did (#391, ADR 0012 point 12).
# First success of a Kustomization: the earliest firstReconciled among its status.history entries
# whose lastReconciledStatus is ReconciliationSucceeded. Of a HelmRelease: the earliest
# firstDeployed among its status.history releases that Helm deployed (status deployed or
# superseded). Helm records when a release started, not when it ended.
# The Ready condition's lastTransitionTime is not read: kustomize-controller sets Ready to Unknown
# and back on every reconcile, so that time is the latest reconcile, not the first.
# History keeps five entries, so run this right after the wait. An object without a successful entry
# is an error, and so is a run that checked no edge.
import json
import sys
from datetime import datetime

SUCCEEDED = {"Kustomization": ("lastReconciledStatus", ("ReconciliationSucceeded",), "firstReconciled"),
             "HelmRelease": ("status", ("deployed", "superseded"), "firstDeployed")}


def first_success(obj):
    key, good, when = SUCCEEDED[obj["kind"]]
    times = [datetime.fromisoformat(h[when].replace("Z", "+00:00"))
             for h in (obj.get("status") or {}).get("history") or [] if h.get(key) in good and h.get(when)]
    return min(times, default=None)


def fmt(t):
    return t.strftime("%H:%M:%S") if t else "-"


def main():
    objs = {}
    for o in json.load(sys.stdin).get("items") or []:
        if o.get("kind") in SUCCEEDED:
            objs[(o["kind"], o["metadata"].get("namespace", ""), o["metadata"]["name"])] = o
    first = {k: first_success(o) for k, o in objs.items()}
    bad, edges = [], 0
    print(f"{'first success':<14} {'object':<44} dependsOn")
    for k in sorted(objs, key=lambda k: (first[k] is None, first[k], k)):
        kind, ns, name = k
        deps = (objs[k].get("spec") or {}).get("dependsOn") or []
        print(f"{fmt(first[k]):<14} {kind + '/' + name:<44} {' '.join(d['name'] for d in deps) or '-'}")
        if first[k] is None:
            bad.append(f"{kind}/{name} has no successful entry in status.history")
        for d in deps:   # a dependsOn entry names an object of the same kind
            edges += 1
            dep = (kind, d.get("namespace") or ns, d["name"])
            if dep not in objs:
                bad.append(f"{kind}/{name} depends on {kind}/{d['name']}, which is not among the objects")
            elif first[k] and first[dep] and first[k] < first[dep]:
                bad.append(f"{kind}/{name} first succeeded at {fmt(first[k])}, before its dependency "
                           f"{kind}/{d['name']} ({fmt(first[dep])})")
    if not edges:
        bad.append("no dependsOn edge to check")
    for m in bad:
        print("ORDER FAIL:", m)
    print(f"checked {edges} dependsOn edge(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
