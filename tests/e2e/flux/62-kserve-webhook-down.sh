#!/usr/bin/env bash
# scopes: kserve:helm@flux
# Flux check (#435, ADR 0012): what happens to the kserve Kustomization when kserve-controller-manager is down.
# Flux sends a dry run of the objects on every reconcile, and this controller serves the webhook of the 15 ClusterServingRuntimes.
#   0. Before anything: no Warning event of kserve names the webhook, so the install did not meet it.
#   1. Controller at 0 replicas: a forced reconcile fails and the message names the webhook. With drift on one
#      object of each stage, Flux repairs the ClusterRole (its first stage: CRDs, ClusterRoles, Namespaces) and
#      nothing after it. A model pod and an InferenceService are refused too (server-side dry runs).
#   2. Controller back: the next reconcile is Ready, with no other action.
#   3. The stuck case: controller at 0 and a changed value (`domain`) for kserve. The value does not reach the cluster.
#      Then the check runs the one command of docs/flux.md ("KServe controller down"), as the page prints it, and
#      forces nothing: Flux applies the value on its next try and makes the webhook configuration again.
#   4. Ignore (ADR 0012 point 5): after three forced reconciles and the apply of step 3, the aggregated
#      ClusterRole kubeflow-kserve-admin has the rules and the resourceVersion it had at the start.
# The controller is "down" by replicas, not by a broken image: Flux does not own `replicas`, so it stays down.
# Every exit restores the replicas, the installed values, the webhook configuration and a Ready kserve (90-data-safety.sh runs next).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

NS="$(engine_namespace)"
KS=kserve
DEPLOY=kserve-controller-manager
VWC=validatingwebhookconfigurations.admissionregistration.k8s.io/clusterservingruntime.serving.kserve.io
WEBHOOK=clusterservingruntime.kserve-webhook-server.validator
ROLE=clusterroles.rbac.authorization.k8s.io/kubeflow-kserve-admin
RUNTIME=clusterservingruntimes.serving.kserve.io/kserve-sklearnserver
DOMAIN=kubeflow.test
PROFILE="${PROFILE:-kubeflow-user-example-com}"
STAGE1=(clusterroles.rbac.authorization.k8s.io kserve-manager-role) STAGE2=(-n kserve configmaps inferenceservice-config)
SCENARIO="$E2E_ROOT/tests/e2e/scenarios/kserve-domain/values.yaml"
DOC="$E2E_ROOT/docs/flux.md"
tmp="$(mktemp -d)"
upgraded=0 restored=0
k() { kubectl --request-timeout=30s "$@"; }
wait_for() {   # wait_for <seconds> <command...>
  local end=$(( SECONDS + $1 )); shift
  until "$@" >/dev/null 2>&1; do (( SECONDS < end )) || return 1; sleep 5; done
}
replicas() { k -n kserve get deployment "$DEPLOY" -o jsonpath='{.spec.replicas}'; }
# The manager is not kubectl's: Flux takes over what a manager named kubectl* wrote, and would then own `replicas`.
scale() { k -n kserve patch deployment "$DEPLOY" --type=merge --field-manager=keelson-e2e -p "{\"spec\":{\"replicas\":$1}}" >/dev/null; }
down() {
  if ! { scale 0 && k -n kserve wait --for=delete pod -l control-plane="$DEPLOY" --timeout=180s >/dev/null; }; then fail "could not scale $DEPLOY to 0, or its pods are still there"; fi
}
# answers: the webhook lets an update of a ClusterServingRuntime through (a server-side dry run, nothing is written)
answers() { k label "$RUNTIME" keelson.io/e2e-probe=1 --overwrite --dry-run=server; }
up() { scale "$1" && k -n kserve rollout status deployment "$DEPLOY" --timeout=300s >/dev/null && wait_for 180 answers; }
uid() { k get "$1" --ignore-not-found -o jsonpath='{.metadata.uid}'; }
ingress_domain() {
  k -n kserve get configmap inferenceservice-config -o json \
    | py -c 'import json,sys; print(json.loads(json.load(sys.stdin)["data"]["ingress"]).get("ingressDomain", ""))'
}
landed() { [[ "$(ingress_domain)" == "$DOMAIN" ]]; }
ready_condition() {   # "<status> <message>" of the Ready condition of the kserve Kustomization
  k -n "$NS" get kustomizations.kustomize.toolkit.fluxcd.io "$KS" \
    -o jsonpath='{.status.conditions[?(@.type=="Ready")].status} {.status.conditions[?(@.type=="Ready")].message}'
}
# objects: kind, namespace, name and resourceVersion of what kserve applied, without the kinds whose status changes by itself
objects() {
  k get clusterservingruntimes.serving.kserve.io,clusterstoragecontainers.serving.kserve.io,configmaps,services,serviceaccounts,validatingwebhookconfigurations.admissionregistration.k8s.io,mutatingwebhookconfigurations.admissionregistration.k8s.io,clusterroles.rbac.authorization.k8s.io,clusterrolebindings.rbac.authorization.k8s.io \
    -A -l "kustomize.toolkit.fluxcd.io/name=$KS" --no-headers \
    -o custom-columns=KIND:.kind,NS:.metadata.namespace,NAME:.metadata.name,RV:.metadata.resourceVersion | LC_ALL=C sort
}
# drift / flux_label <object...>: break, or print, the namespace label that Flux sets on every object it applies
drift() { k label "$@" kustomize.toolkit.fluxcd.io/namespace=keelson-e2e-broken --overwrite --field-manager=keelson-e2e >/dev/null; }
flux_label() { k get "$@" -o jsonpath='{.metadata.labels.kustomize\.toolkit\.fluxcd\.io/namespace}'; }
refused() {   # refused <webhook> <command...>: the command fails, and the error names the webhook
  local out; ! out="$("${@:2}" 2>&1)" || fail "$1 let a request through with $DEPLOY down"
  [[ "$out" == *"$1"* ]] || fail "want a refusal that names webhook $1, got: $out"
}
stuck() { local c; c="$(ready_condition)" && [[ "$c" == "False "* && "$c" == *"$WEBHOOK"* ]]; }
# webhook_warnings: sets `warnings` to how many Warning events of the kserve Kustomization name the webhook. Events live for one hour.
webhook_warnings() {
  local out
  out="$(k -n "$NS" get events --field-selector "involvedObject.kind=Kustomization,involvedObject.name=$KS,type=Warning" \
    -o jsonpath='{range .items[*]}{.message}{"\n"}{end}')" || fail "could not read the events of $KS"
  warnings="$(grep -c "$WEBHOOK" <<<"$out" || true)"
}
restore() {   # 0 only when the cluster is as the check found it
  local ok=0 try
  [[ "$(replicas)" == "$was_replicas" ]] || scale "$was_replicas" || ok=1
  if (( upgraded )); then helm upgrade keelson "$E2E_ROOT/charts/keelson" -n "$NS" -f "$tmp/installed.yaml" >/dev/null || ok=1; fi
  up "$was_replicas" || { echo "restore: $DEPLOY is not up, or its webhook does not answer" >&2; ok=1; }
  for try in 1 2 3; do engine_sync "$KS" 300 && break; (( try < 3 )) || ok=1; done   # a dependency may still be settling
  [[ -n "$(uid "$VWC")" ]] || { echo "restore: $VWC is not there" >&2; ok=1; }
  [[ "$(ingress_domain)" == "$was_domain" ]] || { echo "restore: ingressDomain is '$(ingress_domain)', not '$was_domain'" >&2; ok=1; }
  return "$ok"
}
cleanup() {
  if (( ! restored )) && [[ -n "${was_replicas:-}" ]]; then
    restore || printf '::error::kserve-webhook-down: the cluster is not restored; the checks after this one are not valid\n' >&2
  fi
  rm -rf "$tmp"
}
on_exit cleanup

[[ "$E2E_ENGINE" == flux ]] || fail "this check needs E2E_ENGINE=flux"
# The way out, as docs/flux.md prints it: one sh block with one command. A docs change that breaks it fails here.
section="$(awk '/^### KServe controller down/ {s=1; next} /^##/ {s=0} s' "$DOC")"
block="$(awk '/^```sh$/ {f=1; next} /^```$/ {f=0} f' <<<"$section")"
[[ "$(grep -c '^```sh$' <<<"$section")" == 1 && "$(grep -c . <<<"$block")" == 1 ]] \
  || fail "docs/flux.md, 'KServe controller down', must have exactly one sh block with one command (#435 stop condition)"

engine_ready "$KS" 600 || fail "$KS is not Ready before the check"
was_domain="$(ingress_domain)"; rules="$(k get "$ROLE" -o jsonpath='{.rules}')"; role_rv="$(k get "$ROLE" -o jsonpath='{.metadata.resourceVersion}')"
[[ "$was_domain" != "$DOMAIN" ]] || fail "ingressDomain is already $DOMAIN: the check would prove nothing"
[[ -n "$rules" && "$rules" != "[]" ]] || fail "$ROLE has no rules after the install (upstream ships rules: [])"
helm get values keelson -n "$NS" -o yaml >"$tmp/installed.yaml" || fail "could not read the values of release keelson"
was_replicas="$(replicas)"
# A stop condition of #435: the install must not have met the webhook. Step 1 shows that this read can see it.
webhook_warnings
[[ "$warnings" == 0 ]] || fail "STOP (#435): $KS already failed on webhook $WEBHOOK before this check, so on the install or in the domain check"
(( was_replicas > 0 )) || fail "$DEPLOY has $was_replicas replicas before the check"

log "1/4 $DEPLOY at 0 replicas: a reconcile of $KS fails on the webhook, after its first stage"
for round in 1 2 3; do engine_sync "$KS" 300 || fail "forced reconcile $round of 3 failed with the controller up"; done
down
for o in STAGE1 STAGE2; do declare -n obj="$o"; drift "${obj[@]}" || fail "could not change the Flux label of ${obj[*]}"; done
objects >"$tmp/before"
(( $(grep -c '^ClusterServingRuntime ' "$tmp/before") >= 1 )) || fail "kserve applied no ClusterServingRuntime: the check would prove nothing"
! engine_sync "$KS" 240 2>/dev/null || fail "the reconcile of $KS passed with $DEPLOY down, so this check proves nothing"
stuck || fail "want Ready False with a message that names webhook $WEBHOOK, got: $(ready_condition)"
log "  Ready $(ready_condition | cut -c1-400)"
changed="$(objects | LC_ALL=C comm -13 "$tmp/before" - | awk '{print $1 "/" $3}' | paste -sd, -)"
[[ "$changed" == "ClusterRole/${STAGE1[1]}" && "$(flux_label "${STAGE1[@]}")" == "$NS" ]] \
  || fail "want the failed reconcile to repair ${STAGE1[1]} (first stage) and to write nothing else, but it wrote: ${changed:-nothing}"
printf 'apiVersion: serving.kserve.io/v1beta1\nkind: InferenceService\nmetadata: {name: keelson-e2e-probe}\nspec: {predictor: {sklearn: {storageUri: "gs://x/y"}}}\n' >"$tmp/isvc.yaml"
refused inferenceservice.kserve-webhook-server.defaulter k -n "$PROFILE" create -f "$tmp/isvc.yaml" --dry-run=server
refused inferenceservice.kserve-webhook-server.pod-mutator k -n "$PROFILE" run keelson-e2e-probe --image=keelson.invalid/probe:0 \
  -l serving.kserve.io/inferenceservice=keelson-e2e-probe --dry-run=server
[[ "$(replicas)" == 0 ]] || fail "Flux changed the replicas of $DEPLOY"
webhook_warnings
(( warnings > 0 )) || fail "no Warning event of $KS names the webhook: the read before step 1 proves nothing"
log "  of $(wc -l <"$tmp/before") objects Flux wrote only $changed; ${STAGE2[3]} kept its drift. No model pod or InferenceService can be created"
log "  before this step no event of $KS named the webhook, now $warnings do"

log "2/4 $DEPLOY back: the next reconcile is Ready"
up "$was_replicas" || fail "$DEPLOY did not come back, or its webhook does not answer"
engine_sync "$KS" 300 || fail "$KS is not Ready after the controller came back"
[[ "$(flux_label "${STAGE2[@]}")" == "$NS" ]] || fail "Flux did not repair ${STAGE2[3]} once the controller was back: its drift in step 1 proves nothing"

log "3/4 The stuck case: the controller is down and a change for $KS waits"
down
vwc="$(uid "$VWC")"; [[ -n "$vwc" ]] || fail "$VWC is not there"
upgraded=1
helm upgrade keelson "$E2E_ROOT/charts/keelson" -n "$NS" -f "$tmp/installed.yaml" -f "$SCENARIO" >/dev/null || fail "helm upgrade with domain $DOMAIN failed"
engine_ready knative-serving 600 || fail "knative-serving, a dependency of $KS, is not Ready with domain $DOMAIN"
wait_for 600 stuck || fail "want Ready False with a message that names webhook $WEBHOOK, got: $(ready_condition)"
! landed || fail "ingressDomain is $DOMAIN although the reconcile failed: the stuck case is not a stuck case"
log "  the change is not in the cluster: ingressDomain is '$(ingress_domain)'"
log "  the way out, from docs/flux.md: $block"
bash -euo pipefail -c "$block" || fail "the command of docs/flux.md failed as written"
wait_for 600 landed || fail "ingressDomain is '$(ingress_domain)' 600s after the way out, want $DOMAIN (#435 stop condition): $(ready_condition)"
log "  the change is in the cluster: ingressDomain is $DOMAIN. Nothing was forced"
new_vwc() { local u; u="$(uid "$VWC")" && [[ -n "$u" && "$u" != "$vwc" ]]; }
wait_for 300 new_vwc || fail "Flux did not make $VWC again"
log "  Flux made $VWC again (UID $vwc -> $(uid "$VWC")); $DEPLOY has $(replicas) replicas"

log "4/4 Restore, then the ignored rules of $ROLE"
restore || fail "the cluster is not as the check found it (lines above)"
restored=1
[[ "$(k get "$ROLE" -o jsonpath='{.rules}')" == "$rules" ]] || fail "the rules of $ROLE changed (ADR 0012 point 5)"
[[ "$(k get "$ROLE" -o jsonpath='{.metadata.resourceVersion}')" == "$role_rv" ]] \
  || fail "$ROLE was written during the check: its resourceVersion changed (ADR 0012 point 5)"
log "  $ROLE: the same rules and resourceVersion $role_rv after 3 forced reconciles and a real apply of $KS"
log "KServe webhook-down check: OK"
