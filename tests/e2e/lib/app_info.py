#!/usr/bin/env python3
"""Check the spec.info links of every Keelson Application (#214).

Reads `kubectl get applications.argoproj.io -o json` on stdin. Each Application labelled
app.kubernetes.io/part-of=keelson must have Docs, Troubleshooting and Stability, once each.
Docs and Troubleshooting link to this repo at a release tag; Stability is experimental or ga.
Other entries (from an appSpecOverride) are allowed. Docs or Troubleshooting rows that an override
re-points elsewhere are out of scope: e2e scenarios set none. Prints a table and exits 1 on any problem.
"""
import json
import sys

LINK = "https://github.com/abhishekpcnair/keelson/blob/v"
STABILITY = ("experimental", "ga")
NAMES = ("Docs", "Troubleshooting", "Stability")


def problems(apps):
    """[(application, problem)] for the Keelson Applications in a kubectl list."""
    keelson = [a for a in apps.get("items") or []
               if ((a.get("metadata") or {}).get("labels") or {}).get("app.kubernetes.io/part-of") == "keelson"]
    if not keelson:
        return [("-", "no Applications labelled app.kubernetes.io/part-of=keelson")]
    out = []
    for a in sorted(keelson, key=lambda a: a["metadata"].get("name", "")):
        name = a["metadata"].get("name", "<unnamed>")
        info = (a.get("spec") or {}).get("info") or []
        for want in NAMES:
            values = [i.get("value") for i in info if isinstance(i, dict) and i.get("name") == want]
            if len(values) != 1:
                out.append((name, f"{want}: {len(values)} entries, want 1"))
            elif want == "Stability" and values[0] not in STABILITY:
                out.append((name, f"Stability: {values[0]!r} is not one of {', '.join(STABILITY)}"))
            elif want != "Stability" and not str(values[0]).startswith(LINK):
                out.append((name, f"{want}: {values[0]!r} does not start with {LINK}"))
    return out


def main():
    try:
        apps = json.load(sys.stdin)
    except ValueError as e:
        print(f"app_info: stdin is not JSON: {e}")
        return 1
    found = problems(apps)
    if not found:
        print("app_info: every Keelson Application has Docs, Troubleshooting and Stability")
        return 0
    width = max(len("APPLICATION"), *(len(n) for n, _ in found))
    print(f"{'APPLICATION':<{width}}  PROBLEM")
    for n, p in found:
        print(f"{n:<{width}}  {p}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
