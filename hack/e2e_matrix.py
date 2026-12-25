#!/usr/bin/env python3
"""Build the e2e release matrix for .github/workflows/e2e.yaml (#183).

A scope is a "<module>:<install>" string: <module> is a MODULES value of tests/e2e/run.sh and
<install> is an E2E_INSTALL value (helm or root-app). Each scope becomes one matrix entry, run on
a fresh runner. A scope may end in "@argocd" or "@flux", the KEELSON_ENGINE of hack/kind-up.sh and
the E2E_ENGINE of the tests (#384). No suffix means argocd.
A Flux scope also runs tests/e2e/flux_checks.sh, after its other follow-on checks (#394).
The install helmrelease (#441) is for Flux only: the chart under test goes in through the HelmRelease
example of docs/flux.md. "profiles:helmrelease@flux" is on the integration/v0.6.1 list, so the release PR runs it.

  workflow_dispatch: the scopes come from the `scopes` input, a JSON list.
  pull_request with the e2e-release label: the default list of the PR's branch (DEFAULTS).
    A release PR from an integration branch into main uses the list of its head branch, because
    the merge result has that branch's modules. integration/v0.5 adds the lite scopes (#205):
    lite:helm and lite:root-app, the profiles scenario with Pipelines off. integration/v0.5.1 adds
    kserve-jwt:helm and kserve-jwt:root-app (#172). integration/v0.6 adds spark:helm and
    spark:root-app (#206). Spark merged into main after v0.5.1, so whichever release branch comes
    next must list them too, even if it is a v0.5.x patch. It also adds the PUSH_FLUX scopes (#395).
    integration/v0.6.2 adds knative:helm@flux (#434), and kserve:helm@flux and kserve-jwt:helm@flux (#435).
  push (#395, ADR 0012 point 12): the PUSH_FLUX scopes, profiles:helm@flux and tls:helm@flux. The
    push run of the workflow must pass before tag-release tags, so both gate tags.

  pull_request with --changed-files (#394): also the PR_FLUX scopes, when a changed file matches
    PR_FLUX_PATHS. --release-label no leaves the default list out, so a PR without the e2e-release
    label gets only those. The matrix can then be empty: {"include":[]}.

Every module must be a MODULES case in run.sh on the checked-out commit, so a scope that the
branch does not have fails here, before any runner starts. The scope `upgrade:<install>` (#191) is
tests/e2e/upgrade.sh on the profiles module: install the last release tag, then this commit.
`upgrade-pin:helm@flux` (#448) is the same test with the old side on upstream FROM_REF (matrix field from_ref).
`upgrade-mlflow:<install>` (#373) is the same test on the mlflow module: it also seeds an MLflow run on
the old release and reads it back after the upgrade. Dispatch only; it is in no default list.

Prints {"include": [...]} on stdout. Each entry has scope, module, install, checks (follow-on
scripts run after `make e2e`, space separated), free_disk (free runner disk before kind-up),
timeout (the checked E2E_TIMEOUT), upgrade (run `make e2e-upgrade`), fetch_depth (0 for an
upgrade scope, which needs the tags), name (the scope with ':' and '@' as '-', for artifact names)
and engine (argocd or flux). An "@argocd" suffix is dropped, so both spellings give one entry.
"""
import argparse
import json
import re
import sys

INSTALLS = ("helm", "root-app")
FLUX_ONLY_INSTALLS = ("helmrelease",)   # #441: a HelmRelease installs the chart

_MAIN = ["profiles:helm", "profiles:root-app", "external-mysql:helm", "tls:helm"]
_V02 = _MAIN + [f"{m}:{i}" for m in ("knative", "kserve", "katib", "trainer") for i in INSTALLS]
_V03 = _V02 + ["mlflow:helm", "mlflow:root-app", "hub:helm", "hub:root-app"]
# v0.5: Katib on the external MySQL server (#167), helm only, as external-mysql; the Kind lite profile (#205);
# Hub on an external PostgreSQL server (#169).
_V05 = _V03 + ["katib-external-db:helm", "lite:helm", "lite:root-app", "hub-external-db:helm"]
# v0.5.1: KServe with the JWT check at cluster-local-gateway (#172); kserve keeps base covered.
_V051 = _V05 + ["kserve-jwt:helm", "kserve-jwt:root-app"]
# Flux scopes of a push to main (#395, ADR 0012 point 12). tag-release needs the whole push run of
# the e2e workflow to pass, so these gate tags.
PUSH_FLUX = ["profiles:helm@flux", "tls:helm@flux"]
# Next release: the opt-in Spark Operator (#206), merged into main after v0.5.1, and the Flux engine (#395).
_V06 = _V051 + ["spark:helm", "spark:root-app"] + PUSH_FLUX
# Each list ends with the upgrade test (#191), once.
DEFAULTS = {branch: scopes + ["upgrade:root-app"] for branch, scopes in
            {"main": _MAIN, "integration/v0.2": _V02, "integration/v0.3": _V03, "integration/v0.4": _V03,
             "integration/v0.5": _V05, "integration/v0.5.1": _V051,
             "integration/v0.6": _V06}.items()}
# v0.6.1: the v0.6 list plus the upgrade between two Keelson releases under Flux (#448), and Keelson
# installed by a HelmRelease (#441).
DEFAULTS["integration/v0.6.1"] = DEFAULTS["integration/v0.6"] + ["upgrade:helm@flux", "upgrade-pin:helm@flux",
                                                                 "profiles:helmrelease@flux"]
# v0.6.2: the v0.6.1 list plus Knative Serving under Flux (#434). A release check only: not in PUSH_FLUX or PR_FLUX.
# KServe under Flux, without and with the JWT check (#435). Release checks only too: slow, and they download models.
DEFAULTS["integration/v0.6.2"] = DEFAULTS["integration/v0.6.1"] + ["knative:helm@flux", "kserve:helm@flux", "kserve-jwt:helm@flux"]

# Follow-on checks per scope. The helm-only ones upgrade the Helm release, so they can't run
# after a root-app install.
CHECKS = {
    "profiles:helm": ["tests/e2e/pss.sh", "tests/e2e/auth_oidc.sh", "tests/e2e/groups.sh"],
    "profiles:root-app": ["tests/e2e/pss.sh"],
    "tls:helm": ["tests/e2e/tls_selfsigned.sh"],
    "hub:helm": ["tests/e2e/hub-profile-move.sh"],
    "kserve:helm": ["tests/e2e/kserve_domain.sh"],  # #164: after kserve.sh, which makes the test profile
    "katib-external-db:helm": ["tests/e2e/pss.sh"],
    "lite:helm": ["tests/e2e/pss.sh"],
    "lite:root-app": ["tests/e2e/pss.sh"],
}
# Every Flux scope ends with the Flux checks (#394): the tests/e2e/flux/ scripts for that scope.
FLUX_CHECKS = "tests/e2e/flux_checks.sh"
# Flux scopes of a pull request (#394, ADR 0012 point 12), and the changed files that ask for them:
# the Flux templates, the module files, the engine files of the harness, kind-up, and the Flux
# checks and order check.
PR_FLUX = ["core:helm@flux"]
PR_FLUX_PATHS = re.compile(r"^(charts/keelson/templates/(_flux[^/]*|flux[^/]*\.yaml)|charts/keelson/modules/.+"
                           r"|tests/e2e/lib/(engine[^/]*|flux_order\.py)|tests/e2e/flux_checks\.sh|tests/e2e/flux/.+"
                           r"|hack/kind-up\.sh)\Z")
# Modules whose images don't fit the runner's free disk next to Kubeflow.
FREE_DISK = ("mlflow", "hub", "hub-external-db")

# Upgrade scopes (#191, #373): the scope's module -> the MODULES value tests/e2e/upgrade.sh gets.
UPGRADE_SCOPES = {"upgrade": "profiles", "upgrade-mlflow": "mlflow", "upgrade-pin": "profiles"}
# upgrade-pin (#448): two releases with different upstream tags do not exist before v0.7.0, so the old
# side runs this release candidate of the current tag. Remove the scope in the v0.7.0 bump PR (#432).
FROM_REF = {"upgrade-pin": "26.10.0-rc1"}

SCOPE_RE = re.compile(r"^([a-z0-9][a-z0-9-]*):(helm|root-app|helmrelease)(?:@(argocd|flux))?\Z")
TIMEOUT_RE = re.compile(r"^([0-9]+)([smh]?)$")
# The release job has timeout-minutes: 120, and kind-up and the follow-on checks need time too.
MAX_TIMEOUT_S = 100 * 60
# An upgrade scope waits twice (the old release, then this commit), plus the settle step (20m by
# default). Its job has timeout-minutes: 160: 2 x 45m + 20m + about 25m for kind-up and installs.
MAX_UPGRADE_TIMEOUT_S = 45 * 60
# A Flux upgrade scope waits three times (the old release, this commit, the way back) and settles
# three times. Worst case: 3 x 40m of waits + 3 x 5m of settle = 135m of the job's 160m. That leaves
# 25m for kind-up, the seed and the smoke tests, which took about 10m in the runs of #448.
MAX_FLUX_UPGRADE_TIMEOUT_S = 40 * 60


class MatrixError(ValueError):
    pass


def run_sh_modules(text):
    """The MODULES case labels of run.sh: lines like `  kserve) SCENARIO=...`."""
    mods = set(re.findall(r"^  ([a-z0-9][a-z0-9-]*)\)", text, re.M))
    mods.discard("all")   # no scenario yet: run.sh fails on it
    return mods


def default_scopes(base, head=""):
    # Only a release PR into main takes its head branch's list. A PR between integration
    # branches (v0.2 fixes brought forward into v0.3) keeps its base branch's list.
    if base == "main" and head in DEFAULTS and head != "main":
        return list(DEFAULTS[head])
    if base in DEFAULTS:
        return list(DEFAULTS[base])
    raise MatrixError(f"no default e2e-release scope list for base branch '{base}'; "
                      "run the workflow by hand with a scopes input")


def pr_scopes(base, head, release=True, changed=None):
    """The scopes of a pull request: the default list (release), then PR_FLUX when a changed file asks."""
    scopes = default_scopes(base, head) if release else []
    if any(PR_FLUX_PATHS.match(f.strip()) for f in changed or []):
        scopes += [s for s in PR_FLUX if s not in scopes]
    return scopes


def parse_scopes(raw):
    try:
        scopes = json.loads(raw)
    except ValueError as e:
        raise MatrixError(f"scopes is not JSON: {e}") from None
    if not isinstance(scopes, list) or not scopes or not all(isinstance(s, str) for s in scopes):
        raise MatrixError('scopes must be a non-empty JSON list of strings, like ["profiles:helm"]')
    return scopes


def timeout_seconds(raw):
    m = TIMEOUT_RE.match(raw)
    if not m:
        raise MatrixError(f"timeout '{raw}' is not a duration like 30m")
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2)]


def check_timeout(raw):
    seconds = timeout_seconds(raw)
    if seconds > MAX_TIMEOUT_S:
        raise MatrixError(f"timeout '{raw}' is longer than {MAX_TIMEOUT_S // 60}m; the release job "
                          "stops after 120 minutes")
    return raw


def build(scopes, modules, timeout="30m"):
    entries, seen = [], set()
    for s in scopes:
        m = SCOPE_RE.match(s)
        if not m:
            raise MatrixError(f"scope '{s}' is not <module>:<helm|root-app|helmrelease>, with an optional @argocd or @flux")
        module, install, engine = m.group(1), m.group(2), m.group(3) or "argocd"
        if install in FLUX_ONLY_INSTALLS and (engine != "flux" or module in UPGRADE_SCOPES):
            raise MatrixError(f"scope '{s}': the install {install} is for Flux only, and not for an upgrade scope; "
                              f"write <module>:{install}@flux")
        base = f"{module}:{install}"   # without the engine: the key of CHECKS
        s = base if engine == "argocd" else f"{base}@{engine}"
        if s in seen:
            raise MatrixError(f"scope '{s}' is listed twice")
        seen.add(s)
        upgrade, from_ref = module in UPGRADE_SCOPES, FROM_REF.get(module)
        if upgrade:
            module = UPGRADE_SCOPES[module]
            limit, waits = (MAX_FLUX_UPGRADE_TIMEOUT_S, "three times") if engine == "flux" else (MAX_UPGRADE_TIMEOUT_S, "twice")
            if from_ref and s != "upgrade-pin:helm@flux":
                raise MatrixError(f"scope '{s}' must be upgrade-pin:helm@flux: only the Flux upgrade test changes the upstream tag")
            if timeout_seconds(timeout) > limit:
                raise MatrixError(f"timeout '{timeout}' is longer than {limit // 60}m for "
                                  f"'{s}': it waits {waits}, and the release job stops after 160 minutes")
        if module not in modules:
            raise MatrixError(f"module '{module}' is not a MODULES value of tests/e2e/run.sh on this "
                              f"commit (it has: {', '.join(sorted(modules))})")
        entries.append({
            "scope": s,
            "module": module,
            "install": install,
            # An upgrade scope ends on the old release again (the way back), so it runs no Flux checks.
            "checks": " ".join(CHECKS.get(base, []) + ([FLUX_CHECKS] if engine == "flux" and not upgrade else [])),
            "free_disk": module in FREE_DISK,
            "timeout": timeout,
            "upgrade": upgrade,
            "fetch_depth": 0 if upgrade else 1,
            "name": s.replace(":", "-").replace("@", "-"),
            "engine": engine,
            **({"from_ref": from_ref} if from_ref else {}),   # only upgrade-pin has it
        })
    return {"include": entries}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--event", required=True, help="github.event_name")
    p.add_argument("--scopes", default="", help="JSON list (workflow_dispatch)")
    p.add_argument("--base", default="", help="pull request base branch")
    p.add_argument("--head", default="", help="pull request head branch")
    p.add_argument("--release-label", choices=("yes", "no"), default="yes",
                   help="pull request: no leaves out the default list of the branch")
    p.add_argument("--changed-files", default="", help="pull request: file with its changed paths, one per line")
    p.add_argument("--timeout", default="30m", help="E2E_TIMEOUT to check")
    p.add_argument("--run-sh", default="tests/e2e/run.sh")
    a = p.parse_args(argv)
    try:
        timeout = check_timeout(a.timeout)
        if a.event == "workflow_dispatch":
            scopes = parse_scopes(a.scopes)
        elif a.event == "pull_request":
            changed = []
            if a.changed_files:
                with open(a.changed_files) as f:
                    changed = f.read().splitlines()
            scopes = pr_scopes(a.base, a.head, a.release_label == "yes", changed)
        elif a.event == "push":
            scopes = list(PUSH_FLUX)
        else:
            raise MatrixError(f"event '{a.event}' has no release matrix")
        with open(a.run_sh) as f:
            matrix = build(scopes, run_sh_modules(f.read()), timeout)
    except MatrixError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 1
    print(json.dumps(matrix, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
