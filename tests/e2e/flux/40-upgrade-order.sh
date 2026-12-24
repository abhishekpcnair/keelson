#!/usr/bin/env bash
# scopes: profiles:helm@flux
# Flux check (#396, ADR 0012 point 4): one values change that touches a Kustomization and a
# component together converges, although no HelmRelease waits for a Kustomization. The one
# `helm upgrade` adds a profileNamespaceLabels entry (a patch of Kustomization dashboard) and a
# contributor to the first profile (the values of both keelson-profiles HelmReleases; the
# RoleBinding is in keelson-profiles-access). It prints how long each object took and the Helm
# history of the two releases, which shows a failed try. Limit: 10 minutes, a stop condition of #396.
# At the end it puts the values back.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

NS="$(engine_namespace)"
CHART="$E2E_ROOT/charts/keelson"
LABEL=keelson.io/e2e-upgrade-order
USER_EMAIL=e2e-upgrade-order@example.com
LIMIT=600
OBJECTS=(dashboard keelson-profiles keelson-profiles-access)
tmp="$(mktemp -d)"
upgraded=0
cleanup() {
  if (( upgraded )); then helm upgrade keelson "$CHART" -n "$NS" -f "$tmp/installed.yaml" >/dev/null 2>&1 || true; fi
  rm -rf "$tmp"
}
on_exit cleanup
helm get values keelson -n "$NS" -o yaml >"$tmp/installed.yaml" || fail "could not read the values of release keelson"
profile="$(py -c 'import sys, yaml
v = yaml.safe_load(open(sys.argv[1]))
p = v["profiles"][0]
p.setdefault("contributors", []).append(sys.argv[3])
v.setdefault("profileNamespaceLabels", {})[sys.argv[4]] = "true"
yaml.safe_dump(v, open(sys.argv[2], "w"))
print(p["name"])' "$tmp/installed.yaml" "$tmp/changed.yaml" "$USER_EMAIL" "$LABEL")" || fail "the release has no profile to change"
history() { helm history "$1" -n "$NS" --max 20 -o json | py -c 'import json, sys
print(" ".join(str(r["revision"]) + ":" + r["status"] for r in json.load(sys.stdin)))'; }
has_label() { [[ "$(kubectl get namespace "$profile" -o jsonpath="{.metadata.labels['${LABEL//./\\.}']}")" == true ]]; }
has_binding() {
  kubectl -n "$profile" get rolebindings -o jsonpath='{range .items[*]}{.metadata.annotations.user}{"\n"}{end}' | grep -qxF "$USER_EMAIL"
}
for r in keelson-profiles keelson-profiles-access; do log "Helm history of $r before: $(history "$r")"; done
has_label && fail "namespace $profile already has the label $LABEL"
has_binding && fail "namespace $profile already has a RoleBinding for $USER_EMAIL"

log "helm upgrade: label $LABEL on profile namespaces and contributor $USER_EMAIL on profile $profile"
upgraded=1
helm upgrade keelson "$CHART" -n "$NS" -f "$tmp/changed.yaml" >/dev/null
start=$SECONDS
declare -A took=() failed=()
while (( ${#took[@]} < ${#OBJECTS[@]} + 2 )); do
  for o in "${OBJECTS[@]}"; do
    [[ -z "${took[$o]:-}" ]] || continue
    line="$(engine_status "$o" 2>/dev/null)" || line=""
    read -r _ _ state _ <<<"$line"
    if [[ "$state" == ready ]]; then took[$o]=$(( SECONDS - start )); fi
    if [[ "$state" == failed ]]; then failed[$o]="$line"; fi
  done
  [[ -n "${took[label]:-}" ]] || ! has_label || took[label]=$(( SECONDS - start ))
  [[ -n "${took[binding]:-}" ]] || ! has_binding || took[binding]=$(( SECONDS - start ))
  if (( SECONDS - start >= LIMIT )); then
    engine_diagnostics "$tmp" "${OBJECTS[@]}" || true
    fail "STOP (#396, ADR 0012 point 4): not converged after ${LIMIT}s; done: $(declare -p took)"
  fi
  sleep 3
done
for o in "${OBJECTS[@]}"; do log "$o: Ready ${took[$o]}s after the upgrade${failed[$o]:+, after a failed state: ${failed[$o]}}"; done
log "label $LABEL on namespace $profile: ${took[label]}s after the upgrade"
log "RoleBinding for $USER_EMAIL in $profile: ${took[binding]}s after the upgrade"
for r in keelson-profiles keelson-profiles-access; do log "Helm history of $r after: $(history "$r")"; done

helm upgrade keelson "$CHART" -n "$NS" -f "$tmp/installed.yaml" >/dev/null
upgraded=0
for o in "${OBJECTS[@]}"; do engine_ready "$o" 300 || fail "$o is not Ready after the values were put back"; done
! has_binding || fail "the RoleBinding for $USER_EMAIL is still there after the values were put back"
log "Flux upgrade-order check: OK"
