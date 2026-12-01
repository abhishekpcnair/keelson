#!/usr/bin/env python3
"""Classify and format Keelson Applications for `make status` (#213). Read-only, offline.

Usage:
  kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson -o json \
    | hack/app_status.py

Input is an ArgoCD Application list (JSON) on stdin. Output is one record per line, tab-separated:

  T <text>                   a table line (header first, then one row per Application, by wave and name)
  P <kind> <name> <detail>   a problem; hack/status.sh prints its KSN code and docs link
  S <ok> <progress> <problem>  counts, last line

Problem kinds, checked in this order (the first match wins). hack/status.sh maps each to a code:
  error        a condition whose type ends in "Error" (ComparisonError, InvalidSpecError, ...). A SyncError
               is skipped while the last sync ended Failed or Error: ArgoCD v3.6.2 adds it then ("Failed
               last sync attempt to <sha>: ..."), so that case is sync-failed.
  sync-failed  the last sync operation ended Failed or Error, and the Application is not Synced and
               Healthy now (a failure that a later fix made stale is not reported)
  degraded     health Degraded
  out-of-sync  sync OutOfSync or Unknown, or health Missing, while no sync operation is running
Not a problem ("progress"): health Progressing, Suspended or Unknown, a sync operation still Running,
or no status yet (a new Application).
"ok" means Synced and Healthy.

This file prints no codes: codes are printed only with `ksn` from hack/lib/ksn.sh, in hack/status.sh.
The wait loop in tests/e2e/run.sh reads only sync and health status; this file also reads
operationState and conditions. It could replace that loop later (out of scope for #213).
Exit code 2 when stdin is not an Application list.
"""
import json
import re
import sys

WAVE = "argocd.argoproj.io/sync-wave"
MAX_DETAIL = 300   # characters of one problem detail
MAX_ITEMS = 3      # child resources named in one detail


def one_line(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def short(text):
    text = one_line(text)
    return text if len(text) <= MAX_DETAIL else text[:MAX_DETAIL - 3] + "..."


def wave(app):
    raw = ((app.get("metadata") or {}).get("annotations") or {}).get(WAVE, "0")
    try:
        return int(raw), str(int(raw))
    except (TypeError, ValueError):
        return 0, str(raw)


def resource_name(r):
    ns = r.get("namespace")
    return f"{r.get('kind', '?')}/{r.get('name', '?')}" + (f" ({ns})" if ns else "")


def listed(items):
    """'a; b; c (+2 more)' for at most MAX_ITEMS entries."""
    more = len(items) - MAX_ITEMS
    return "; ".join(items[:MAX_ITEMS]) + (f" (+{more} more)" if more > 0 else "")


def classify(app):
    """Return (state, detail): state is ok, progress or a problem kind (see the module docstring)."""
    st = app.get("status") or {}
    sync = (st.get("sync") or {}).get("status") or "Unknown"
    health_obj = st.get("health") or {}
    health = health_obj.get("status") or "Unknown"
    op = st.get("operationState") or {}
    phase = op.get("phase") or ""
    resources = st.get("resources") or []

    failed = phase in ("Failed", "Error")
    errors = [c for c in st.get("conditions") or [] if str(c.get("type", "")).endswith("Error")
              and not (failed and c.get("type") == "SyncError")]
    if errors:
        return "error", short("; ".join(f"{c.get('type')}: {one_line(c.get('message'))}" for c in errors[:2]))
    if failed and (sync, health) != ("Synced", "Healthy"):
        return "sync-failed", short(f"last sync {phase}: {op.get('message') or 'no message'}")
    if health == "Degraded":
        bad = [f"{resource_name(r)}: {one_line((r.get('health') or {}).get('message')) or 'Degraded'}"
               for r in resources if (r.get("health") or {}).get("status") == "Degraded"]
        why = listed(bad) if bad else (one_line(health_obj.get("message")) or "no child resource named")
        return "degraded", short(f"Degraded: {why}")
    if phase == "Running" or not (st.get("sync") or st.get("health")):
        return "progress", ""   # a sync is running, or ArgoCD has not looked at a new Application yet
    if sync in ("OutOfSync", "Unknown") or health == "Missing":
        drift = [resource_name(r) for r in resources if r.get("status") == "OutOfSync"]
        why = f"; not synced: {listed(drift)}" if drift else ""
        return "out-of-sync", short(f"{sync}/{health}, no sync running{why}")
    if (sync, health) == ("Synced", "Healthy"):
        return "ok", ""
    return "progress", ""


NOTE = {"ok": "ok", "progress": "in progress"}


def report(items):
    """Return the output lines for a list of Applications."""
    rows, problems, counts = [], [], {"ok": 0, "progress": 0, "problem": 0}
    for app in sorted(items, key=lambda a: (wave(a)[0], (a.get("metadata") or {}).get("name") or "")):
        st = app.get("status") or {}
        name = (app.get("metadata") or {}).get("name") or "?"
        state, detail = classify(app)
        counts[state if state in NOTE else "problem"] += 1
        if state not in NOTE:
            problems.append(f"P\t{state}\t{name}\t{detail}")
        rows.append((wave(app)[1], name,
                     (st.get("sync") or {}).get("status") or "Unknown",
                     (st.get("health") or {}).get("status") or "Unknown",
                     (st.get("operationState") or {}).get("phase") or "-",
                     NOTE.get(state, "problem, see below")))
    header = ("WAVE", "NAME", "SYNC", "HEALTH", "OPERATION", "NOTE")
    widths = [max(len(r[i]) for r in rows + [header]) for i in range(len(header) - 1)]
    lines = []
    for r in [header] + rows:
        cells = [r[0].rjust(widths[0])] + [c.ljust(w) for c, w in zip(r[1:-1], widths[1:])] + [r[-1]]
        lines.append("T\t" + "  ".join(cells).rstrip())
    return lines + problems + [f"S\t{counts['ok']}\t{counts['progress']}\t{counts['problem']}"]


def main():
    try:
        items = json.load(sys.stdin)["items"]
        if not isinstance(items, list):
            raise TypeError("items is not a list")
    except (ValueError, KeyError, TypeError) as e:
        print(f"app_status: stdin is not an Application list: {e}", file=sys.stderr)
        sys.exit(2)
    if not items:
        print("S\t0\t0\t0")
        return
    print("\n".join(report(items)))


if __name__ == "__main__":
    main()
