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
# Under E2E_ENGINE=flux (#448) step 3 installs the published chart of the tag from its registry and runs
# no old smoke tests, the compare also covers the workloads, Namespaces and Flux objects, and a step 6
# goes the way back to the tag and compares again (back.json).
# Environment:
#   E2E_UPGRADE_FROM    tag to upgrade from (a prerelease is used only when named here)
#   E2E_UPGRADE_FROM_REF  Flux only: the old side runs this upstream tag (upstream.manifestsRef), so the
#                       upgrade also replaces the upstream source. Its two installs skip the values schema.
#   E2E_INSTALL         helm (default) or root-app; the same for both installs
#   E2E_TIMEOUT         as in run.sh, for each of the two waits (Flux: three, in whole minutes)
#   E2E_SETTLE_TIMEOUT  how long the settle step waits (default 20m; Flux: 5m, and it settles three times)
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
FROM_REF="${E2E_UPGRADE_FROM_REF:-}"
[[ -z "$FROM_REF" || "$E2E_ENGINE" == flux ]] || fail "E2E_UPGRADE_FROM_REF is only for E2E_ENGINE=flux"
[[ "$E2E_ENGINE" != flux || "$MODULE" != mlflow ]] || fail "the mlflow upgrade test is not ported to engine flux"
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
ref="${FROM_REF:-$ref}"   # the old side runs this upstream tag; the seed step reads its cache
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

# flux_release <what> <chart version> <chart url> <upstream tag> <helm args...>: install or upgrade to a
# published chart, prove that the cluster runs it (the Helm release has that chart version, and
# engine_converged), and wait for that up to E2E_TIMEOUT.
flux_release() {
  local what="$1" ver="$2" url="$3" tag="$4" start=$SECONDS limit="${E2E_TIMEOUT:-30m}" pending
  shift 4
  log "$what: helm upgrade --install keelson $url --version $ver $*"
  helm upgrade --install keelson "$url" --version "$ver" -n "$E2E_ENGINE_NS" "$@" >/dev/null || fail "$what: helm failed"
  helm list -n "$E2E_ENGINE_NS" -o json | grep -q "\"chart\":\"keelson-$ver\"" \
    || fail "$what: the Helm release keelson does not have chart version $ver"
  engine_settle "$ver" "$url" "$tag"
  until pending="$(engine_converged "$ver" "$url" "$tag")"; do
    if (( SECONDS - start >= ${limit%m} * 60 )); then
      mkdir -p "$UP/old-diagnostics" && engine_diagnostics "$UP/old-diagnostics" >&2 || true
      fail "$what: not Ready on chart $ver and upstream $tag after $limit: $pending"
    fi
    log "[$(( SECONDS - start ))s] $what: $pending"
    sleep 30
  done
  log "$what: every Flux object is Ready on chart $ver ($url) and upstream $tag after $(( SECONDS - start ))s"
  engine_status
}

# 3. The old release. ArgoCD: with its own harness and smoke tests. Flux: the published chart, from the
# registry path in the tag's values.yaml, with the tag's values file. E2E_UPGRADE_FROM_REF also sets the
# old upstream tag; the values schema allows only final tags, so only these old installs skip it.
if [[ "$E2E_ENGINE" == flux ]]; then
  [[ -f "$WT/charts/keelson/templates/flux.yaml" ]] || fail "$FROM has no Flux engine; set E2E_UPGRADE_FROM to v0.6.0 or later"
  [[ "${E2E_TIMEOUT:-30m}" =~ ^[0-9]+m$ ]] || fail "E2E_TIMEOUT '$E2E_TIMEOUT' is not minutes, like 30m"
  E2E_ENGINE_NS="$(engine_namespace "$WT/charts/keelson/values.yaml" "$values")"
  export E2E_ENGINE_NS
  engine_preflight
  old_url="oci://$(py -c 'import sys, yaml
s = yaml.safe_load(open(sys.argv[1]))["keelson"]["selfSource"]; print(s["repoURL"] + "/" + s["chart"])' "$WT/charts/keelson/values.yaml")" \
    || fail "could not read keelson.selfSource from the values.yaml of $FROM"
  old_args=(-f "$values" --set gitops.engine=flux)
  [[ -z "$FROM_REF" ]] || old_args+=(--set "upstream.manifestsRef=$FROM_REF" --skip-schema-validation)
  old_args+=(--set modules.workspace-kinds.enabled=false)   # E3 scratch: 26.03.1 ships a broken workspace-kinds
  flux_release "old release $FROM" "$from_version" "$old_url" "$ref" "${old_args[@]}"
else
log "Installing $FROM with its own tests/e2e/run.sh"
env -u E2E_SCENARIO -u E2E_SKIP_WAVE_ORDER -u E2E_BEFORE_WAIT -u E2E_BEFORE_SMOKE -u KEEP \
  bash "$WT/tests/e2e/run.sh" "$MODULE" \
  || fail "the $FROM install or its smoke tests failed (diagnostics: .cache/e2e/upgrade/old-diagnostics)"
fi

export ARGOCD_NS E2E_UPGRADE_DIR="$UP" E2E_UPGRADE_FROM="$FROM" E2E_UPGRADE_MODULE="$MODULE"
# 3b. Data made on the old release that the upgrade must keep (#236), from the tag's upstream cache.
E2E_SEED_UPSTREAM="$E2E_ROOT/.cache/upstream/$ref" "$HOOKS" seed || log "E3: WARN: the seed step failed; going on without seed.json"
log "Wrote .cache/e2e/upgrade/seed.json"

# 4. Snapshot before the upgrade.
"$HOOKS" snapshot "$UP/before.json"
log "Wrote .cache/e2e/upgrade/before.json"

# 5. Upgrade: this commit's chart, the old values file.
E2E_TIMEOUT=12m E2E_SCENARIO="$values" E2E_SKIP_WAVE_ORDER=1 E2E_BEFORE_WAIT="$HOOKS settle" E2E_BEFORE_SMOKE="$HOOKS compare" \
  bash "$E2E_ROOT/tests/e2e/run.sh" "$MODULE" || log "E3: the upgrade from $FROM on upstream $ref FAILED (expected). What a user sees:"
k() { kubectl -n "$E2E_ENGINE_NS" "$@" 2>&1 || true; }
log "E3: helm status"; helm status keelson -n "$E2E_ENGINE_NS" 2>&1 | head -8 || true
log "E3: kubectl get kustomizations,helmreleases,gitrepositories,ocirepositories"
k get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io,gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io
log "E3: conditions of every Kustomization that is not Ready"
k get kustomizations.kustomize.toolkit.fluxcd.io -o json | py -c 'import json, sys
for o in json.load(sys.stdin)["items"]:
    c = {c["type"]: c for c in (o.get("status") or {}).get("conditions") or []}
    if c.get("Ready", {}).get("status") != "True":
        print("E3 COND", o["metadata"]["name"], json.dumps(list(c.values())))'
log "E3: kustomize-controller log, errors"
k logs deployment/kustomize-controller --tail=3000 | grep -iE 'error|immutable|invalid|prun|delet' | tail -n 60 | cut -c1-1500
log "E3: events of the Kustomizations"
k get events --sort-by=.lastTimestamp | grep -iE 'warning|immutable|prun|delet' | tail -n 40 | cut -c1-1200
log "E3: workloads"; kubectl get deployments.apps -A -o wide 2>&1 | cut -c1-260 || true
kubectl get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded 2>&1 | head -30 || true
log "E3: compare of the failed upgrade with before.json"
"$HOOKS" snapshot "$UP/after.json" || log "E3: snapshot failed"
keep=(); for kind in Deployment StatefulSet DaemonSet Namespace Kustomization HelmRelease RoleBinding AuthorizationPolicy; do keep+=(--keep "$kind"); done
py "$E2E_ROOT/hack/upgrade_check.py" compare "$UP/before.json" "$UP/after.json" --from "$FROM" --notes "$E2E_ROOT/docs/upgrade.md" "${keep[@]}" \
  || log "E3: the compare of the failed upgrade reports failures (above)"
export E2E_TIMEOUT=25m
# 6. Flux: the way back of docs/operations/failed-upgrade.md, from a finished upgrade: the old chart with
# the old values. flux_release settles first, so its wait can't pass on the status of the chart under test.
if [[ "$E2E_ENGINE" == flux ]]; then
  [[ -n "$FROM_REF" ]] || log "Both sides run upstream $ref: the proof of the way back is the chart source and the chart version of the Helm release, not the revisions"
  flux_release "way back to $FROM" "$from_version" "$old_url" "$ref" "${old_args[@]}"
  "$HOOKS" back || log "E3: the compare after the way back to $FROM reports failures (above)"
  log "Wrote .cache/e2e/upgrade/back.json"
fi
log "e2e upgrade ($FROM to this commit, $MODULE, $E2E_INSTALL, $E2E_ENGINE): PASS"
