#!/usr/bin/env python3
"""SPIKE (#369): the checks run.sh makes on Argo CD state, made on Flux state.

flux_checks.py pending PLAN < kustomizations.json    names not Ready (run.sh step 4); prints nothing when all are
flux_checks.py order PLAN LOG                        lib/wave_order.py: no module applies before every lower wave is healthy
flux_checks.py changed LOG NAME SINCE                 what the controller changed
flux_checks.py steady PLAN LOG REQUEST < json        run.sh's "Synced": a second reconcile changes no object
"""
import hashlib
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


mode = sys.argv[1]
if mode == "changed":   # changed LOG NAME SINCE
    t0, out, n = datetime.fromisoformat(sys.argv[4].replace("Z", "+00:00")), [], 0
    for e in entries(sys.argv[2]):
        if e["name"] == sys.argv[3] and e["msg"] == "server-side apply completed" and datetime.fromisoformat(e["ts"].replace("Z", "+00:00")) >= t0:
            n += 1
            out += [f"{o} {a}" for o, a in e["output"].items() if a not in ("unchanged", "skipped")]
    print((", ".join(out) or "nothing") if n else "NO APPLY SEEN")
    sys.exit(0)
if mode == "fields":   # the fields other controllers own, one line per object
    dec, text = json.JSONDecoder(), sys.stdin.read().strip()
    while text:
        o, n = dec.raw_decode(text)
        text = text[n:].strip()
        for x in o.get("items", [o]):
            if x["kind"] == "ClusterRole":
                val = x.get("rules") or []
                show = f"{len(val)} rules"
            else:
                w = x["webhooks"][0]
                val = [w["clientConfig"].get("caBundle") or "", w["failurePolicy"]]
                show = f"caBundle {len(val[0])} bytes, failurePolicy {val[1]}"
            print(x["metadata"]["name"], show, hashlib.sha256(json.dumps(val).encode()).hexdigest()[:8])
    sys.exit(0)
if mode == "releases":   # one line per HelmRelease, stable text so a change is visible
    for h in json.load(sys.stdin)["items"]:
        st = h.get("status", {})
        cs = "; ".join(f"{c['type']}={c['status']} {c['reason']}: {c['message'][:260]}" for c in st.get("conditions", []) if c["type"] in ("Ready", "Stalled"))
        print(f"{h['metadata']['name']}: installFailures={st.get('installFailures', 0)} {cs}".replace("\n", " "))
    sys.exit(0)
plan = json.load(open(sys.argv[2]))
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
