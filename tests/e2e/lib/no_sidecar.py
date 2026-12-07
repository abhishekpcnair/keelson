#!/usr/bin/env python3
"""Print the Deployments whose running pods have no istio-proxy sidecar (issue #12).

Reads `kubectl get pods -o json` on stdin. Writes the Deployment names, space-separated and sorted.
A thin wrapper: the rule (which pods count) lives in hack/sidecar_check.py, shared with
`make status` (#277).
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "hack"))
from sidecar_check import deployments_without_sidecar  # noqa: E402,F401

if __name__ == "__main__":
    print(" ".join(deployments_without_sidecar(json.load(sys.stdin))))
