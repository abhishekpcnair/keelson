#!/usr/bin/env python3
"""SPIKE (#369): the checks run.sh makes on Argo CD state, made on Flux state.

flux_checks.py pending PLAN < kustomizations.json    names not Ready (run.sh step 4); prints nothing when all are
flux_checks.py order PLAN LOG                        lib/wave_order.py: no module applies before every lower wave is healthy
flux_checks.py steady PLAN LOG REQUEST < json        run.sh's "Synced": a second reconcile changes no object
"""
import json
import sys
from datetime import datetime


def entries(path):
    for line in open(path, errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("controllerKind") == "Kustomization":
            yield e


def ready(k):
    c = next((c for c in k.get("status", {}).get("conditions", []) if c["type"] == "Ready"), {})
    ok = c.get("status") == "True" and k["metadata"]["generation"] == k["status"].get("observedGeneration")
    return ok, f"{c.get('reason', 'NoStatus')}: {c.get('message', '')[:160]}"


mode, plan = sys.argv[1], json.load(open(sys.argv[2]))
if mode == "pending":
    live = {k["metadata"]["name"]: k for k in json.load(sys.stdin)["items"]}
    for p in [{"name": "keelson-root"}, *plan]:
        k = live.get(p["name"])
        ok, why = ready(k) if k else (False, "not created yet")
        if not ok:
            print(f"{p['name']} ({why})")
elif mode == "order":
    first, done = {}, {}
    for e in entries(sys.argv[3]):
        t = datetime.fromisoformat(e["ts"].replace("Z", "+00:00"))
        # Whichever comes first: a failed first apply logs no "completed" line, but the dependency line is there.
        if e["msg"] == "server-side apply completed" or e["msg"].startswith("All dependencies are ready"):
            first.setdefault(e["name"], t)
        elif e["msg"].startswith("Reconciliation finished"):
            done.setdefault(e["name"], t)
    bad = []
    t0 = min(first.values())
    print(f"{'wave':>6}  {'module':<28} {'applied':>8} {'healthy':>8}   (seconds after the first apply)")
    for p in sorted(plan, key=lambda p: first.get(p["name"], t0)):
        a, d = first.get(p["name"]), done.get(p["name"])
        if not a or not d:
            bad.append(f"no log lines for {p['name']}")
            continue
        print(f"{p['wave']:>6}  {p['name']:<28} {(a - t0).total_seconds():>8.0f} {(d - t0).total_seconds():>8.0f}")
        bad += [f"{p['name']} applied before {q['name']} was healthy" for q in plan
                if q["wave"] < p["wave"] and (q["name"] not in done or a < done[q["name"]])]
    if bad:
        sys.exit("ORDER FAIL: " + "; ".join(bad))
elif mode == "steady":
    req = sys.argv[4]
    live = {k["metadata"]["name"]: k for k in json.load(sys.stdin)["items"]}
    unhandled = [p["name"] for p in plan if live[p["name"]]["status"].get("lastHandledReconcileAt") != req or not ready(live[p["name"]])[0]]
    if unhandled:
        print("WAIT " + " ".join(unhandled))
        sys.exit(0)
    t0, changed, seen = datetime.fromisoformat(req.replace("Z", "+00:00")), {}, set()
    for e in entries(sys.argv[3]):
        if e["msg"] == "server-side apply completed" and datetime.fromisoformat(e["ts"].replace("Z", "+00:00")) >= t0:
            seen.add(e["name"])
            changed.setdefault(e["name"], []).extend(o for o, a in e["output"].items() if a not in ("unchanged", "skipped"))
    missing = {p["name"] for p in plan} - seen
    if missing:
        print("WAIT log lines of " + " ".join(sorted(missing)))
        sys.exit(0)
    fights = {n: o for n, o in changed.items() if o and n in {p["name"] for p in plan}}
    if fights:
        sys.exit(f"NOT STEADY, a second reconcile changed: {json.dumps(fights)}")
    print("STEADY")
