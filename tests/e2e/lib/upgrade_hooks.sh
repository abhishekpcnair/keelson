#!/usr/bin/env bash
# Steps of tests/e2e/upgrade.sh (#191). run.sh runs the first two as hooks. Not yet verified end to end.
#   settle           E2E_BEFORE_WAIT: before the Synced and Healthy wait, wait until ArgoCD works on
#                    the new chart, so the wait can't pass on the old release's status
#   compare          E2E_BEFORE_SMOKE: write after.json and compare it with before.json
#   snapshot <file>  CRDs, PVCs, Profiles and the Keelson Applications, as compact JSON
# Environment: ARGOCD_NS, E2E_CHART_VERSION, E2E_REG_REPO (from run.sh), E2E_INSTALL,
# E2E_UPGRADE_DIR, E2E_UPGRADE_FROM (from upgrade.sh), E2E_SETTLE_TIMEOUT (default 20m).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
ns="${ARGOCD_NS:-argocd}"
kd() { kubectl --request-timeout=20s "$@"; }
apps() { kd -n "$ns" get applications.argoproj.io -l app.kubernetes.io/part-of=keelson "$@"; }

snapshot() {
  local d
  d="$(mktemp -d)"
  kd get crd,pvc -A -o json >"$d/1.json" || fail "could not read the CRDs and PVCs"
  # No Profile CRD (core): no Profiles. A lost CRD fails the compare on its own.
  kd get profiles.kubeflow.org -o json >"$d/2.json" 2>/dev/null || echo '{"items":[]}' >"$d/2.json"
  apps -o json >"$d/3.json" || fail "could not read the Keelson Applications"
  py "$E2E_ROOT/hack/upgrade_check.py" snapshot "$d"/*.json >"$1"
  rm -rf "$d"
}

# wait_until <what> <command...>: rerun the command every 10s until it prints nothing.
wait_until() {
  local what="$1" out deadline=$(( SECONDS + settle_s ))
  shift
  while out="$("$@" 2>&1)"; [[ -n "$out" ]]; do
    (( SECONDS < deadline )) || fail "settle: no $what after $E2E_SETTLE_TIMEOUT; still: $out"
    sleep 10
  done
  log "settle: $what"
}
root_pending() {   # the root Application synced the new chart, and the sync succeeded
  local got
  got="$(kd -n "$ns" get application keelson-root \
    -o jsonpath='{.status.sync.revision}/{.status.operationState.phase}/{.status.operationState.syncResult.revision}')"
  [[ "$got" == "$E2E_CHART_VERSION/Succeeded/$E2E_CHART_VERSION" ]] || echo "keelson-root revision/phase/synced: $got"
}
components_pending() {   # Keelson components pull the new chart
  apps -o jsonpath='{range .items[*]}{.metadata.name} {.spec.source.repoURL} {.spec.source.targetRevision}{"\n"}{end}' \
    | awk -v repo="$E2E_REG_REPO" -v ver="$E2E_CHART_VERSION" '$2 == repo && $3 != ver {printf "%s=%s ", $1, $3}'
}
refresh_pending() {   # ArgoCD removes the refresh annotation once it has compared the Application again
  apps -o json | py -c 'import json, sys
print(" ".join(a["metadata"]["name"] for a in json.load(sys.stdin)["items"]
               if "argocd.argoproj.io/refresh" in (a["metadata"].get("annotations") or {})))'
}

settle() {
  E2E_SETTLE_TIMEOUT="${E2E_SETTLE_TIMEOUT:-20m}"
  [[ "$E2E_SETTLE_TIMEOUT" =~ ^([0-9]+)m$ ]] || fail "E2E_SETTLE_TIMEOUT '$E2E_SETTLE_TIMEOUT' is not minutes, like 20m"
  settle_s=$(( BASH_REMATCH[1] * 60 ))
  if [[ "$E2E_INSTALL" == root-app ]]; then
    wait_until "keelson-root sync of chart $E2E_CHART_VERSION" root_pending
  fi
  if [[ -n "${E2E_CHART_VERSION:-}" ]]; then
    wait_until "component Applications on chart $E2E_CHART_VERSION" components_pending
  fi
  kd -n "$ns" annotate applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
    argocd.argoproj.io/refresh=normal --overwrite >/dev/null || fail "could not ask ArgoCD to refresh the Applications"
  wait_until "refresh of every Keelson Application" refresh_pending
}

compare() {
  snapshot "$E2E_UPGRADE_DIR/after.json"
  py "$E2E_ROOT/hack/upgrade_check.py" compare "$E2E_UPGRADE_DIR/before.json" "$E2E_UPGRADE_DIR/after.json" \
    --from "$E2E_UPGRADE_FROM" --notes "$E2E_ROOT/docs/upgrade.md"
}

case "${1:-}" in
  settle) settle ;;
  compare) compare ;;
  snapshot) snapshot "${2:?usage: upgrade_hooks.sh snapshot <file>}" ;;
  *) fail "usage: upgrade_hooks.sh settle|compare|snapshot <file>" ;;
esac
