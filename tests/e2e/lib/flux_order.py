#!/usr/bin/env python3
# Reads the live Flux Kustomizations and HelmReleases (`kubectl get ... -o json`) on stdin. Prints a
# table of first-success times, then exits 1 if an object first succeeded before one of its
# dependsOn dependencies did (#391, #394, ADR 0012 point 12).
# First success of a Kustomization: the earliest firstReconciled among its status.history entries
# whose lastReconciledStatus is ReconciliationSucceeded. Of a HelmRelease: lastDeployed of the
# status.history release whose status is deployed. That is when the Helm action started, not when
# it succeeded: good enough to order two releases, too early for a time to healthy. Not
# firstDeployed: Helm copies it from the first try, also when that try failed. Not a superseded release: Helm marks a failed-over release
# superseded too, so it is no proof of success. So run this on a fresh install: after an upgrade
# the deployed release is the upgrade.
# The Ready condition's lastTransitionTime is not read: kustomize-controller sets Ready to Unknown
# and back on every reconcile, so that time is the latest reconcile, not the first.
# History keeps five entries, so run this right after the wait. An object without a successful entry
# is an error, and so is a run that checked no edge.
# "after install" is the first success in seconds after the oldest object was created: the time to
# healthy of a Kustomization. A HelmRelease gets "-": its time is the start of the Helm action.
import json
import sys
from datetime import datetime

SUCCEEDED = {"Kustomization": ("lastReconciledStatus", ("ReconciliationSucceeded",), "firstReconciled"),
             "HelmRelease": ("status", ("deployed",), "lastDeployed")}


def first_success(obj):
    key, good, when = SUCCEEDED[obj["kind"]]
    times = [parse(h[when]) for h in (obj.get("status") or {}).get("history") or [] if h.get(key) in good and h.get(when)]
    return min(times, default=None)


def parse(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00"))


def fmt(t):
    return t.strftime("%H:%M:%S") if t else "-"


def main():
    objs = {}
    for o in json.load(sys.stdin).get("items") or []:
        if o.get("kind") in SUCCEEDED:
            objs[(o["kind"], o["metadata"].get("namespace", ""), o["metadata"]["name"])] = o
    first = {k: first_success(o) for k, o in objs.items()}
    created = [parse(o["metadata"]["creationTimestamp"]) for o in objs.values() if o["metadata"].get("creationTimestamp")]
    start = min(created, default=None)
    bad, edges = [], 0
    print(f"{'first success':<14} {'after install':<14} {'object':<44} dependsOn")
    for k in sorted(objs, key=lambda k: (first[k] is None, first[k], k)):
        kind, ns, name = k
        deps = (objs[k].get("spec") or {}).get("dependsOn") or []
        after = f"{(first[k] - start).total_seconds():.0f}s" if first[k] and start and kind == "Kustomization" else "-"
        print(f"{fmt(first[k]):<14} {after:<14} {kind + '/' + name:<44} {' '.join(d['name'] for d in deps) or '-'}")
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
