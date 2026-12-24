#!/usr/bin/env bash
# SPIKE (#369), never merged: tests/e2e/run.sh for Flux. Usage: hack/spike/e2e.sh [rendered|helmrelease]
# Needs a cluster from hack/spike/flux-up.sh. Installs the `profiles` golden values, waits until every Kustomization is
# Ready, checks order and steady state, runs every smoke test of the scope plus pss.sh, then prune protection.
set -euo pipefail
COMPONENTS="${1:-rendered}"
# shellcheck source=tests/e2e/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../tests/e2e/lib.sh"
# shellcheck source=tests/e2e/lib/root-app.sh
source "$E2E_ROOT/tests/e2e/lib/root-app.sh"
SPIKE="$E2E_ROOT/hack/spike"
FNS=flux-system
# shellcheck source=hack/spike/live.sh
source "$SPIKE/live.sh"
KSN=kustomizations.kustomize.toolkit.fluxcd.io
CHART="$E2E_ROOT/charts/keelson"
SCENARIO="$E2E_ROOT/tests/golden/profiles/values.yaml"
OUT="$E2E_CACHE/flux"
DIAG="$E2E_CACHE/diagnostics"
CLOG="$OUT/kustomize-controller.log"
export PATH="$E2E_ROOT/.cache/flux/bin:$PATH"
kd() { kubectl --request-timeout=20s "$@"; }
to_s() { case "$1" in *h) echo $(( ${1%h} * 3600 ));; *m) echo $(( ${1%m} * 60 ));; *) echo "${1%s}";; esac; }
timeout_s="$(to_s "${E2E_TIMEOUT:-30m}")"

kubectl get crd applications.argoproj.io >/dev/null 2>&1 && fail "this cluster has Argo CD; the spike must run without it"
rm -rf "$OUT"; mkdir -p "$OUT" "$DIAG"
[[ -x "$E2E_VENV/bin/python" ]] || python3 -m venv "$E2E_VENV"
"$E2E_VENV/bin/pip" install -q --disable-pip-version-check -r "$E2E_ROOT/tests/e2e/requirements.txt"

diagnostics() {
  if [[ -n "${E2E_REG_PF:-}" ]]; then kill "$E2E_REG_PF" 2>/dev/null || true; fi
  if (( E2E_EXIT_RC != 0 )); then
    echo "::group::Flux diagnostics"
    echo "--- Kustomizations"; kd -n $FNS get "$KSN" 2>&1 || true
    echo "--- conditions of the ones that are not Ready"
    kd -n $FNS get "$KSN",helmreleases.helm.toolkit.fluxcd.io,gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io -o json 2>/dev/null | py -c '
import json, sys
for k in json.load(sys.stdin)["items"]:
    cs = k.get("status", {}).get("conditions", [])
    if not any(c["type"] == "Ready" and c["status"] == "True" for c in cs):
        print("*", k["kind"], k["metadata"]["name"])
        for c in cs: print("   ", c["type"], c["status"], c["reason"], c["lastTransitionTime"], c["message"][:1500])' || true
    for c in kustomize-controller helm-controller source-controller; do
      echo "--- $c: errors, then the tail"
      kd -n $FNS logs "deploy/$c" --tail=-1 2>/dev/null | grep '"level":"error"' | cut -c1-1500 | tail -n 15 || true
      kd -n $FNS logs "deploy/$c" --tail=15 2>&1 | cut -c1-600 || true
    done
    echo "--- Warning events"; kd get events -A --field-selector type=Warning --sort-by=.lastTimestamp 2>&1 | tail -n 60 || true
    echo "--- pods not running"; kd get pods -A -o wide --field-selector=status.phase!=Running,status.phase!=Succeeded 2>&1 || true
    echo "--- pods not ready"; kd get pods -A --no-headers 2>&1 | awk '{split($3,r,"/"); if (r[1]!=r[2] && $4!="Completed") print}' || true
    echo "::endgroup::"
    kd get events -A --sort-by=.lastTimestamp >"$DIAG/events.txt" 2>&1 || true
    cp -r "$OUT" "$DIAG/flux" 2>/dev/null || true
  fi
  if [[ -n "${CLOG_PID:-}" ]]; then kill "$CLOG_PID" 2>/dev/null || true; fi
}
on_exit diagnostics

# 1. Offline: the Flux objects build what Argo CD would build.
# The registry is the existing e2e one. e2e_registry_push also writes an Argo repository Secret into $ARGOCD_NS; nothing reads it.
ARGOCD_NS=$FNS
e2e_registry_push
TAG="$E2E_CHART_VERSION"
py "$SPIKE/argo2flux.py" --values "$SCENARIO" --upstream "$(upstream_dir)" --out "$OUT" --components "$COMPONENTS" --insecure \
  --artifact-url oci://registry.e2e-registry.svc:5000/keelson-flux --artifact-tag "$TAG" \
  --chart-url "oci://$E2E_REG_REPO/keelson" --chart-tag "$TAG"
py "$SPIKE/offline_check.py" "$OUT" "$(upstream_dir)" "$E2E_ROOT/.cache/flux/schemas" || fail "offline check failed"
for f in "$OUT/root.yaml" "$OUT"/artifact/cluster/*.yaml "$OUT/check-workspace.yaml" "$OUT"/artifact/components/*/helmrelease.yaml; do
  [[ ! -f "$f" ]] || kubectl apply --dry-run=server --validate=strict -f "$f" >/dev/null || fail "the Flux CRDs refuse ${f#"$OUT"/}"
done
log "The Flux CRDs accept every generated object"

# 2. Push the artifact and apply the root.
kubectl -n e2e-registry port-forward svc/registry "$E2E_REG_PORT:5000" >"$OUT/port-forward.log" 2>&1 & E2E_REG_PF=$!
for _ in $(seq 30); do curl -fs -o /dev/null "http://localhost:$E2E_REG_PORT/v2/" && break; sleep 1; done
flux push artifact "oci://localhost:$E2E_REG_PORT/keelson-flux:$TAG" --path "$OUT/artifact" --insecure-registry \
  --source "keelson-spike" --revision "$TAG" || fail "flux push artifact failed"
kill "$E2E_REG_PF" 2>/dev/null || true; E2E_REG_PF=
kubectl -n $FNS logs -f deploy/kustomize-controller --since=1s >"$CLOG" 2>/dev/null & CLOG_PID=$!
log "Applying the root ($COMPONENTS components)"
[[ "$COMPONENTS" != helmrelease ]] || kubectl apply -f "$OUT/live-hr.yaml"   # (f): before anything it needs exists
kubectl apply -f "$OUT/root.yaml"

# 3. Every Kustomization Ready.
start=$SECONDS
while :; do
  pending="$({ kd -n $FNS get "$KSN" -o json 2>/dev/null || echo '{"items":[]}'; } | py "$SPIKE/flux_checks.py" pending "$OUT/plan.json")" || pending="(checker failed)"
  [[ -n "$pending" ]] || break
  (( SECONDS - start < timeout_s )) || fail "timed out after $(( SECONDS - start ))s; not Ready:"$'\n'"$pending"
  if [[ "$COMPONENTS" == helmrelease ]]; then
    st="$(kd -n $FNS get helmreleases.helm.toolkit.fluxcd.io -o json 2>/dev/null | py "$SPIKE/flux_checks.py" releases 2>/dev/null || true)"
    [[ "$st" == "${hr_last:-}" ]] || { log "[$(( SECONDS - start ))s] OBSERVED (f)/(d) HelmReleases changed:"; sed 's/^/      /' <<<"$st"; hr_last="$st"; }
  fi
  if (( (SECONDS - start) % 30 < 5 )); then
    log "[$(( SECONDS - start ))s] not Ready: $(wc -l <<<"$pending")"; grep -v DependencyNotReady <<<"$pending" | sed 's/^/    /' || true
  fi
  sleep 5
done
log "All $(py -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$OUT/plan.json") Kustomizations Ready after $(( SECONDS - start ))s"
py "$SPIKE/flux_checks.py" order "$OUT/plan.json" "$CLOG" || fail "order check failed"

# 4. Steady state (Argo's Synced): reconcile everything again; the controller must change nothing.
req="$(date -u +%FT%TZ)"
# Not the root, and not as field manager kubectl*: a root reconcile undoes every kubectl* edit on its children, this annotation too.
py -c 'import json,sys;print("\n".join(p["name"] for p in json.load(open(sys.argv[1]))))' "$OUT/plan.json" \
  | xargs -I{} kubectl -n $FNS annotate "$KSN" {} "reconcile.fluxcd.io/requestedAt=$req" --overwrite --field-manager=keelson-e2e >/dev/null
for _ in $(seq 120); do
  res="$(kd -n $FNS get "$KSN" -o json | py "$SPIKE/flux_checks.py" steady "$OUT/plan.json" "$CLOG" "$req")" || fail "steady-state check failed"
  [[ "$res" != STEADY ]] || break
  sleep 5
done
[[ "$res" == STEADY ]] || fail "steady-state check did not finish: $res"
log "Steady: a second reconcile of every module changed nothing (all handled within $(( $(date +%s) - $(date -d "$req" +%s) ))s)"

mem() { log "Memory use ($1)"; { kubectl top pods -n $FNS --sum 2>&1; kubectl top nodes 2>&1; } | sed 's/^/  /' || true; }
mem "after the install"

# 5. The smoke tests of the scope, unchanged, with the Argo calls answered by the shim. E2E_INSTALL=root-app is the
# strict mode: a pod without a sidecar is a failure, not a restart.
REAL_KUBECTL="$(command -v kubectl)"
export REAL_KUBECTL SPIKE_STATE="$OUT/shim" SPIKE_VALUES="$SCENARIO" E2E_INSTALL=root-app
unset ARGOCD_NS
failed=()
for t in auth-redirect dashboard profiles pipelines workspaces pss; do
  t0=$SECONDS; log "Smoke test: $t.sh"
  if PATH="$SPIKE/shim:$PATH" bash "$E2E_ROOT/tests/e2e/$t.sh"; then log "Smoke test $t.sh passed in $(( SECONDS - t0 ))s"
  else log "Smoke test $t.sh FAILED after $(( SECONDS - t0 ))s"; failed+=("$t.sh"); fi
done
mem "after the smoke tests"
(( ${#failed[@]} == 0 )) || fail "smoke tests failed: ${failed[*]}"

# 6. The Workspace health expression: Ready only when the Workspace is Running.
log "Workspace health expression"
for _ in $(seq 60); do kubectl -n kubeflow-user-example-com get workspace.kubeflow.org/test >/dev/null 2>&1 || break; sleep 3; done
kubectl -n kubeflow-user-example-com wait --for=delete workspace/test pvc/workspace-home-pvc --timeout=180s
kubectl apply -f "$OUT/check-workspace.yaml" >/dev/null
last=; good=0; t0=$SECONDS
while (( SECONDS - t0 < 600 )); do
  # Read Ready first: if it is True here, a later non-Running state is a real failure of the expression.
  r="$(kubectl -n $FNS get "$KSN" e2e-workspace -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')"
  w="$(kubectl -n kubeflow-user-example-com get workspace test -o jsonpath='{.status.state}' 2>/dev/null || true)"
  [[ "$r/$w" == "$last" ]] || log "  [$(( SECONDS - t0 ))s] Kustomization Ready=${r:-none}, Workspace state=${w:-none}"; last="$r/$w"
  if [[ "$r" == True ]]; then [[ "$w" == Running ]] && good=1; break; fi
  sleep 1
done
(( good )) || fail "Workspace health expression: Ready=$r with state=$w"
kubectl -n $FNS delete "$KSN" e2e-workspace --timeout=180s >/dev/null

# 7. Live questions (hack/spike/live.sh). The root is suspended so it does not undo the experiments.
kubectl -n $FNS patch "$KSN" keelson-root --type merge -p '{"spec":{"suspend":true}}' >/dev/null
live_ignore_rules
live_one_unit
[[ "$COMPONENTS" != helmrelease ]] || live_hr
delete_and_count workspaces Orphan

# 8. Prune protection, asserted: delete pipelines with the default policy. Workloads go; CRDs and PVCs stay.
log "Prune protection: deleting Kustomization pipelines"
pvcs="$(kubectl -n kubeflow get pvc -l kustomize.toolkit.fluxcd.io/name=pipelines -o name | sort)"
crds="$(kubectl get crd -l kustomize.toolkit.fluxcd.io/name=pipelines -o name | sort)"
[[ -n "$pvcs" && -n "$crds" ]] || fail "no PVCs or CRDs owned by pipelines before the delete"
delete_and_count pipelines MirrorPrune
for _ in $(seq 60); do kubectl -n kubeflow get deploy ml-pipeline >/dev/null 2>&1 || break; sleep 5; done
! kubectl -n kubeflow get deploy ml-pipeline >/dev/null 2>&1 || fail "deploy/ml-pipeline still there: nothing was pruned"
[[ "$(kubectl -n kubeflow get pvc -l kustomize.toolkit.fluxcd.io/name=pipelines -o name | sort)" == "$pvcs" ]] || fail "a PVC was pruned"
[[ -z "$(kubectl -n kubeflow get pvc -o jsonpath='{.items[*].metadata.deletionTimestamp}')" ]] || fail "a PVC is being deleted"
[[ "$(kubectl get crd -l kustomize.toolkit.fluxcd.io/name=pipelines -o name | sort)" == "$crds" ]] || fail "a CRD was pruned"
log "Prune protection: kept $(wc -l <<<"$pvcs") PVC(s) and $(wc -l <<<"$crds") CRD(s); ml-pipeline is gone"
log "flux e2e ($COMPONENTS): PASS in ${SECONDS}s"
