#!/usr/bin/env bash
# Smoke test for the trainer module (#159), run by tests/e2e/run.sh after every Application is
# Synced and Healthy (scope MODULES=trainer).
#
# Runs upstream's own Trainer test from .cache/upstream/<tag>/tests, unchanged (CLAUDE.md rule 1:
# wrap, don't copy): tests/trainer_test.sh checks JobSet and Trainer, then tests/trainer_test.py
# submits a one-node CustomTrainer TrainJob with the Kubeflow SDK and waits 300s for it.
#
# Checks:
#   0. The profile namespace kubeflow-user-example-com (upstream's common/user-namespace/base) has a
#      default-editor ServiceAccount, and both controllers in kubeflow-system are Available.
#  0b. The Trainer controller pod has the label service.istio.io/canonical-name=trainer, which the
#      Istio injector sets and upstream's trainer-webhook NetworkPolicy selects (#159). With
#      E2E_INSTALL=helm (no wave order, the #143 race) it restarts only the Trainer controller
#      Deployment once and checks again; under root-app a missing label is a failure.
#   1. Every webhook in the four Trainer and JobSet webhook configurations has a caBundle. The
#      controllers write it at runtime. This script does not restart jobset-controller-manager
#      (upstream's install script does), so a certificate race fails here instead of passing.
#   2. The torch-distributed runtime image is pulled on every schedulable node, so upstream's
#      300s TrainJob wait does not include a multi-GB pull. The image is read from the
#      ClusterTrainingRuntime; this script holds no image name.
#   3. Upstream's tests/trainer_test.sh passes, in a venv with the Kubeflow SDK pinned.
#   4. A default-editor token can list TrainJobs in the profile, and may create them.
#   5. A token from a namespace that is not a profile is refused with Forbidden.
#
# Checks 4 and 5 send the token from an empty kubeconfig (--kubeconfig=/dev/null). Kind's
# kubeconfig holds a client certificate; client-go would send it with --token, the API server
# would accept the certificate first, and both requests would run as kubernetes-admin.
#
# It keeps the Profile. It deletes the pre-pull and unauthorized namespaces on exit, and waits
# for a namespace left Terminating by an earlier run before it creates it again.
# Tokens are never printed.
# Environment: TRAINER_PULL_TIMEOUT (1200 seconds), TRAINER_CA_TIMEOUT (180 seconds).
# Upstream bump: re-check SDK_PINS, TRAINER_SELECTOR, WEBHOOK_CONFIGS and WEBHOOK_COUNT (.claude/commands/upstream-bump.md, step 5e).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

UPSTREAM="$(upstream_dir)"
KF_PROFILE=kubeflow-user-example-com   # the name in upstream's common/user-namespace/base
NS=kubeflow-system
TRAINER_SELECTOR="app.kubernetes.io/name=trainer,app.kubernetes.io/component=manager"   # upstream pod template labels
PREPULL_NS="keelson-e2e-prepull"
UNAUTH_NS="keelson-e2e-trainer-unauth"   # not pipelines.sh's namespace
PULL_TIMEOUT="${TRAINER_PULL_TIMEOUT:-1200}"
CA_TIMEOUT="${TRAINER_CA_TIMEOUT:-180}"
TRAINER_VENV="$E2E_CACHE/trainer-venv"
# upstream tests/trainer_test.sh runs `pip install kubeflow kubeflow-trainer-api==2.4.0`, with the
# SDK unpinned. kubeflow 0.5.0 needs kubeflow-trainer-api<2.4, so that line resolves to 0.4.1.
# Pin both here; upstream's own pip install is then a no-op.
SDK_PINS=(kubeflow==0.4.1 kubeflow-trainer-api==2.4.0)
WEBHOOK_CONFIGS=(
  mutatingwebhookconfiguration/defaulter.trainer.kubeflow.org
  mutatingwebhookconfiguration/jobset-mutating-webhook-configuration
  validatingwebhookconfiguration/jobset-validating-webhook-configuration
  validatingwebhookconfiguration/validator.trainer.kubeflow.org
)
WEBHOOK_COUNT=9   # upstream-fact: in the four configurations above, at 26.10.0

[[ -x "$UPSTREAM/tests/trainer_test.sh" && -f "$UPSTREAM/tests/trainer_test.py" ]] \
  || fail "$UPSTREAM/tests/trainer_test.sh not found; run 'make upstream-cache'"

redact() { sed -E 's/eyJ[A-Za-z0-9._-]+/<token>/g'; }

# webhook_counts: "<total> <without caBundle>" over the four configurations.
webhook_counts() {
  local c
  for c in "${WEBHOOK_CONFIGS[@]}"; do
    kubectl get "$c" -o jsonpath='{range .webhooks[*]}{.name}{" "}{.clientConfig.caBundle}{"\n"}{end}' || return 1
  done | awk 'NF { total++; if (NF < 2) empty++ } END { printf "%d %d\n", total, empty }'
}

cleanup() {
  local rc="$E2E_EXIT_RC" c
  if [[ "$rc" != 0 ]]; then
    {
      echo "---- trainer.sh failed (rc=$rc)"
      kubectl -n "$NS" get pods -o wide 2>&1 || true
      for c in "${WEBHOOK_CONFIGS[@]}"; do
        echo "$c:"
        kubectl get "$c" -o jsonpath='{range .webhooks[*]}{.name}{" "}{.clientConfig.caBundle}{"\n"}{end}' 2>&1 \
          | awk 'NF { print "  " $1 (NF < 2 ? " caBundle: missing" : " caBundle: set") }' || true
      done
      kubectl -n "$NS" logs deployment/jobset-controller-manager --tail=30 2>&1 || true
      kubectl -n "$NS" logs deployment/kubeflow-trainer-controller-manager --tail=30 2>&1 || true
      kubectl -n "$PREPULL_NS" get pods -o wide 2>&1 || true
      kubectl -n "$KF_PROFILE" get trainjobs.trainer.kubeflow.org,jobsets.jobset.x-k8s.io,pods -o wide 2>&1 || true
      kubectl -n "$KF_PROFILE" get events --sort-by=.lastTimestamp 2>&1 | tail -n 30 || true
      echo "---- end trainer.sh diagnostics"
    } 2>&1 | redact >&2
  fi
  kubectl delete namespace "$PREPULL_NS" "$UNAUTH_NS" --ignore-not-found --wait=false >/dev/null 2>&1 || true
}
on_exit cleanup

# fresh_namespace <name>: wait until an earlier run's copy is gone, then create it.
fresh_namespace() {
  kubectl wait --for=delete "namespace/$1" --timeout=120s >/dev/null 2>&1 || true
  kubectl get namespace "$1" >/dev/null 2>&1 && fail "namespace $1 is still there after 120s (Terminating?)"
  kubectl create namespace "$1" >/dev/null
}

# api_init: read the API server URL and CA from the current kubeconfig, for as_token.
api_init() {
  local ca_file
  API_SERVER="$(kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.server}')"
  [[ -n "$API_SERVER" ]] || fail "could not read the API server URL from the kubeconfig"
  API_CA="$(mktemp)"
  on_exit "rm -f '$API_CA'"
  ca_file="$(kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority}')"
  if [[ -n "$ca_file" ]]; then
    cp "$ca_file" "$API_CA"
  else
    kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' \
      | base64 -d >"$API_CA"
  fi
  [[ -s "$API_CA" ]] || fail "could not read the API server CA from the kubeconfig"
}

# as_token <token> <kubectl args...>: run kubectl as the token's identity only. The empty
# kubeconfig carries no client certificate, so the API server must use the token.
as_token() {
  local t="$1"
  shift
  kubectl --kubeconfig=/dev/null --server="$API_SERVER" --certificate-authority="$API_CA" --token="$t" "$@"
}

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

log "0. profile $KF_PROFILE and the controllers in $NS"
if kubectl get namespace "$KF_PROFILE" >/dev/null 2>&1; then
  log "namespace $KF_PROFILE already exists; using it"
else
  log "creating the example profile from upstream's common/user-namespace/base"
  kubectl apply -k "$UPSTREAM/common/user-namespace/base" >/dev/null
fi
wait_for 180 "ServiceAccount default-editor in $KF_PROFILE" \
  kubectl -n "$KF_PROFILE" get serviceaccount default-editor
for d in jobset-controller-manager kubeflow-trainer-controller-manager; do
  kubectl -n "$NS" wait --for=condition=Available "deployment/$d" --timeout=300s >/dev/null \
    || fail "Deployment $d in $NS is not Available after 300s"
done

log "0b. the Trainer controller pod has the Istio label its webhook NetworkPolicy selects"
# Upstream's trainer-webhook NetworkPolicy (common/kubeflow-namespace/base/kubeflow-system)
# opens port 9443 only to pods with service.istio.io/canonical-name=trainer, and only the Istio
# injector sets it. A pod without it means every TrainJob create is rejected. Under a plain
# helm install a pod can start before istiod is ready (#143), so only then restart the Trainer
# controller once, like pipelines.sh. Never restart jobset-controller-manager.
# Running pods without a deletionTimestamp only: a pod still Terminating from a rollout does not count.
unlabelled_trainer_pods() {
  local pod_labels
  pod_labels="$(kubectl -n "$NS" get pods -l "$TRAINER_SELECTOR" --field-selector=status.phase=Running \
    -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.metadata.deletionTimestamp}{" "}{.metadata.labels.service\.istio\.io/canonical-name}{"\n"}{end}')" \
    || fail "kubectl get pods in $NS failed"
  # Columns: name, deletionTimestamp (empty unless Terminating), label. awk splits on runs of spaces,
  # so a live pod has 2 fields (name, label) or 1 (no label); a Terminating pod has its timestamp second.
  pod_labels="$(awk 'NF == 1 || $2 !~ /^[0-9]{4}-/' <<<"$pod_labels")"
  [[ -n "$pod_labels" ]] || fail "no running Trainer controller pod in $NS (selector $TRAINER_SELECTOR)"
  awk '$2 != "trainer" { print $1 }' <<<"$pod_labels"
}
unlabelled="$(unlabelled_trainer_pods)"
if [[ -n "$unlabelled" ]]; then
  [[ -n "${E2E_INSTALL:-}" ]] || fail "E2E_INSTALL is not set (run.sh exports it; set helm or root-app when you run this script alone)"
  if [[ "$E2E_INSTALL" != helm ]]; then
    fail "Trainer pod(s) without label service.istio.io/canonical-name=trainer although the sync waves order the install: $unlabelled.
  The trainer-webhook NetworkPolicy in $NS lets the API server reach only labelled pods.
  The pod probably started before $NS had its istio-injection label, or before istiod was ready.
  Restart it with:
  kubectl -n $NS rollout restart deployment/kubeflow-trainer-controller-manager"
  fi
  log "restarting deployment/kubeflow-trainer-controller-manager: pod(s) without the Istio label (helm install, no wave order): $unlabelled"
  kubectl -n "$NS" rollout restart deployment/kubeflow-trainer-controller-manager >/dev/null
  kubectl -n "$NS" rollout status deployment/kubeflow-trainer-controller-manager --timeout=300s >/dev/null
  unlabelled="$(unlabelled_trainer_pods)"
  [[ -z "$unlabelled" ]] || fail "Trainer pod(s) still without label service.istio.io/canonical-name=trainer after the restart: $unlabelled.
  The trainer-webhook NetworkPolicy in $NS lets the API server reach only labelled pods.
  Check that $NS has its istio-injection label and that istiod is ready."
fi

log "1. every webhook in the four configurations has a caBundle"
deadline=$((SECONDS + CA_TIMEOUT)); total=0; empty=-1
while (( SECONDS < deadline )); do
  read -r total empty <<<"$(webhook_counts 2>/dev/null || echo "0 -1")"
  [[ "$total" == "$WEBHOOK_COUNT" && "$empty" == 0 ]] && break
  sleep 5
done
[[ "$total" == "$WEBHOOK_COUNT" ]] || fail "expected $WEBHOOK_COUNT webhooks in the four configurations, found $total"
[[ "$empty" == 0 ]] || fail "$empty of $total webhook(s) have no caBundle after ${CA_TIMEOUT}s"

log "2. pre-pull the torch-distributed runtime image on every schedulable node"
image="$(kubectl get clustertrainingruntimes.trainer.kubeflow.org torch-distributed -o \
  jsonpath='{.spec.template.spec.replicatedJobs[?(@.name=="node")].template.spec.template.spec.containers[?(@.name=="node")].image}')"
[[ -n "$image" ]] || fail "could not read the node image of ClusterTrainingRuntime torch-distributed"
# Schedulable: not cordoned, and no NoSchedule or NoExecute taint (Kind's control plane has one).
mapfile -t nodes < <(kubectl get nodes -o json | python3 -c '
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
fresh_namespace "$PREPULL_NS"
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
      command: ["true"]
      securityContext:
        allowPrivilegeEscalation: false
        capabilities: {drop: [ALL]}
EOF
done
# Poll the phase, so a Pod that ends Failed stops the test at once instead of after the timeout.
deadline=$((SECONDS + PULL_TIMEOUT))
for (( j=1; j<=i; j++ )); do
  while :; do
    phase="$(kubectl -n "$PREPULL_NS" get "pod/prepull-$j" -o jsonpath='{.status.phase}' 2>/dev/null || true)"
    case "$phase" in
      Succeeded) break ;;
      Failed) fail "pod prepull-$j (node ${nodes[$((j - 1))]}) failed: $(kubectl -n "$PREPULL_NS" get "pod/prepull-$j" \
                 -o jsonpath='{.status.containerStatuses[0].state.terminated.reason}' 2>/dev/null)" ;;
    esac
    (( SECONDS < deadline )) \
      || fail "pod prepull-$j (node ${nodes[$((j - 1))]}) did not finish pulling $image within ${PULL_TIMEOUT}s (phase ${phase:-unknown})"
    sleep 5
  done
done

log "3. upstream tests/trainer_test.sh in $KF_PROFILE (SDK ${SDK_PINS[*]})"
if [[ ! -x "$TRAINER_VENV/bin/python" ]]; then
  python3 -m venv "$TRAINER_VENV"
fi
"$TRAINER_VENV/bin/pip" install -q --disable-pip-version-check "${SDK_PINS[@]}"
# The script runs tests/trainer_test.py relative to the upstream repo root, and calls pip and
# python3 from PATH, so the venv comes first.
(cd "$UPSTREAM" && PATH="$TRAINER_VENV/bin:$PATH" ./tests/trainer_test.sh "$KF_PROFILE")

log "4. default-editor can list and create TrainJobs"
api_init
TOKEN="$(kubectl -n "$KF_PROFILE" create token default-editor --duration=10m)"
whoami="$(as_token "$TOKEN" auth whoami -o jsonpath='{.status.userInfo.username}' 2>/dev/null || true)"
[[ "$whoami" == "system:serviceaccount:$KF_PROFILE:default-editor" ]] \
  || fail "the token request ran as '${whoami:-unknown}', not default-editor"
as_token "$TOKEN" get trainjobs.trainer.kubeflow.org -n "$KF_PROFILE" >/dev/null 2>&1 \
  || fail "default-editor could not list trainjobs.trainer.kubeflow.org in $KF_PROFILE"
[[ "$(as_token "$TOKEN" auth can-i create trainjobs.trainer.kubeflow.org -n "$KF_PROFILE" 2>/dev/null)" == yes ]] \
  || fail "default-editor may not create trainjobs.trainer.kubeflow.org in $KF_PROFILE (kubeflow-edit aggregation)"
unset TOKEN

log "5. a token from a namespace that is not a profile is refused"
fresh_namespace "$UNAUTH_NS"
kubectl -n "$UNAUTH_NS" create serviceaccount test-unauthorized >/dev/null
UNAUTH_TOKEN="$(kubectl -n "$UNAUTH_NS" create token test-unauthorized --duration=10m)"
err="$(mktemp)"
on_exit "rm -f '$err'"
if as_token "$UNAUTH_TOKEN" get trainjobs.trainer.kubeflow.org -n "$KF_PROFILE" >/dev/null 2>"$err"; then
  fail "test-unauthorized could list trainjobs.trainer.kubeflow.org in $KF_PROFILE"
fi
unset UNAUTH_TOKEN
# A network error or a bad token is not a pass: the API server must answer Forbidden.
grep -q Forbidden "$err" \
  || fail "the unauthorized request failed, but not with Forbidden: $(redact <"$err" | head -n 3)"

log "trainer: OK"
