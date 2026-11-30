#!/usr/bin/env python3
"""Build the e2e release matrix for .github/workflows/e2e.yaml (#183).

A scope is a "<module>:<install>" string: <module> is a MODULES value of tests/e2e/run.sh and
<install> is an E2E_INSTALL value (helm or root-app). Each scope becomes one matrix entry, run on
a fresh runner.

  workflow_dispatch: the scopes come from the `scopes` input, a JSON list.
  pull_request with the e2e-release label: the default list of the PR's branch (DEFAULTS).
    A release PR from integration/v0.2 or integration/v0.3 into main uses the list of its head
    branch, because the merge result has that branch's modules.

Every module must be a MODULES case in run.sh on the checked-out commit, so a scope that the
branch does not have fails here, before any runner starts.

Prints {"include": [...]} on stdout. Each entry has scope, module, install, checks (follow-on
scripts run after `make e2e`, space separated) and free_disk (free runner disk before kind-up).
"""
import argparse
import json
import re
import sys

INSTALLS = ("helm", "root-app")

_MAIN = ["profiles:helm", "profiles:root-app", "external-mysql:helm", "tls:helm"]
_V02 = _MAIN + [f"{m}:{i}" for m in ("knative", "kserve", "katib", "trainer") for i in INSTALLS]
_V03 = _V02 + ["mlflow:helm", "mlflow:root-app", "hub:helm", "hub:root-app"]
DEFAULTS = {"main": _MAIN, "integration/v0.2": _V02, "integration/v0.3": _V03}

# Follow-on checks per scope. The helm-only ones upgrade the Helm release, so they can't run
# after a root-app install.
CHECKS = {
    "profiles:helm": ["tests/e2e/pss.sh", "tests/e2e/auth_oidc.sh", "tests/e2e/groups.sh"],
    "profiles:root-app": ["tests/e2e/pss.sh"],
    "tls:helm": ["tests/e2e/tls_selfsigned.sh"],
}
# Modules whose images don't fit the runner's free disk next to Kubeflow.
FREE_DISK = ("mlflow", "hub")

SCOPE_RE = re.compile(r"^([a-z0-9][a-z0-9-]*):(helm|root-app)$")
TIMEOUT_RE = re.compile(r"^[0-9]+[smh]?$")


class MatrixError(ValueError):
    pass


def run_sh_modules(text):
    """The MODULES case labels of run.sh: lines like `  kserve) SCENARIO=...`."""
    mods = set(re.findall(r"^  ([a-z0-9][a-z0-9-]*)\)", text, re.M))
    mods.discard("all")   # no scenario yet: run.sh fails on it
    return mods


def default_scopes(base, head=""):
    if head in DEFAULTS and head != "main":
        return list(DEFAULTS[head])
    if base in DEFAULTS:
        return list(DEFAULTS[base])
    raise MatrixError(f"no default e2e-release scope list for base branch '{base}'; "
                      "run the workflow by hand with a scopes input")


def parse_scopes(raw):
    try:
        scopes = json.loads(raw)
    except ValueError as e:
        raise MatrixError(f"scopes is not JSON: {e}") from None
    if not isinstance(scopes, list) or not scopes or not all(isinstance(s, str) for s in scopes):
        raise MatrixError('scopes must be a non-empty JSON list of strings, like ["profiles:helm"]')
    return scopes


def build(scopes, modules):
    entries, seen = [], set()
    for s in scopes:
        m = SCOPE_RE.match(s)
        if not m:
            raise MatrixError(f"scope '{s}' is not <module>:<helm|root-app>")
        if s in seen:
            raise MatrixError(f"scope '{s}' is listed twice")
        seen.add(s)
        module, install = m.groups()
        if module not in modules:
            raise MatrixError(f"module '{module}' is not a MODULES value of tests/e2e/run.sh on this "
                              f"commit (it has: {', '.join(sorted(modules))})")
        entries.append({
            "scope": s,
            "module": module,
            "install": install,
            "checks": " ".join(CHECKS.get(s, [])),
            "free_disk": module in FREE_DISK,
        })
    return {"include": entries}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--event", required=True, help="github.event_name")
    p.add_argument("--scopes", default="", help="JSON list (workflow_dispatch)")
    p.add_argument("--base", default="", help="pull request base branch")
    p.add_argument("--head", default="", help="pull request head branch")
    p.add_argument("--timeout", default="30m", help="E2E_TIMEOUT to check")
    p.add_argument("--run-sh", default="tests/e2e/run.sh")
    a = p.parse_args(argv)
    try:
        if not TIMEOUT_RE.match(a.timeout):
            raise MatrixError(f"timeout '{a.timeout}' is not a duration like 30m")
        if a.event == "workflow_dispatch":
            scopes = parse_scopes(a.scopes)
        elif a.event == "pull_request":
            scopes = default_scopes(a.base, a.head)
        else:
            raise MatrixError(f"event '{a.event}' has no release matrix")
        with open(a.run_sh) as f:
            matrix = build(scopes, run_sh_modules(f.read()))
    except MatrixError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 1
    print(json.dumps(matrix, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
