#!/usr/bin/env bash
# E2E (#170): the Model Registry keeps PVC metadata-postgres when hub.modelRegistry.profile changes
# and when its Application is deleted with cascade. Run it after `make e2e MODULES=hub` (helm
# install mode), on the same cluster. The steps are in tests/e2e/README.md ("Hub profile move").
# The exit hook restores the saved values from any step, removes the finalizer it added, and deletes
# only the test-only PVC and Profile in ml-team-2, never the PVC in ml-team. It can run twice in a row.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ARGOCD_NS="${ARGOCD_NS:-argocd}"
RELEASE=keelson
APP=model-registry
CHART="$E2E_ROOT/charts/keelson"
SCENARIO="$E2E_ROOT/tests/e2e/scenarios/hub-move/values.yaml"
OLD=ml-team
NEW=ml-team-2
PVC=metadata-postgres
MODEL=keelson-e2e-170
FINALIZER=resources-finalizer.argocd.argoproj.io
DEPLOYS=(model-registry-db model-registry-deployment model-registry-ui)
API=/api/model_registry/v1alpha3/registered_models
SELF_HEAL_WAIT="${SELF_HEAL_WAIT:-90}"

for bin in kubectl helm curl; do command -v "$bin" >/dev/null || fail "missing '$bin' on PATH"; done
kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" >/dev/null 2>&1 \
  || fail "no '$APP' Application; run 'make e2e MODULES=hub' first"

mkdir -p "$E2E_CACHE"
installed="$E2E_CACHE/hub-profile-move-installed-values.yaml"
helm get values "$RELEASE" -n "$ARGOCD_NS" -o yaml >"$installed" \
  || fail "could not read the values of release $RELEASE (this check needs a helm install, not root-app)"
grep -q 'selfSource' "$installed" || fail "the release has no keelson.selfSource override; run 'make e2e MODULES=hub' first"
[[ "$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['hub']['modelRegistry']['profile'])" "$installed")" == "$OLD" ]] \
  || fail "the release does not have hub.modelRegistry.profile $OLD; run 'make e2e MODULES=hub' first"

# Helm replaces whole lists, so the move values are the installed profiles plus the scenario's.
moved="$E2E_CACHE/hub-profile-move-values.yaml"
py -c '
import sys, yaml
inst, scen = (yaml.safe_load(open(f)) or {} for f in sys.argv[1:3])
scen["profiles"] = (inst.get("profiles") or []) + scen["profiles"]
yaml.safe_dump(scen, open(sys.argv[3], "w"))' "$installed" "$SCENARIO" "$moved"

app_json() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o json; }
app_field() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o jsonpath="$1"; }
pvc_uid() { kubectl -n "$1" get pvc "$PVC" -o jsonpath='{.metadata.uid}'; }
# status.history is capped at revisionHistoryLimit (default 10), so also log the highest history id, which
# keeps growing, and the start time of the last operation.
sync_marks() {
  app_json | py -c '
import json, sys
s = json.load(sys.stdin).get("status", {})
h = s.get("history") or []
print("history %d entries, max id %s, last operation started %s" % (len(h), max([x.get("id", 0) for x in h], default=0),
      (s.get("operationState") or {}).get("startedAt", "none")))'
}

wait_for() {  # wait_for <seconds> <description> <command...>
  local secs="$1" what="$2"; shift 2
  local end=$(( SECONDS + secs ))
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < end )) || fail "$what: not true after ${secs}s"
    sleep 5
  done
}
app_ok() { [[ "$(app_field '{.status.sync.status}/{.status.health.status}')" == Synced/Healthy ]]; }
app_gone() { ! kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" >/dev/null 2>&1; }
deploys_gone() { [[ -z "$(kubectl -n "$1" get deployment "${DEPLOYS[@]}" --ignore-not-found -o name 2>/dev/null)" ]]; }
deploys_exist() { kubectl -n "$1" get deployment "${DEPLOYS[@]}" >/dev/null 2>&1; }
rollout() {  # rollout <namespace>: the three registry Deployments exist and finish their rollout
  local d
  wait_for 600 "registry Deployments in $1" deploys_exist "$1"
  for d in "${DEPLOYS[@]}"; do
    kubectl -n "$1" rollout status "deployment/$d" --timeout=300s >/dev/null || fail "$d did not roll out in $1"
  done
}

# The PVC's sync-options, compared as a set of options.
check_annotation() {  # check_annotation <namespace>
  local raw
  raw="$(kubectl -n "$1" get pvc "$PVC" -o jsonpath='{.metadata.annotations.argocd\.argoproj\.io/sync-options}')" \
    || fail "no PVC $PVC in $1"
  py -c 'import sys;o={x.strip() for x in sys.argv[1].split(",") if x.strip()};sys.exit(o!={"Prune=false","Delete=false"})' "$raw" \
    || fail "PVC $PVC in $1 has sync-options '$raw', not Prune=false,Delete=false"
}

# registry_forward <namespace>: port-forward svc/model-registry-service to a free local port.
REG_PF_PID=""
registry_forward() {
  local _
  if [[ -n "$REG_PF_PID" ]]; then kill "$REG_PF_PID" 2>/dev/null || true; fi
  REG_PORT="$(py -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')"
  kubectl -n "$1" port-forward svc/model-registry-service "$REG_PORT:8080" >"$E2E_CACHE/hub-profile-move-pf.log" 2>&1 &
  REG_PF_PID=$!
  for _ in $(seq 1 30); do
    if curl -s -o /dev/null "http://127.0.0.1:$REG_PORT$API"; then return 0; fi
    kill -0 "$REG_PF_PID" 2>/dev/null || fail "port-forward exited: $(cat "$E2E_CACHE/hub-profile-move-pf.log")"
    sleep 2
  done
  fail "the registry in $1 did not answer on localhost:$REG_PORT after 60s"
}
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'if [[ -n "$REG_PF_PID" ]]; then kill "$REG_PF_PID" 2>/dev/null; fi'
model_listed() {
  curl -sf "http://127.0.0.1:$REG_PORT$API?pageSize=100" \
    | py -c 'import json,sys;sys.exit(sys.argv[1] not in [m.get("name") for m in json.load(sys.stdin).get("items") or []])' "$MODEL"
}

diagnostics() {
  local d="$E2E_CACHE/diagnostics/hub-profile-move" ns
  mkdir -p "$d" && log "Writing diagnostics to $d"
  app_json >"$d/application.json" 2>&1 || true
  for ns in "$OLD" "$NEW"; do kubectl -n "$ns" get pvc,pods -o wide >"$d/$ns.txt" 2>&1 || true; done
}
ADDED_FINALIZER=0
cleanup() {  # registered with on_exit: reads E2E_EXIT_RC, and lib.sh exits with it
  if (( E2E_EXIT_RC != 0 )); then diagnostics; fi
  log "Cleaning up"
  if (( ADDED_FINALIZER )) && ! app_gone; then
    # Remove only the finalizer this script added, so a stuck delete can finish.
    kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o json \
      | py -c 'import json,sys;f=json.load(sys.stdin)["metadata"].get("finalizers") or [];print(json.dumps({"metadata":{"finalizers":[x for x in f if x!=sys.argv[1]]}}))' "$FINALIZER" \
      | kubectl -n "$ARGOCD_NS" patch applications.argoproj.io "$APP" --type merge --patch-file /dev/stdin >/dev/null 2>&1 || true
  fi
  if [[ -n "$(app_field '{.metadata.deletionTimestamp}' 2>/dev/null)" ]]; then
    local end=$(( SECONDS + 120 ))
    while ! app_gone && (( SECONDS < end )); do sleep 5; done
  fi
  helm upgrade "$RELEASE" "$CHART" -n "$ARGOCD_NS" -f "$installed" >/dev/null 2>&1 \
    || log "WARNING: could not restore release $RELEASE to $installed; run: helm upgrade $RELEASE $CHART -n $ARGOCD_NS -f $installed"
  # Test-only objects in ml-team-2. The PVC in ml-team is never deleted here.
  kubectl -n "$NEW" delete pvc "$PVC" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  kubectl delete profile "$NEW" --ignore-not-found --wait=false >/dev/null 2>&1 || true
}
on_exit cleanup

# A second run waits until the first run's ml-team-2 namespace is gone.
wait_for 300 "namespace $NEW gone (from an earlier run)" bash -c "! kubectl get namespace '$NEW'"

# 1. The annotation, and the PVC UID.
log "1/7 PVC $PVC in $OLD has Prune=false,Delete=false"
check_annotation "$OLD"
uid_old="$(pvc_uid "$OLD")"

# 2. A registered model in the old registry. A second run finds the one from the first run.
log "2/7 Registered model $MODEL in $OLD"
registry_forward "$OLD"
if model_listed; then
  log "  $MODEL is already there (an earlier run)"
else
  curl -sf -X POST -H 'Content-Type: application/json' -d "{\"name\": \"$MODEL\"}" \
    "http://127.0.0.1:$REG_PORT$API" >/dev/null || fail "could not create registered model $MODEL"
  model_listed || fail "registered model $MODEL is not listed after it was created"
fi

# 3. Move the registry.
log "3/7 Upgrading with $moved (the installed profiles, plus $SCENARIO: profile $NEW)"
helm upgrade "$RELEASE" "$CHART" -n "$ARGOCD_NS" -f "$installed" -f "$moved" >/dev/null
wait_for 600 "namespace $NEW" kubectl get namespace "$NEW"
rollout "$NEW"
check_annotation "$NEW"
uid_new="$(pvc_uid "$NEW")"

# 4. The old namespace: Deployments pruned, PVC kept.
log "4/7 In $OLD: Deployments pruned, PVC $PVC kept"
wait_for 300 "registry Deployments pruned in $OLD" deploys_gone "$OLD"
[[ "$(pvc_uid "$OLD")" == "$uid_old" ]] || fail "PVC $PVC in $OLD has a new UID: it was deleted"
requires_pruning() {
  app_json | py -c '
import json, sys
r = json.load(sys.stdin).get("status", {}).get("resources") or []
sys.exit(not any(x.get("kind") == "PersistentVolumeClaim" and x.get("namespace") == sys.argv[1]
                 and x.get("name") == sys.argv[2] and x.get("requiresPruning") for x in r))' "$OLD" "$PVC"
}
wait_for 300 "Application $APP lists PVC $OLD/$PVC with requiresPruning" requires_pruning
log "  $APP is $(app_field '{.status.sync.status}'), with $OLD/$PVC requiresPruning (expected)"
log "  self-heal: waiting ${SELF_HEAL_WAIT}s; before: $(sync_marks)"
samples=0 running=0 end=$(( SECONDS + SELF_HEAL_WAIT ))
while (( SECONDS < end )); do  # sample the operation phase every 5s
  samples=$(( samples + 1 ))
  if [[ "$(app_field '{.status.operationState.phase}' 2>/dev/null)" == Running ]]; then running=$(( running + 1 )); fi
  sleep 5
done
log "  self-heal: after: $(sync_marks); operation Running in $running of $samples samples (sync status $(app_field '{.status.sync.status}'))"
op_ok() { [[ "$(app_field '{.status.operationState.phase}')" == Succeeded ]]; }
wait_for 60 "last operation of $APP Succeeded (not stuck Syncing)" op_ok
[[ "$(app_field '{.status.health.status}')" == Healthy ]] || fail "$APP is not Healthy after the move"
rollout "$NEW"
[[ "$(pvc_uid "$OLD")" == "$uid_old" ]] || fail "PVC $PVC in $OLD has a new UID after ${SELF_HEAL_WAIT}s"

# 5. Delete=false: cascade delete keeps both PVCs.
log "5/7 Cascade delete of Application $APP"
if [[ " $(app_field '{.metadata.finalizers[*]}') " != *" $FINALIZER "* ]]; then
  app_json | py -c 'import json,sys;f=json.load(sys.stdin)["metadata"].get("finalizers") or [];print(json.dumps({"metadata":{"finalizers":f+[sys.argv[1]]}}))' "$FINALIZER" \
    | kubectl -n "$ARGOCD_NS" patch applications.argoproj.io "$APP" --type merge --patch-file /dev/stdin >/dev/null \
    || fail "could not add $FINALIZER to $APP"
  ADDED_FINALIZER=1
fi
kubectl -n "$ARGOCD_NS" delete applications.argoproj.io "$APP" --wait=false >/dev/null
wait_for 300 "Application $APP deleted" app_gone
ADDED_FINALIZER=0
wait_for 120 "registry Deployments deleted in $NEW (the cascade)" deploys_gone "$NEW"
[[ "$(pvc_uid "$NEW")" == "$uid_new" ]] || fail "PVC $PVC in $NEW is gone or new after the cascade delete"
[[ "$(pvc_uid "$OLD")" == "$uid_old" ]] || fail "PVC $PVC in $OLD is gone or new after the cascade delete"
log "  both PVCs kept; Deployments in $NEW deleted"

# 6. Move back: the old PVC and its data.
log "6/7 Upgrading back to the saved values (profile $OLD)"
helm upgrade "$RELEASE" "$CHART" -n "$ARGOCD_NS" -f "$installed" >/dev/null
wait_for 120 "Application $APP back" kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP"
rollout "$OLD"
[[ "$(pvc_uid "$OLD")" == "$uid_old" ]] || fail "PVC $PVC in $OLD has a new UID after the move back"
registry_forward "$OLD"
wait_for 120 "registered model $MODEL listed in $OLD" model_listed
log "  $MODEL is back in $OLD"

# 7. Clean up the test-only objects; the Application ends Synced/Healthy.
log "7/7 Deleting PVC $NEW/$PVC and Profile $NEW"
kubectl -n "$NEW" delete pvc "$PVC" --ignore-not-found --wait=false >/dev/null
kubectl delete profile "$NEW" --ignore-not-found --wait=false >/dev/null
wait_for 300 "$APP Synced/Healthy" app_ok

log "hub-profile-move: OK"
