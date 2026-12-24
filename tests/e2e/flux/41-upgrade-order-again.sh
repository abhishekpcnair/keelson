#!/usr/bin/env bash
# scopes: profiles:helm@flux
# Flux check (#396, ADR 0012 point 4): one values change that touches a Kustomization and a
# component together converges, although no HelmRelease waits for a Kustomization. The one
# `helm upgrade` adds a profileNamespaceLabels entry (a patch of Kustomization dashboard) and a
# contributor to the first profile (the values of both keelson-profiles HelmReleases; the
# RoleBinding is in keelson-profiles-access). It prints how long each object took and the Helm
# history of the two releases, which shows a failed try. Limit: 10 minutes, a stop condition of #396.
# At the end it puts the values back. The profile controller never takes a label away, so the check
# removes the label from the namespaces itself. It can then run again on the same cluster.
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
  kubectl label namespaces -l "$LABEL" "$LABEL-" >/dev/null 2>&1 || true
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
# has_label, has_binding: print yes or no. They fail on an API error, so an error is never read as "gone".
has_label() {
  local out
  out="$(kubectl get namespace "$profile" -o jsonpath="{.metadata.labels['${LABEL//./\\.}']}")" || fail "could not read namespace $profile"
  if [[ "$out" == true ]]; then echo yes; else echo no; fi
}
has_binding() {
  local out
  out="$(kubectl -n "$profile" get rolebindings.rbac.authorization.k8s.io -o jsonpath='{range .items[*]}{.metadata.annotations.user}{"\n"}{end}')" \
    || fail "could not read the RoleBindings in $profile"
  if grep -qxF "$USER_EMAIL" <<<"$out"; then echo yes; else echo no; fi
}
want() { [[ "$2" == "$3" ]] || fail "$1: got '$2', want '$3'"; }   # want <what> <got> <want>
# one_controller: true when one Pod of the profile controller is left. An old one would set the label again.
one_controller() {
  local out
  out="$(kubectl -n kubeflow get pods -o custom-columns=NAME:.metadata.name --no-headers)" || fail "could not read the Pods in kubeflow"
  [[ "$(grep -c '^profiles-deployment-' <<<"$out")" == 1 ]]
}
for r in keelson-profiles keelson-profiles-access; do log "Helm history of $r before: $(history "$r")"; done
want "label $LABEL on namespace $profile before the check" "$(has_label)" no
want "RoleBinding for $USER_EMAIL in $profile before the check" "$(has_binding)" no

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
  for what in label binding; do
    [[ -z "${took[$what]:-}" ]] || continue
    found="$("has_$what")" || exit 1   # has_* printed the reason
    [[ "$found" == no ]] || took[$what]=$(( SECONDS - start ))
  done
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
want "RoleBinding for $USER_EMAIL in $profile after the values were put back" "$(has_binding)" no
end=$(( SECONDS + 180 ))
until one_controller; do (( SECONDS < end )) || fail "more than one profile controller Pod after 180s"; sleep 3; done
kubectl label namespaces -l "$LABEL" "$LABEL-" >/dev/null || fail "could not remove the label $LABEL"
want "label $LABEL on namespace $profile at the end" "$(has_label)" no
log "Flux upgrade-order check: OK"
