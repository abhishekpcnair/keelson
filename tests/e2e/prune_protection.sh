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
#      prunes it. Prune=false on CRDs is a second guard, for a CRD that does carry tracking.
#   3. It watches for more sync operations (self-heal retries, Advisor amendment 5) for up to
#      PRUNE_OBSERVE seconds (default 600), and prints the interval between them.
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
OBSERVE="${PRUNE_OBSERVE:-600}"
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
  kubectl get "$@" -o jsonpath='{.metadata.annotations.argocd\.argoproj\.io/sync-options}' 2>/dev/null \
    | tr ',' '\n' | sed 's/^ *//;s/ *$//' | grep -qx 'Prune=false'
}
# wait_op_after <startedAt>: wait up to 600s for a sync operation that started after <startedAt> to end.
wait_op_after() {
  local before="$1" started phase
  for _ in $(seq 1 120); do
    started="$(op_started)"; phase="$(op_phase)"
    if [[ -n "$started" && "$started" != "$before" && "$phase" =~ ^(Succeeded|Failed|Error)$ ]]; then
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
while read -r app kind ns name; do
  [[ -n "$kind" ]] || continue
  if [[ "$kind" == CustomResourceDefinition ]]; then args=(crd "$name"); else args=(-n "$ns" pvc "$name"); fi
  has_prune_false "${args[@]}" || missing+=" $app:$kind/$name"
done < <(kubectl -n "$ARGOCD_NS" get applications.argoproj.io -l app.kubernetes.io/part-of=keelson -o json | py -c '
import json, sys
for a in json.load(sys.stdin)["items"]:
    if a["metadata"].get("labels", {}).get("keelson.io/module") == "mlflow":
        continue  # a Helm chart source: not covered (ADR 0011 point 6)
    for r in a.get("status", {}).get("resources") or []:
        if r.get("kind") in ("CustomResourceDefinition", "PersistentVolumeClaim") and not r.get("requiresPruning"):
            print(a["metadata"]["name"], r["kind"], r.get("namespace") or "-", r["name"])
')
[[ -z "$missing" ]] || fail "$(ksn KSN-011 "tracked CRDs or PVCs without Prune=false live:$missing")"
has_prune_false -n "$PVC_NS" pvc "$PVC" || fail "$(ksn KSN-011 "PersistentVolumeClaim $PVC_NS/$PVC has no Prune=false live (is pipelines on?)")"
has_prune_false crd "$CRD" || fail "$(ksn KSN-011 "CustomResourceDefinition $CRD has no Prune=false live (is pipelines on?)")"

# 2. Take both objects out of the source. ArgoCD must keep them.
log "2/4 Upgrading Keelson with the prune-protection override"
before="$(op_started)"
rolled_back=0
helm upgrade "$RELEASE" "$CHART" -n "$ARGOCD_NS" --reuse-values -f "$FIXTURE" >/dev/null
first="$(wait_op_after "$before")" || fail "$(ksn KSN-012 "no sync operation of $APP ended within 600s after the upgrade")"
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
if crd in results and "ignored (no prune)" not in (results[crd].get("message") or ""):
    out.append(f"{crd[0]}/{crd[1]}: sync result message is {results[crd].get('message')!r}")
print("; ".join(out))
' "$PVC" "$CRD")"
[[ -z "$problems" ]] || fail "$(ksn KSN-012 "$problems")"
for args in "-n $PVC_NS pvc $PVC" "crd $CRD"; do
  # shellcheck disable=SC2086  # split on purpose
  ts="$(kubectl get $args -o jsonpath='{.metadata.deletionTimestamp}')"
  [[ -z "$ts" ]] || fail "$(ksn KSN-012 "$args has deletionTimestamp $ts")"
done
log "  both objects kept: the PVC ignored (no prune) and requiresPruning; the CRD untracked, as ArgoCD never tracks a CRD"

# 3. Self-heal retries (Advisor amendment 5, not yet verified): watch for two more sync operations.
log "3/4 Watching for more sync operations of $APP for up to ${OBSERVE}s"
last="$first"; seen=0; t0="$(date +%s)"
while (( seen < 2 && $(date +%s) - t0 < OBSERVE )); do
  now="$(op_started)"
  if [[ -n "$now" && "$now" != "$last" ]]; then
    seen=$((seen + 1))
    gap=$(( $(date -d "$now" +%s) - $(date -d "$last" +%s) ))
    log "  sync operation $seen started at $now, ${gap}s after the one before"
    last="$now"
  fi
  sleep 5
done
log "  sync-loop: $seen more sync operation(s) in $(( $(date +%s) - t0 ))s (report under 300s between syncs to the Advisor)"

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
