#!/usr/bin/env bash
# E2E (#166): ArgoCD never prunes a CRD or a PVC that a Keelson module deployed (ADR 0011).
# Run it after `make e2e` (helm install mode) with the pipelines module on, on the same Kind cluster.
#   1. Read-only: every CRD and PVC that a Keelson Application tracks has Prune=false live. The
#      mlflow-<profile> Applications are skipped (a Helm chart; docs/argocd.md says why).
#   2. It upgrades the release with tests/e2e/fixtures/prune-protection-override.yaml, which takes
#      PersistentVolumeClaim seaweedfs-pvc and CustomResourceDefinition viewers.kubeflow.org
#      out of the pipelines source. After the next sync operation of pipelines, both objects must still
#      exist with no deletionTimestamp. For the PVC, the sync result must say "ignored (no prune)" and
#      the Application must mark it requiresPruning. The CRD gets no such check: ArgoCD v3.6.3 never
#      puts its tracking annotation on a CRD (reposerver/repository/repository.go skips
#      kube.IsCRD), so a CRD that leaves the source is no longer the Application's, and ArgoCD never
#      prunes it. Prune=false on CRDs is a second guard, for a CRD that does carry tracking (#334).
#   3. It watches for more sync operations (self-heal retries, Advisor amendment 5) and prints the
#      gap between them. By default it stops after two. With PRUNE_STEADY=1 (on demand; CI leaves it off), it keeps
#      the PVC orphaned until the gap stops growing (two gaps within 10%), and prints that steady-state
#      interval. PRUNE_OBSERVE caps the wait: 600 s by default, 960 s with PRUNE_STEADY=1.
#   4. It rolls the Helm release back, waits until pipelines is Synced and Healthy, and checks that its
#      status lists both objects again.
# It refuses to run unless the kube context is kind-*. On failure it prints a KSN- code, writes
# diagnostics to .cache/e2e/diagnostics/prune-protection/, and rolls the release back.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
# shellcheck source=hack/lib/ksn.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../hack/lib/ksn.sh"

ARGOCD_NS="${ARGOCD_NS:-argocd}"
RELEASE=keelson
CHART="$E2E_ROOT/charts/keelson"
FIXTURE="$E2E_ROOT/tests/e2e/fixtures/prune-protection-override.yaml"
STEADY="${PRUNE_STEADY:-0}"
if [[ "$STEADY" == 1 ]]; then OBSERVE="${PRUNE_OBSERVE:-960}"; else OBSERVE="${PRUNE_OBSERVE:-600}"; fi
APP=pipelines
PVC_NS=kubeflow
PVC=seaweedfs-pvc
CRD=viewers.kubeflow.org

for bin in kubectl helm; do command -v "$bin" >/dev/null || fail "missing '$bin' on PATH"; done
context="$(kubectl config current-context 2>/dev/null || true)"
[[ "$context" == kind-* ]] || fail "the kube context is '${context:-none}', not kind-*; this test changes the release, so it runs on Kind only"
kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" >/dev/null 2>&1 \
  || fail "no '$APP' Application; run 'make e2e MODULES=core' first"

app_json() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o json; }
op_started() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o jsonpath='{.status.operationState.startedAt}' 2>/dev/null || true; }
op_phase() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o jsonpath='{.status.operationState.phase}' 2>/dev/null || true; }
sync_health() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o jsonpath='{.status.sync.status}/{.status.health.status}' 2>/dev/null || true; }
has_prune_false() {  # <kubectl get args...>: true when the live object has Prune=false in sync-options
  grep -qx 'Prune=false' < <(kubectl get "$@" -o jsonpath='{.metadata.annotations.argocd\.argoproj\.io/sync-options}' 2>/dev/null \
    | tr ',' '\n' | sed 's/^ *//;s/ *$//')
}
epoch() { date -u -d "$1" +%s; }
# synced_fixture: true when the last sync operation used the fixture's seaweedfs-pvc delete patch.
synced_fixture() {
  # shellcheck disable=SC2016  # $patch is YAML text, not a shell variable
  app_json | py -c '
import json, sys
src = json.load(sys.stdin)["status"].get("operationState", {}).get("syncResult", {}).get("source") or {}
ps = (src.get("kustomize") or {}).get("patches") or []
sys.exit(0 if any("$patch: delete" in (p.get("patch") or "") and sys.argv[1] in (p.get("patch") or "") for p in ps) else 1)
' "$PVC"
}
# wait_op_after <epoch>: wait up to 600s for a sync operation that started at or after <epoch> (taken
# before the upgrade) to end, on the fixture's source. An older sync, or one on the old spec, is ignored.
wait_op_after() {
  local since="$1" started phase
  for _ in $(seq 1 120); do
    started="$(op_started)"; phase="$(op_phase)"
    if [[ -n "$started" && "$phase" =~ ^(Succeeded|Failed|Error)$ ]] && (( $(epoch "$started") >= since )) && synced_fixture; then
      printf '%s\n' "$started"; return 0
    fi
    sleep 5
  done
  return 1
}

diagnostics() {
  local d="$E2E_CACHE/diagnostics/prune-protection"
  mkdir -p "$d"
  log "Writing diagnostics to $d"
  app_json >"$d/pipelines-application.json" 2>&1 || true
  kubectl -n "$PVC_NS" get pvc -o yaml >"$d/pvcs.yaml" 2>&1 || true
  kubectl get crd "$CRD" -o yaml --show-managed-fields >"$d/crd.yaml" 2>&1 || true
  helm history "$RELEASE" -n "$ARGOCD_NS" >"$d/helm-history.txt" 2>&1 || true
}
rolled_back=1
rollback() {
  (( rolled_back == 0 )) || return 0
  helm rollback "$RELEASE" "$revision" -n "$ARGOCD_NS" --wait=false >/dev/null && rolled_back=1
}
cleanup() {  # registered with on_exit: reads E2E_EXIT_RC, and lib.sh exits with it
  if (( E2E_EXIT_RC != 0 )); then diagnostics; rollback || true; fi
}
on_exit cleanup
revision="$(helm status "$RELEASE" -n "$ARGOCD_NS" -o json | py -c 'import json,sys;print(json.load(sys.stdin)["version"])')" \
  || fail "could not read the revision of release $RELEASE"

# 1. Every CRD and PVC that a Keelson Application tracks has Prune=false live.
log "1/4 Checking that every tracked CRD and PVC has Prune=false"
missing=""
tracked="$(kubectl -n "$ARGOCD_NS" get applications.argoproj.io -l app.kubernetes.io/part-of=keelson -o json | py -c '
import json, sys
for a in json.load(sys.stdin)["items"]:
    if a["metadata"].get("labels", {}).get("keelson.io/module") == "mlflow":
        continue  # a Helm chart source: not covered (ADR 0011 point 6)
    for r in a.get("status", {}).get("resources") or []:
        if r.get("kind") in ("CustomResourceDefinition", "PersistentVolumeClaim") and not r.get("requiresPruning"):
            print(a["metadata"]["name"], r["kind"], r.get("namespace") or "-", r["name"])
')" || fail "could not read the resources that the Keelson Applications track"
[[ -n "$tracked" ]] || fail "no Keelson Application tracks a CRD or a PVC, so step 1 has nothing to check"
while read -r app kind ns name; do
  [[ -n "$kind" ]] || continue
  if [[ "$kind" == CustomResourceDefinition ]]; then args=(crd "$name"); else args=(-n "$ns" pvc "$name"); fi
  has_prune_false "${args[@]}" || missing+=" $app:$kind/$name"
done <<<"$tracked"
[[ -z "$missing" ]] || fail "$(ksn KSN-011 "tracked CRDs or PVCs without Prune=false live:$missing")"
has_prune_false -n "$PVC_NS" pvc "$PVC" || fail "$(ksn KSN-011 "PersistentVolumeClaim $PVC_NS/$PVC has no Prune=false live (is pipelines on?)")"
has_prune_false crd "$CRD" || fail "$(ksn KSN-011 "CustomResourceDefinition $CRD has no Prune=false live (is pipelines on?)")"

# 2. Take both objects out of the source. ArgoCD must keep them.
log "2/4 Upgrading Keelson with the prune-protection override"
since="$(date -u +%s)"
rolled_back=0
helm upgrade "$RELEASE" "$CHART" -n "$ARGOCD_NS" --reuse-values -f "$FIXTURE" >/dev/null
first="$(wait_op_after "$since")" || fail "$(ksn KSN-012 "no sync operation of $APP ended within 600s after the upgrade")"
log "  sync operation started at $first ended: $(op_phase)"
kubectl -n "$PVC_NS" get pvc "$PVC" >/dev/null 2>&1 || fail "$(ksn KSN-012 "PersistentVolumeClaim $PVC_NS/$PVC was pruned")"
kubectl get crd "$CRD" >/dev/null 2>&1 || fail "$(ksn KSN-012 "CustomResourceDefinition $CRD was pruned")"
problems="$(app_json | py -c '
import json, sys
app = json.load(sys.stdin)
pvc = ("PersistentVolumeClaim", sys.argv[1])
crd = ("CustomResourceDefinition", sys.argv[2])
out = []
results = {(r.get("kind"), r.get("name")): r for r in app["status"].get("operationState", {}).get("syncResult", {}).get("resources") or []}
tracked = {(r.get("kind"), r.get("name")): r for r in app["status"].get("resources") or []}
msg = (results.get(pvc) or {}).get("message", "")
if "ignored (no prune)" not in msg:
    out.append(f"{pvc[0]}/{pvc[1]}: sync result message is {msg!r}, not ignored (no prune)")
if not (tracked.get(pvc) or {}).get("requiresPruning"):
    out.append(f"{pvc[0]}/{pvc[1]}: status.resources does not mark it requiresPruning")
# ArgoCD does not track a CRD, so it normally leaves no sync result. If it reports one, it must be a skipped prune.
crd_msg = (results.get(crd) or {}).get("message")
if crd in results and "ignored (no prune)" not in (crd_msg or ""):
    out.append(f"{crd[0]}/{crd[1]}: sync result message is {crd_msg!r}")
print("; ".join(out))
' "$PVC" "$CRD")"
[[ -z "$problems" ]] || fail "$(ksn KSN-012 "$problems")"
for args in "-n $PVC_NS pvc $PVC" "crd $CRD"; do
  # shellcheck disable=SC2086  # split on purpose
  ts="$(kubectl get $args -o jsonpath='{.metadata.deletionTimestamp}')"
  [[ -z "$ts" ]] || fail "$(ksn KSN-012 "$args has deletionTimestamp $ts")"
done
log "  both objects kept: the PVC ignored (no prune) and requiresPruning; the CRD untracked, as ArgoCD never tracks a CRD"

# 3. Self-heal retries (Advisor amendment 5): the gap between sync operations while the PVC is an orphan.
if [[ "$STEADY" == 1 ]]; then
  log "3/4 Measuring the steady-state gap between sync operations of $APP, for up to ${OBSERVE}s"
else
  log "3/4 Watching for two more sync operations of $APP, for up to ${OBSERVE}s"
fi
last="$first"; gaps=(); steady=""; t0="$(date +%s)"
while (( $(date +%s) - t0 < OBSERVE )); do
  now="$(op_started)"
  if [[ -n "$now" && "$now" != "$last" ]]; then
    gap=$(( $(epoch "$now") - $(epoch "$last") ))
    gaps+=("$gap")
    log "  sync operation ${#gaps[@]} started at $now, ${gap}s after the one before"
    last="$now"
    if (( ${#gaps[@]} >= 2 )); then
      [[ "$STEADY" == 1 ]] || break
      prev="${gaps[-2]}"
      if (( gap * 10 <= prev * 11 )); then steady="$gap"; break; fi  # the gap stopped growing
    fi
  fi
  sleep 5
done
quiet=$(( $(date -u +%s) - $(epoch "$last") ))
log "  sync-loop: gaps (s): ${gaps[*]:-none}; ${#gaps[@]} more sync operation(s) in $(( $(date +%s) - t0 ))s; ${quiet}s since the last one"
if [[ -n "$steady" ]]; then
  if (( steady >= 300 )); then verdict="at or above 300s"; else verdict="below 300s: report it to the Advisor (amendment 5)"; fi
  log "  sync-loop: steady state: a new sync every ${steady}s ($verdict)"
elif [[ "$STEADY" == 1 ]]; then
  log "  sync-loop: no steady state within ${OBSERVE}s (the gap was still growing, or the syncs stopped)"
fi

# 4. Roll back. pipelines lists both objects again, and is Synced and Healthy.
log "4/4 Rolling release $RELEASE back to revision $revision"
rollback || fail "helm rollback to revision $revision failed"
state=""
for _ in $(seq 1 120); do
  state="$(sync_health)"
  tracked="$(app_json | py -c '
import json, sys
r = {(x.get("kind"), x.get("name")): x for x in json.load(sys.stdin)["status"].get("resources") or []}
ok = all(k in r and not r[k].get("requiresPruning") for k in (("PersistentVolumeClaim", sys.argv[1]), ("CustomResourceDefinition", sys.argv[2])))
print("yes" if ok else "no")
' "$PVC" "$CRD")"
  [[ "$state" == "Synced/Healthy" && "$tracked" == yes ]] && break
  sleep 5
done
[[ "$state" == "Synced/Healthy" ]] || fail "$(ksn KSN-012 "$APP is ${state:-unknown}, not Synced/Healthy, 600s after the rollback")"
[[ "$tracked" == yes ]] || fail "$(ksn KSN-012 "$APP does not track $PVC and $CRD again after the rollback")"

log "prune-protection: OK"
