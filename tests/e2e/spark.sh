#!/usr/bin/env bash
# Smoke test for the spark-operator module (#206), run by tests/e2e/run.sh after every Application
# is Synced and Healthy (scope MODULES=spark).
#
# Runs upstream's own Spark test from .cache/upstream/<tag>/tests, unchanged (CLAUDE.md rule 1:
# wrap, don't copy): tests/spark_test.sh applies applications/spark/sparkapplication_example.yaml
# (SparkApplication spark-pi-python, driver as default-editor), waits for the driver pod, prints
# its log, deletes the app and checks the aggregated sparkconnects permissions.
#
# Checks:
#   0. The profile namespace kubeflow-user-example-com (upstream's common/user-namespace/base) has a
#      default-editor ServiceAccount, both operator Deployments in kubeflow are Available, and the
#      NetworkPolicy spark-operator-webhook (from the kubeflow-namespace module) exists.
#   1. Every webhook in the two spark-operator-webhook configurations has a caBundle. The webhook
#      pod writes it at runtime, so a certificate race fails here instead of inside upstream's test.
#   2. The example's image is pulled on every schedulable node, so upstream's wait does not include
#      a Docker Hub pull. The image is read from upstream's example file; this script holds no name.
#   3. Upstream's tests/spark_test.sh passes within SPARK_TIMEOUT, and its log shows a Succeeded
#      driver and the Pi result. Upstream's loops have no timeout, and it exits 0 on a Failed driver.
#   4. The profile's default-editor may create SparkApplications (kubectl auth can-i).
#   5. A ServiceAccount from a namespace that is not a profile is refused with Forbidden.
#      Steps 4 and 5 use impersonation (--as, --as-group), as katib.sh does. No tokens are created.
#   6. After a forced sync of the spark-operator Application, every webhook still has a caBundle and
#      the Application is Synced and Healthy (no ignoreDifferences needed). This is the drift check
#      for the root-app install (#206); it runs after a helm install too.
#
# It keeps the Profile. It deletes spark-pi-python, the pre-pull and the unauthorized namespaces on exit.
# Environment: SPARK_TIMEOUT (600 seconds, upstream's test), SPARK_PULL_TIMEOUT (900 seconds),
#   SPARK_CA_TIMEOUT (180 seconds), KEELSON_ARGOCD_NAMESPACE (argocd), KEELSON_SYNC_TIMEOUT (300 seconds).
# Upstream bump: re-check EXAMPLE, WEBHOOK_COUNT and the two log lines of step 3 (.claude/commands/upstream-bump.md, step 5m).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

UPSTREAM="$(upstream_dir)"
KF_PROFILE=kubeflow-user-example-com   # the name in upstream's common/user-namespace/base
NS=kubeflow
APP=spark-operator
EXAMPLE=applications/spark/sparkapplication_example.yaml   # what upstream's test applies
PREPULL_NS="keelson-e2e-prepull"
UNAUTH_NS="keelson-e2e-spark-unauth"
ARGOCD_NS="${KEELSON_ARGOCD_NAMESPACE:-argocd}"
SYNC_TIMEOUT="${KEELSON_SYNC_TIMEOUT:-300}"
SPARK_TIMEOUT="${SPARK_TIMEOUT:-600}"
PULL_TIMEOUT="${SPARK_PULL_TIMEOUT:-900}"
CA_TIMEOUT="${SPARK_CA_TIMEOUT:-180}"
WEBHOOK_COUNT=7   # upstream-fact: 4 mutating and 3 validating webhooks in spark-operator-webhook, at 26.10.0
LOG="$E2E_CACHE/spark_test.log"

[[ -f "$UPSTREAM/tests/spark_test.sh" && -f "$UPSTREAM/$EXAMPLE" ]] \
  || fail "$UPSTREAM/tests/spark_test.sh not found; run 'make upstream-cache'"

app() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o "jsonpath=$1"; }

# webhook_counts: "<total> <without caBundle>" over both configurations.
webhook_counts() {
  local c
  for c in mutatingwebhookconfiguration validatingwebhookconfiguration; do
    kubectl get "$c" spark-operator-webhook -o jsonpath='{range .webhooks[*]}{.name}{" "}{.clientConfig.caBundle}{"\n"}{end}' || return 1
  done | awk 'NF { total++; if (NF < 2) empty++ } END { printf "%d %d\n", total, empty }'
}

cleanup() {
  local rc="$E2E_EXIT_RC"
  if [[ "$rc" != 0 ]]; then
    {
      echo "---- spark.sh failed (rc=$rc)"
      kubectl -n "$NS" get pods -l app.kubernetes.io/name=spark-operator -o wide 2>&1 || true
      echo "webhooks (name, then caBundle when set): $(webhook_counts 2>&1 || true)"
      kubectl -n "$NS" logs deployment/spark-operator-controller --tail=50 2>&1 || true
      kubectl -n "$NS" logs deployment/spark-operator-webhook --tail=50 2>&1 || true
      kubectl -n "$KF_PROFILE" get sparkapplications.sparkoperator.k8s.io,pods -o wide 2>&1 || true
      kubectl -n "$KF_PROFILE" get events --sort-by=.lastTimestamp 2>&1 | tail -n 30 || true
      app '{.status.sync.status}/{.status.health.status}{"\n"}' 2>&1 || true
      echo "---- end spark.sh diagnostics"
    } >&2
  fi
  kubectl -n "$KF_PROFILE" delete sparkapplications.sparkoperator.k8s.io spark-pi-python --ignore-not-found --wait=false >/dev/null 2>&1 || true
  kubectl delete namespace "$PREPULL_NS" "$UNAUTH_NS" --ignore-not-found --wait=false >/dev/null 2>&1 || true
}
on_exit cleanup

# wait_for <seconds> <what> <command...>: retry the command until it succeeds.
wait_for() {
  local limit="$1" what="$2" deadline
  shift 2
  deadline=$((SECONDS + limit))
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < deadline )) || fail "timed out after ${limit}s waiting for $what"
    sleep 3
  done
}

log "0. profile $KF_PROFILE, the operator in $NS and its webhook NetworkPolicy"
if kubectl get namespace "$KF_PROFILE" >/dev/null 2>&1; then
  log "namespace $KF_PROFILE already exists; using it"
else
  log "creating the example profile from upstream's common/user-namespace/base"
  kubectl apply -k "$UPSTREAM/common/user-namespace/base" >/dev/null
fi
wait_for 180 "ServiceAccount default-editor in $KF_PROFILE" \
  kubectl -n "$KF_PROFILE" get serviceaccount default-editor
for d in spark-operator-controller spark-operator-webhook; do
  kubectl -n "$NS" wait --for=condition=Available "deployment/$d" --timeout=300s >/dev/null \
    || fail "Deployment $d in $NS is not Available after 300s"
done
kubectl -n "$NS" get networkpolicy spark-operator-webhook >/dev/null 2>&1 \
  || fail "no NetworkPolicy spark-operator-webhook in $NS: it comes from the kubeflow-namespace module. Without it the API server cannot reach the webhook on port 9443"

log "1. every webhook in spark-operator-webhook has a caBundle"
deadline=$((SECONDS + CA_TIMEOUT)); total=0; empty=-1
while (( SECONDS < deadline )); do
  read -r total empty <<<"$(webhook_counts 2>/dev/null || echo "0 -1")"
  [[ "$total" == "$WEBHOOK_COUNT" && "$empty" == 0 ]] && break
  sleep 5
done
[[ "$total" == "$WEBHOOK_COUNT" ]] || fail "expected $WEBHOOK_COUNT webhooks in spark-operator-webhook, found $total"
[[ "$empty" == 0 ]] || fail "$empty of $total webhook(s) have no caBundle after ${CA_TIMEOUT}s"

log "2. pre-pull the example's image on every schedulable node"
image="$(py -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["spec"]["image"])' "$UPSTREAM/$EXAMPLE")"
[[ -n "$image" ]] || fail "could not read spec.image from $EXAMPLE"
# Schedulable: not cordoned, and no NoSchedule or NoExecute taint (Kind's control plane has one).
mapfile -t nodes < <(kubectl get nodes -o json | py -c '
import json, sys
for n in json.load(sys.stdin)["items"]:
    if n["spec"].get("unschedulable"):
        continue
    if any(t.get("effect") in ("NoSchedule", "NoExecute") for t in n["spec"].get("taints") or []):
        continue
    print(n["metadata"]["name"])
')
(( ${#nodes[@]} > 0 )) || fail "no schedulable node found"
log "image $image on ${#nodes[@]} node(s): ${nodes[*]}"
kubectl wait --for=delete "namespace/$PREPULL_NS" --timeout=120s >/dev/null 2>&1 || true
kubectl create namespace "$PREPULL_NS" >/dev/null
i=0
for node in "${nodes[@]}"; do
  i=$((i + 1))
  kubectl -n "$PREPULL_NS" create -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: prepull-$i
  annotations:
    sidecar.istio.io/inject: "false"
spec:
  nodeName: $node
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    runAsUser: 65534
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: pull
      image: $image
      imagePullPolicy: IfNotPresent
      command: ["true"]
      securityContext:
        allowPrivilegeEscalation: false
        capabilities: {drop: [ALL]}
EOF
done
deadline=$((SECONDS + PULL_TIMEOUT))
for (( j=1; j<=i; j++ )); do
  while :; do
    phase="$(kubectl -n "$PREPULL_NS" get "pod/prepull-$j" -o jsonpath='{.status.phase}' 2>/dev/null || true)"
    case "$phase" in
      Succeeded) break ;;
      Failed) fail "pod prepull-$j (node ${nodes[$((j - 1))]}) failed to run $image" ;;
    esac
    (( SECONDS < deadline )) \
      || fail "pod prepull-$j (node ${nodes[$((j - 1))]}) did not pull $image within ${PULL_TIMEOUT}s (phase ${phase:-unknown})"
    sleep 5
  done
done

# upstream-fact: upstream ships tests/spark_test.sh without the executable bit at 26.10.0, so bash runs it.
log "3. upstream tests/spark_test.sh in $KF_PROFILE (at most ${SPARK_TIMEOUT}s)"
# A quick re-run can find the last run's app still terminating (cleanup does not wait).
kubectl -n "$KF_PROFILE" wait --for=delete sparkapplications.sparkoperator.k8s.io/spark-pi-python --timeout=120s >/dev/null 2>&1 || true
mkdir -p "$E2E_CACHE"
# The script finds the example from the upstream repo root (git rev-parse, else GITHUB_WORKSPACE).
(cd "$UPSTREAM" && GITHUB_WORKSPACE="$UPSTREAM" timeout "$SPARK_TIMEOUT" bash ./tests/spark_test.sh "$KF_PROFILE") 2>&1 | tee "$LOG" \
  || fail "upstream tests/spark_test.sh failed or ran longer than ${SPARK_TIMEOUT}s (log: $LOG)"
grep -q "Driver pod has completed with status: Succeeded" "$LOG" \
  || fail "the spark-pi-python driver did not end Succeeded (upstream's test exits 0 on Failed; log: $LOG)"
grep -q "Pi is roughly" "$LOG" || fail "the driver log has no 'Pi is roughly' line (log: $LOG)"

log "4. default-editor may create SparkApplications"
SA_GROUPS=(--as-group=system:serviceaccounts --as-group=system:authenticated)
answer="$(kubectl auth can-i create sparkapplications.sparkoperator.k8s.io -n "$KF_PROFILE" \
  --as="system:serviceaccount:$KF_PROFILE:default-editor" \
  --as-group="system:serviceaccounts:$KF_PROFILE" "${SA_GROUPS[@]}" 2>&1)" || true
[[ "$answer" == yes ]] \
  || fail "default-editor may not create sparkapplications in $KF_PROFILE (kubeflow-edit aggregation; can-i: $answer)"

log "5. a ServiceAccount from a namespace that is not a profile is refused"
kubectl create namespace "$UNAUTH_NS" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n "$UNAUTH_NS" create serviceaccount test-unauthorized --dry-run=client -o yaml | kubectl apply -f - >/dev/null
err="$(mktemp)"
on_exit "rm -f '$err'"
if kubectl get sparkapplications.sparkoperator.k8s.io -n "$KF_PROFILE" \
     --as="system:serviceaccount:$UNAUTH_NS:test-unauthorized" \
     --as-group="system:serviceaccounts:$UNAUTH_NS" "${SA_GROUPS[@]}" >/dev/null 2>"$err"; then
  fail "test-unauthorized could list sparkapplications in $KF_PROFILE"
fi
# A network error is not a pass: the API server must answer Forbidden.
grep -q Forbidden "$err" \
  || fail "the unauthorized request failed, but not with Forbidden: $(head -n 3 "$err")"

log "6. forced sync of $APP keeps the webhook caBundles"
before="$(app '{.status.operationState.startedAt}')"
rev="$(app '{.spec.source.targetRevision}')"
# Pass the Application's own syncOptions, as argocd app sync does: two Spark CRDs are too big for a
# client-side apply (metadata.annotations over 256 KiB), so the sync needs ServerSideApply=true.
opts="$(kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o json | py -c '
import json, sys
print(json.dumps(json.load(sys.stdin)["spec"].get("syncPolicy", {}).get("syncOptions", [])))')"
kubectl -n "$ARGOCD_NS" patch applications.argoproj.io "$APP" --type merge \
  -p "{\"operation\":{\"initiatedBy\":{\"username\":\"keelson-spark-smoke\"},\"sync\":{\"revision\":\"$rev\",\"syncOptions\":$opts}}}" >/dev/null
start=$SECONDS; phase=""
while (( SECONDS - start < SYNC_TIMEOUT )); do
  started="$(app '{.status.operationState.startedAt}')"; phase="$(app '{.status.operationState.phase}')"
  [[ -n "$started" && "$started" != "$before" && "$phase" =~ ^(Succeeded|Failed|Error)$ ]] && break
  sleep 5
done
if [[ "$phase" != Succeeded ]]; then
  # The operation's message and every resource the sync did not apply, so a failure says why.
  echo "  message: $(app '{.status.operationState.message}')"
  kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$APP" -o json | py -c '
import json, sys
for r in (json.load(sys.stdin).get("status", {}).get("operationState", {}).get("syncResult", {}) or {}).get("resources", []):
    if r.get("status") != "Synced":
        print("  {kind}/{name} {status}: {message}".format(**{k: r.get(k, "") for k in ("kind", "name", "status", "message")}))
' || true
  fail "forced sync of $APP: ${phase:-timeout after ${SYNC_TIMEOUT}s}"
fi
read -r total empty <<<"$(webhook_counts 2>/dev/null || echo "0 -1")"
[[ "$total" == "$WEBHOOK_COUNT" && "$empty" == 0 ]] \
  || fail "after the sync: $total webhook(s), $empty without caBundle (expected $WEBHOOK_COUNT, 0)"
deadline=$((SECONDS + SYNC_TIMEOUT))
until [[ "$(app '{.status.sync.status}/{.status.health.status}')" == Synced/Healthy ]]; do
  (( SECONDS < deadline )) || fail "$APP Application is $(app '{.status.sync.status}/{.status.health.status}') after the forced sync (caBundle drift?)"
  sleep 5
done

log "spark: OK"
