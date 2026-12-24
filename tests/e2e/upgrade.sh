#!/usr/bin/env bash
# E2E upgrade test (#191): install the last release, upgrade to the commit under test with the same
# values file, and fail when something that holds data went away. Not yet verified end to end.
#
# Usage: tests/e2e/upgrade.sh [profiles|core|mlflow]   (default profiles)
#
#  1. The "from" tag: E2E_UPGRADE_FROM, or the newest final vX.Y.Z tag not above Chart.yaml's version.
#  2. A worktree of that tag in .cache/e2e/upgrade/<tag>, with the upstream cache it pins (removed on exit).
#     On a Kind cluster, pre-pull the image of the tag's test Workspace into the worker nodes (#276).
#  3. The tag's own tests/e2e/run.sh installs it and runs its smoke tests.
#  3b. seed.json (#236): a pipeline run and upstream's test Workspace with its PVC, made on the old release
#     from the tag's upstream cache. With mlflow (#373): an MLflow experiment and run with a param, a
#     metric and an artifact in each MLflow profile, made through the tag's own MLflow servers.
#  4. before.json: CRDs, PVCs, Profiles, the Keelson Applications, and the Workspaces and KFP runs.
#  5. This commit's run.sh installs over it, with the tag's golden values file. Its hooks wait until
#     ArgoCD works on the new chart (settle), skip the wave-order check, then write after.json and
#     compare it with before.json (compare), before the new smoke tests. Each object in seed.json must be
#     in both, with the same UID, PVC volume, Workspace home volume and run state. With mlflow, the
#     compare also reads each seeded MLflow run back through the new servers (tests/e2e/lib/mlflow_upgrade.py).
# Environment:
#   E2E_UPGRADE_FROM    tag to upgrade from (a prerelease is used only when named here)
#   E2E_INSTALL         helm (default) or root-app; the same for both installs
#   E2E_TIMEOUT         as in run.sh, for each of the two waits
#   E2E_SETTLE_TIMEOUT  how long the settle step waits (default 20m)
# Output in .cache/e2e/upgrade/: seed.json, before.json, after.json, and old-diagnostics/ when the old
# run failed.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

MODULE="${1:-profiles}"
case "$MODULE" in
  profiles) scenario=profiles ;;
  core) scenario=kind-core ;;
  mlflow) scenario=mlflow-profiles ;;   # #373: the scenario of MODULES=mlflow in run.sh
  *) fail "upgrade.sh supports profiles, core and mlflow, not '$MODULE'" ;;
esac
export E2E_INSTALL="${E2E_INSTALL:-helm}"
case "$E2E_INSTALL" in helm|root-app) ;; *) fail "unknown E2E_INSTALL '$E2E_INSTALL' (use helm or root-app)" ;; esac
UP="$E2E_CACHE/upgrade"
HOOKS="$E2E_ROOT/tests/e2e/lib/upgrade_hooks.sh"
mkdir -p "$UP"
# Files of an earlier local run would look current.
rm -rf "$UP"/*.json "$UP/old-diagnostics" "$UP/snapshot.tmp" "$UP/seed.tmp"
git -C "$E2E_ROOT" worktree prune

# 1. The "from" tag.
chart_version="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['version'])" "$E2E_ROOT/charts/keelson/Chart.yaml")"
FROM="${E2E_UPGRADE_FROM:-}"
if [[ -z "$FROM" ]]; then
  FROM="$(git -C "$E2E_ROOT" tag --list | py "$E2E_ROOT/hack/upgrade_check.py" from-tag --chart-version "$chart_version")" \
    || fail "no earlier release tag; set E2E_UPGRADE_FROM"
fi
git -C "$E2E_ROOT" rev-parse -q --verify "refs/tags/$FROM^{commit}" >/dev/null \
  || fail "tag '$FROM' not found; run 'git fetch --tags' or set E2E_UPGRADE_FROM"
from_version="${FROM#v}"
if [[ "$from_version" == "$chart_version" ]]; then
  log "WARN: $FROM has the same version as Chart.yaml; the test checks only the commits after that tag"
fi
log "Upgrade test: $FROM to $(git -C "$E2E_ROOT" rev-parse --short HEAD) (chart $chart_version), $MODULE, $E2E_INSTALL"

# 2. Worktree of the tag. On exit, keep the old run's diagnostics, then remove the worktree.
WT="$UP/$FROM"
cleanup() {
  if [[ -d "$WT/.cache/e2e/diagnostics" ]]; then
    rm -rf "$UP/old-diagnostics" && cp -r "$WT/.cache/e2e/diagnostics" "$UP/old-diagnostics"
  fi
  git -C "$E2E_ROOT" worktree remove --force "$WT" 2>/dev/null || true
}
on_exit cleanup
if [[ -e "$WT" ]]; then
  git -C "$E2E_ROOT" worktree remove --force "$WT" 2>/dev/null || { rm -rf "$WT"; git -C "$E2E_ROOT" worktree prune; }
fi
git -C "$E2E_ROOT" worktree add -q --detach "$WT" "$FROM" || fail "could not check out $FROM in $WT"
# The old release installs with its own run.sh, so it must know MODULES=$MODULE (#373).
grep -Eq "^  $MODULE\)" "$WT/tests/e2e/run.sh" \
  || fail "$FROM has no MODULES=$MODULE in tests/e2e/run.sh, so it can't install the '$MODULE' scenario; set E2E_UPGRADE_FROM to a later tag"
# The old smoke tests read .cache/upstream/<manifestsRef> next to their own run.sh.
ref="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['upstream']['manifestsRef'])" "$WT/charts/keelson/values.yaml")"
make -s -C "$E2E_ROOT" upstream-cache TAG="$ref" >/dev/null || fail "could not fetch upstream $ref"
mkdir -p "$WT/.cache"
ln -sfn "$E2E_ROOT/.cache/upstream" "$WT/.cache/upstream"
# Check the old values file now, not after the old install.
values="$WT/tests/golden/$scenario/values.yaml"
[[ -f "$values" ]] || fail "$FROM has no tests/golden/$scenario/values.yaml"
ARGOCD_NS="$(py -c 'import sys,yaml;print(((yaml.safe_load(open(sys.argv[1])) or {}).get("argocd") or {}).get("namespace") or "argocd")' "$values")" \
  || fail "could not read argocd.namespace from $values"
log "Checked out $FROM in ${WT#"$E2E_ROOT"/} (upstream $ref)"

kubectl cluster-info >/dev/null 2>&1 || fail "no reachable cluster in the current kube context; run 'make kind-up' (#3)"

# 2b. The old release's workspaces.sh allows only 180s of Error, so pre-pull its test Workspace image
# (#276) with this commit's prepull.sh. Kind only; in a subshell, so a problem only warns.
ctx="$(kubectl config current-context 2>/dev/null || true)"
if [[ "$ctx" == kind-* ]]; then
  ( die() { printf 'error: %s\n' "$*" >&2; exit 1; }
    PREPULL_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-docker}"; [[ ! -x "$E2E_VENV/bin/python" ]] || PREPULL_PYTHON="$E2E_VENV/bin/python"
    # shellcheck source=hack/lib/prepull.sh
    source "$E2E_ROOT/hack/lib/prepull.sh"
    prepull_workspace_images "$WT" "$E2E_ROOT/.cache/upstream/$ref" "${ctx#kind-}"
  ) || log "WARN: the Workspace test image of $FROM is not pre-pulled (message above); going on"
else
  log "Context '${ctx:-<none>}' is not a Kind cluster; not pre-pulling the Workspace test image"
fi

# 3. The old release, with its own harness and smoke tests.
log "Installing $FROM with its own tests/e2e/run.sh"
env -u E2E_SCENARIO -u E2E_SKIP_WAVE_ORDER -u E2E_BEFORE_WAIT -u E2E_BEFORE_SMOKE -u KEEP \
  bash "$WT/tests/e2e/run.sh" "$MODULE" \
  || fail "the $FROM install or its smoke tests failed (diagnostics: .cache/e2e/upgrade/old-diagnostics)"

export ARGOCD_NS E2E_UPGRADE_DIR="$UP" E2E_UPGRADE_FROM="$FROM" E2E_UPGRADE_MODULE="$MODULE"
# 3b. Data made on the old release that the upgrade must keep (#236), from the tag's upstream cache.
E2E_SEED_UPSTREAM="$E2E_ROOT/.cache/upstream/$ref" "$HOOKS" seed
log "Wrote .cache/e2e/upgrade/seed.json"

# 4. Snapshot before the upgrade.
"$HOOKS" snapshot "$UP/before.json"
log "Wrote .cache/e2e/upgrade/before.json"

# 5. Upgrade: this commit's chart, the old values file.
E2E_SCENARIO="$values" E2E_SKIP_WAVE_ORDER=1 E2E_BEFORE_WAIT="$HOOKS settle" E2E_BEFORE_SMOKE="$HOOKS compare" \
  bash "$E2E_ROOT/tests/e2e/run.sh" "$MODULE" || fail "the upgrade from $FROM failed"
log "e2e upgrade ($FROM to this commit, $MODULE, $E2E_INSTALL): PASS"
