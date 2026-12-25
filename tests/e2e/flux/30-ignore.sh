#!/usr/bin/env bash
# scopes: core:helm@flux profiles:helm@flux
# Flux check (#396, ADR 0012 point 5): spec.ignore leaves the runtime-owned fields alone, and their
# owners can still write them. The three facts: istio's validating webhook has failurePolicy Fail
# (istiod), the dashboard webhook has a caBundle (cainjector), and kubeflow-admin, -edit and -view
# have rules (the aggregation controller).
#   1. The facts hold after the install, and after each of three forced reconciles of istio,
#      dashboard and kubeflow-roles. The kustomize-controller log shows no write to the objects.
#   2. A real apply: break Flux's owner label on each object, change a patched value of dashboard
#      (helm upgrade) and reconcile the other two. The label is back, so each object was applied.
#      A watch on every object, open since step 1, saw the fields at their runtime value in every event.
#   3. Print who owns each ignored field (metadata.managedFields).
#   4. The owners can still write: istiod sets Fail again, cainjector fills an emptied caBundle, and
#      a new aggregated role reaches kubeflow-edit. A deleted istio webhook is created with the
#      shipped failurePolicy Ignore, and istiod then sets Fail. This create test is the proof for a
#      field that Flux owns: on create, Flux is its only owner. The first three tests do not prove that.
#      Flux does not own caBundle and rules (step 3), and the patch that sets failurePolicy to Ignore
#      takes the field from Flux before istiod writes it.
# A "STOP" failure is a stop condition of #396: report it, do not work around it.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

NS="$(engine_namespace)"
CHART="$E2E_ROOT/charts/keelson"
VWC=validatingwebhookconfiguration/istio-validator-istio-system
MWC=mutatingwebhookconfiguration/poddefaults-webhook-mutating-webhook-configuration
ROLES=(clusterrole/kubeflow-admin clusterrole/kubeflow-edit clusterrole/kubeflow-view)
# object, the Kustomization that owns it, the jsonpath of its ignored field, the managedFields key
OBJECTS=("$VWC istio .webhooks[*].failurePolicy f:failurePolicy" "$MWC dashboard .webhooks[*].clientConfig.caBundle f:caBundle")
for r in "${ROLES[@]}"; do OBJECTS+=("$r kubeflow-roles .rules[*].verbs f:rules"); done
OWNER=kustomize.toolkit.fluxcd.io/name   # Flux sets this label on every object it applies
PROBE=keelson-e2e-ignore
tmp="$(mktemp -d)"
upgraded=0
stop() { fail "STOP (#396, ADR 0012 point 5): $*"; }
field() { kubectl get "$1" -o jsonpath="{$2}"; }
is_fail() { [[ "$(field "$VWC" '.webhooks[*].failurePolicy')" == Fail ]]; }
has_ca() { [[ -n "$(field "$MWC" '.webhooks[*].clientConfig.caBundle')" ]]; }
has_probe() { field clusterrole/kubeflow-edit '.rules[*].resourceNames' | grep -q "$PROBE"; }
cleanup() {
  # shellcheck disable=SC2046  # one argument per PID
  kill $(jobs -p) 2>/dev/null || true
  kubectl delete clusterrole "$PROBE" --ignore-not-found >/dev/null 2>&1 || true
  if (( upgraded )); then helm upgrade keelson "$CHART" -n "$NS" -f "$tmp/installed.yaml" >/dev/null 2>&1 || true; fi
  rm -rf "$tmp"
}
on_exit cleanup
helm get values keelson -n "$NS" -o yaml >"$tmp/installed.yaml" || fail "could not read the values of release keelson"

facts() {   # facts <when>
  local r
  is_fail || stop "$1: istio's failurePolicy is '$(field "$VWC" '.webhooks[*].failurePolicy')', not Fail"
  has_ca || fail "$1: the dashboard webhook has no caBundle"
  for r in "${ROLES[@]}"; do
    [[ -n "$(field "$r" '.rules[*].verbs')" ]] || stop "$1: $r has no rules"
  done
  log "$1: failurePolicy is Fail, the caBundle is set, ${#ROLES[@]} aggregated ClusterRoles have rules"
}
wait_for() {   # wait_for <seconds> <command...>
  local end=$(( SECONDS + $1 )); shift
  until "$@" >/dev/null 2>&1; do (( SECONDS < end )) || return 1; sleep 2; done
}
# watch_field <file> <object> <jsonpath>: one line per watch event, "<type> <value>". It returns when
# the watch has printed the object as it is now, so the next command cannot come before the watch.
watch_field() {
  kubectl get "$2" --watch --output-watch-events -o jsonpath="{.type} {.object$3}{\"\\n\"}" >"$1" 2>/dev/null &
  wait_for 30 test -s "$1" || fail "the watch on $2 did not start"
}
# wrote <object> <since>: true when the kustomize-controller log has an apply of <object> since then
wrote() {
  local out
  out="$(kubectl -n "$NS" logs deployment/kustomize-controller --since-time="$2")" || fail "could not read the kustomize-controller log"
  grep -qiE "\"${1%%/*}/${1#*/}\": ?\"configured\"" <<<"$out"
}

log "1/4 The facts after the install and after three forced reconciles"
facts "after the install"
i=0
for o in "${OBJECTS[@]}"; do read -r obj _ path _ <<<"$o"; i=$((i + 1)); watch_field "$tmp/watch-$i" "$obj" "$path"; done
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
for round in 1 2 3; do
  for ks in istio dashboard kubeflow-roles; do
    engine_sync "$ks" 300 || fail "round $round: forced reconcile of $ks failed"   # it returns when $ks is Ready
  done
  facts "after forced reconcile $round of 3"
done
for o in "${OBJECTS[@]}"; do
  read -r obj _ <<<"$o"
  ! wrote "$obj" "$since" || fail "kustomize-controller wrote $obj on a forced reconcile: an ignored field drifted"
done
log "the kustomize-controller log shows no write to the ${#OBJECTS[@]} objects"

log "2/4 A real apply of each object"
for o in "${OBJECTS[@]}"; do
  read -r obj _ <<<"$o"
  kubectl label "$obj" "$OWNER=keelson-e2e-broken" --overwrite --field-manager=keelson-e2e >/dev/null
done
upgraded=1
helm upgrade keelson "$CHART" -n "$NS" -f "$tmp/installed.yaml" --set-string 'profileNamespaceLabels.keelson\.io/e2e-ignore=1' >/dev/null
engine_ready dashboard 300 || fail "dashboard is not Ready after the change of its patch"
for ks in istio kubeflow-roles; do engine_sync "$ks" 300 || fail "reconcile of $ks failed"; done
for o in "${OBJECTS[@]}"; do
  read -r obj ks _ <<<"$o"
  [[ "$(field "$obj" ".metadata.labels['${OWNER//./\\.}']")" == "$ks" ]] || fail "$obj was not applied again: its label $OWNER is not $ks"
done
wrote "$MWC" "$since" || fail "the kustomize-controller log does not show the apply of $MWC: the log check of step 1 proves nothing"
facts "after the real apply"
(( $(jobs -pr | wc -l) == ${#OBJECTS[@]} )) || fail "a watch ended early: $(jobs -pr | wc -l) of ${#OBJECTS[@]} still run"
# shellcheck disable=SC2046  # one argument per PID
kill $(jobs -p) 2>/dev/null || true
i=0
for o in "${OBJECTS[@]}"; do
  read -r obj _ <<<"$o"; i=$((i + 1))
  [[ -s "$tmp/watch-$i" ]] || fail "the watch on $obj saw no event"
  if [[ "$obj" == "$VWC" ]]; then bad="$(grep -cv ' Fail$' "$tmp/watch-$i" || true)"; else bad="$(grep -cvE '^[A-Z]+ .+' "$tmp/watch-$i" || true)"; fi
  (( bad == 0 )) || stop "$obj lost its runtime value in $bad of $(wc -l <"$tmp/watch-$i") watch events"
  log "$obj: $(wc -l <"$tmp/watch-$i") watch event(s), the ignored field kept its runtime value in each"
done

log "3/4 Who owns each ignored field after the real apply (metadata.managedFields)"
owners() {
  for o in "${OBJECTS[@]}"; do
    read -r obj _ _ key <<<"$o"
    kubectl get "$obj" --show-managed-fields -o json | py -c 'import json, sys
def has(d): return isinstance(d, dict) and (sys.argv[1] in d or any(has(v) for v in d.values()))
who = [m["manager"] + " (" + m["operation"] + ")" for m in json.load(sys.stdin)["metadata"].get("managedFields") or [] if has(m.get("fieldsV1"))]
print("  " + sys.argv[2] + " " + sys.argv[1][2:] + ": " + (", ".join(who) or "no manager"))' "$key" "$obj"
  done
}
owners

log "4/4 The owners can still write the fields"
set_field() { kubectl patch "$1" --type=json --field-manager=keelson-e2e -p "[{\"op\":\"replace\",\"path\":\"$2\",\"value\":\"$3\"}]" >/dev/null; }
set_field "$VWC" /webhooks/0/failurePolicy Ignore
wait_for 180 is_fail || { owners; stop "istiod did not set failurePolicy to Fail again in 180s"; }
log "istiod set failurePolicy to Fail again"
set_field "$MWC" /webhooks/0/clientConfig/caBundle ""
wait_for 180 has_ca || { owners; stop "cainjector did not fill the caBundle again in 180s"; }
log "cainjector filled the caBundle again"
kubectl create clusterrole "$PROBE" --verb=get --resource=configmaps --resource-name="$PROBE" --dry-run=client -o yaml \
  | kubectl label -f - --local -o yaml rbac.authorization.kubeflow.org/aggregate-to-kubeflow-edit=true | kubectl apply -f - >/dev/null
wait_for 60 has_probe || { owners; stop "kubeflow-edit did not get the rule of the new aggregated role in 60s"; }
kubectl delete clusterrole "$PROBE" >/dev/null
log "kubeflow-edit got the rule of a new aggregated role"
# On create Flux must send the shipped failurePolicy Ignore. Left out, the API server defaults it to Fail.
watch_field "$tmp/watch-create" "$VWC" '.webhooks[*].failurePolicy'
kubectl delete "$VWC" >/dev/null
engine_sync istio 300 || fail "reconcile of istio after the delete of its webhook failed"
wait_for 180 is_fail || stop "istiod did not set failurePolicy to Fail on the new webhook in 180s"
grep -qx 'ADDED Ignore' "$tmp/watch-create" \
  || stop "the istio webhook was not created with failurePolicy Ignore; the watch saw: $(tr '\n' ',' <"$tmp/watch-create")"
log "the istio webhook was created with failurePolicy Ignore, and istiod set Fail"

helm upgrade keelson "$CHART" -n "$NS" -f "$tmp/installed.yaml" >/dev/null
upgraded=0
engine_ready dashboard 300 || fail "dashboard is not Ready after the values were put back"
facts "at the end"
log "Flux ignore check: OK"
