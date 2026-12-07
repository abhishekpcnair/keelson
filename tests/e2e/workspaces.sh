#!/usr/bin/env bash
# Smoke test for the workspaces and workspace-kinds modules (#14).
#
# Run by tests/e2e/run.sh. Needs a running Keelson install and kubectl on the cluster. Step 4 forwards
# the istio-ingressgateway to localhost:8080 itself (upstream's workspaces_test.sh calls that address;
# with `domain` set, as in the tls scope, a check of our own runs instead, #230).
# Uses only upstream test content from .cache/upstream/<tag> (wrap, don't copy):
#   tests/workspace.test.kubeflow-user-example-com.yaml  a PVC + a jupyterlab Workspace
#   tests/workspaces_test.sh                             API authz: 200 for default-editor, 403 otherwise
#   common/user-namespace/base                           the test Profile, when the Profile CRD exists
#
# Environment: KEELSON_ARGOCD_NAMESPACE (argocd), KEELSON_WORKSPACE_TIMEOUT (900s),
#              KEELSON_WORKSPACE_ERROR_GRACE (180s, for an Error that is not a Pod still starting),
#              KEELSON_WORKSPACE_PULL_ERROR_GRACE (300s of ErrImagePull or ImagePullBackOff, #276),
#              KEELSON_SYNC_TIMEOUT (300s),
#              KEELSON_WORKSPACE_API_WAIT (300s), KEELSON_WORKSPACE_API_ATTEMPTS (6, 10s apart).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TAG="$(awk '/^upstream:/{u=1; next} /^[^[:space:]#]/{u=0} u && $1=="manifestsRef:"{gsub(/"/,"",$2); print $2; exit}' "$ROOT/charts/keelson/values.yaml")"
UP="$ROOT/.cache/upstream/$TAG"
PROFILE="kubeflow-user-example-com"
ARGOCD_NS="${KEELSON_ARGOCD_NAMESPACE:-argocd}"
WS_TIMEOUT="${KEELSON_WORKSPACE_TIMEOUT:-900}"
ERR_GRACE="${KEELSON_WORKSPACE_ERROR_GRACE:-180}"
PULL_ERR_GRACE="${KEELSON_WORKSPACE_PULL_ERROR_GRACE:-300}"
SYNC_TIMEOUT="${KEELSON_SYNC_TIMEOUT:-300}"
API_WAIT="${KEELSON_WORKSPACE_API_WAIT:-300}"
API_ATTEMPTS="${KEELSON_WORKSPACE_API_ATTEMPTS:-6}"
FIXTURE="$UP/tests/workspace.test.kubeflow-user-example-com.yaml"
WEBHOOK="workspaces-validating-webhook-configuration"
STATE_PY="$ROOT/tests/e2e/lib/workspace_state.py"

# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"   # port_forward_gateway

ok()   { echo "ok   $*"; }
fail() { echo "FAIL $*"; exit 1; }
[[ "$API_WAIT" =~ ^[1-9][0-9]*$ ]] || fail "KEELSON_WORKSPACE_API_WAIT must be a positive integer"
[[ "$API_ATTEMPTS" =~ ^[1-9][0-9]*$ ]] || fail "KEELSON_WORKSPACE_API_ATTEMPTS must be a positive integer"
[[ "$PULL_ERR_GRACE" =~ ^[1-9][0-9]*$ ]] || fail "KEELSON_WORKSPACE_PULL_ERROR_GRACE must be a positive integer"
[[ -f "$FIXTURE" ]] || fail "$FIXTURE not found; run 'make upstream-cache'"

app() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io "$1" -o "jsonpath=$2"; }

# On a Workspace failure, print what decides the result into the job log: the namespace labels (sidecar
# injection), the Istio policies, the Pod's probes (Istio rewrites them), its events and its logs.
dump_ws_diag() {
  echo "--- diagnostics for namespace $PROFILE"
  echo "namespace labels:"; kubectl get namespace "$PROFILE" --show-labels 2>&1 | sed 's/^/  /' || true
  echo "AuthorizationPolicies and PeerAuthentications:"
  kubectl -n "$PROFILE" get authorizationpolicies.security.istio.io,peerauthentications.security.istio.io 2>&1 | sed 's/^/  /' || true
  echo "workspace:"; kubectl -n "$PROFILE" get workspace test -o jsonpath='{.status}' 2>&1 | sed 's/^/  /' || true; echo
  echo "pods:"; kubectl -n "$PROFILE" get pods -o wide 2>&1 | sed 's/^/  /' || true
  echo "readiness probes per container (after Istio's rewrite):"
  kubectl -n "$PROFILE" get pods -o jsonpath='{range .items[*].spec.containers[*]}{.name}{"\t"}{.readinessProbe}{"\n"}{end}' 2>&1 | sed 's/^/  /' || true
  echo "pod events:"; kubectl -n "$PROFILE" get events --sort-by=.lastTimestamp 2>&1 | tail -15 | sed 's/^/  /' || true
  pod="$(kubectl -n "$PROFILE" get pods -o name 2>/dev/null | head -n1)"
  if [[ -n "$pod" ]]; then
    echo "logs of $pod (last 25 lines per container):"
    kubectl -n "$PROFILE" logs "$pod" --all-containers --tail=25 2>&1 | sed 's/^/  /' || true
  fi
  echo "--- end diagnostics"
}

# One poll of step 3: "<verdict>\t<reason>" from $state and the Workspace Pod (lib/workspace_state.py, #276).
# If kubectl or the script fails, the state decides alone, as before #276: Error runs the ERR_GRACE clock.
ws_verdict() {
  local pods out=""
  if pods="$(kubectl -n "$PROFILE" get pods -o json 2>/dev/null)"; then
    out="$(py "$STATE_PY" verdict test "$state" <<<"$pods" 2>/dev/null)" || out=""
  fi
  if [[ -n "$out" ]]; then printf '%s\n' "$out"; return 0; fi
  case "$state" in
    Running) printf 'running\tWorkspace state Running\n' ;;
    Error|Unknown) printf 'error\tWorkspace state %s (pod state not read)\n' "$state" ;;
    *) printf 'pending\tWorkspace state %s (pod state not read)\n' "${state:-<none>}" ;;
  esac
}

# On a workspaces API failure, print the backend's side: the kubeflow-workspaces pods and events.
dump_backend_diag() {
  echo "--- diagnostics for namespace kubeflow-workspaces"
  echo "pods:"; kubectl -n kubeflow-workspaces get pods -o wide 2>&1 | sed 's/^/  /' || true
  echo "events:"; kubectl -n kubeflow-workspaces get events --sort-by=.lastTimestamp 2>&1 | tail -20 | sed 's/^/  /' || true
  echo "--- end diagnostics"
}

# 1. The test profile namespace with a default-editor ServiceAccount bound to kubeflow-edit.
#    With the Profile CRD (dashboard module) use upstream's test Profile; the profile controller
#    makes the rest. Without it, make the same three objects the controller makes.
if ! kubectl get namespace "$PROFILE" >/dev/null 2>&1; then
  if kubectl get crd profiles.kubeflow.org >/dev/null 2>&1; then
    kubectl apply -k "$UP/common/user-namespace/base" >/dev/null || fail "could not apply upstream test Profile"
  else
    kubectl create namespace "$PROFILE" >/dev/null || fail "could not create namespace $PROFILE"
    kubectl label namespace "$PROFILE" app.kubernetes.io/part-of=kubeflow-profile >/dev/null \
      || fail "could not label namespace $PROFILE"
    kubectl -n "$PROFILE" create serviceaccount default-editor >/dev/null \
      || fail "could not create ServiceAccount default-editor in $PROFILE"
    kubectl -n "$PROFILE" create rolebinding default-editor --clusterrole=kubeflow-edit \
      --serviceaccount="$PROFILE:default-editor" >/dev/null \
      || fail "could not create RoleBinding default-editor in $PROFILE"
  fi
fi
for _ in $(seq 60); do kubectl -n "$PROFILE" get serviceaccount default-editor >/dev/null 2>&1 && break; sleep 5; done
kubectl -n "$PROFILE" get serviceaccount default-editor >/dev/null 2>&1 \
  && ok "profile namespace $PROFILE with default-editor" \
  || fail "no default-editor ServiceAccount in $PROFILE after 300s. If the namespace is left over from an earlier run, delete it: kubectl delete namespace $PROFILE"

# 2. The jupyterlab WorkspaceKind from the workspace-kinds module.
kubectl get workspacekind jupyterlab >/dev/null 2>&1 && ok "WorkspaceKind jupyterlab installed" \
  || fail "WorkspaceKind jupyterlab missing (is workspaces.kinds empty?)"

# 3. Start a Workspace and wait for Running (the #2 health mapping uses the same field).
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'kubectl delete -f "$FIXTURE" --ignore-not-found --wait=false >/dev/null 2>&1'
kubectl apply -f "$FIXTURE" >/dev/null
# The controller sets state Error on any Warning event of the Pod, also while the image pulls or the
# readiness probe fails (HTTP 500). So each poll reads the Pod too (ws_verdict, #276): still starting is
# Pending, a crash fails at once, a pull error after PULL_ERR_GRACE, any other Error after ERR_GRACE.
start=$(date +%s); state=""; last="-"; err_since=0; pull_since=0; verdict=""; reason=""; clock="the ${WS_TIMEOUT}s timeout"
while (( $(date +%s) - start < WS_TIMEOUT )); do
  state="$(kubectl -n "$PROFILE" get workspace test -o jsonpath='{.status.state}' 2>/dev/null || true)"
  IFS=$'\t' read -r verdict reason <<<"$(ws_verdict)"
  now=$(date +%s)
  if [[ "$state $verdict $reason" != "$last" ]]; then
    shown="${state:-<none>} ($verdict: $reason)"
    [[ "$state $verdict" != "Error starting" ]] || shown="Error (counted as Pending: $reason)"
    log "Workspace test state: $shown (after $(( now - start ))s)"
    last="$state $verdict $reason"
  fi
  [[ "$state" == Running ]] && break
  if [[ "$verdict" == crash ]]; then clock="a crash (no grace)"; break; fi
  if [[ "$verdict" == pull-error ]]; then
    (( pull_since == 0 )) && pull_since=$now
    if (( now - pull_since >= PULL_ERR_GRACE )); then clock="the ${PULL_ERR_GRACE}s pull-error grace"; break; fi
  else
    pull_since=0
  fi
  if [[ "$verdict" == error ]]; then
    (( err_since == 0 )) && err_since=$now
    if (( now - err_since >= ERR_GRACE )); then clock="the ${ERR_GRACE}s Error grace"; break; fi
  else
    err_since=0
  fi
  sleep 10
done
elapsed=$(( $(date +%s) - start ))
if [[ "$state" != Running ]]; then
  dump_ws_diag
  fail "Workspace test state '${state:-<none>}' after ${elapsed}s, last verdict $verdict ($reason), ended by $clock: $(kubectl -n "$PROFILE" get workspace test -o jsonpath='{.status.stateMessage}' 2>/dev/null)"
fi
pulled="$(kubectl -n "$PROFILE" get pods,events -o json 2>/dev/null | py "$STATE_PY" pull-time test 2>/dev/null)" || pulled=""
ok "Workspace test is Running after ${elapsed}s (time to Running)"
log "workspace image: ${pulled:-pull time not found}"
[[ -z "${GITHUB_STEP_SUMMARY:-}" ]] || printf -- '- Workspace test: Running after %ss; image: %s\n' "$elapsed" \
  "${pulled:-pull time not found}" >>"$GITHUB_STEP_SUMMARY" 2>/dev/null || true

# 4. API authorization: 200 for default-editor, 403 otherwise. Upstream's workspaces_test.sh calls
# localhost:8080. With `domain` set (the tls scope) the Gateway serves only that domain, so
# localhost gets no route (#230): then a check of our own makes the same two calls at $GATEWAY_BASE.
ws_api_test() {
  gateway_values
  if (( GATEWAY_LOCALHOST )); then
    [[ "$GATEWAY_PORT" == 8080 ]] || fail "upstream's workspaces_test.sh uses localhost:8080; unset GATEWAY_PORT"
  fi
  # The Workspace can be Running before the backend serves: wait for its rollout first (#235).
  kubectl -n kubeflow-workspaces rollout status deploy/workspaces-backend --timeout="${API_WAIT}s" >/dev/null \
    && ok "deploy/workspaces-backend rolled out" \
    || { dump_backend_diag; fail "deploy/workspaces-backend not rolled out after ${API_WAIT}s"; }
  # A backend without an istio-proxy sidecar answers the gateway's mTLS with Envoy's 503 on every try
  # (the root cause of #235, seen as `1/1 Running`). Same handling as pipelines.sh (#12).
  restart_without_sidecar kubeflow-workspaces
  port_forward_gateway   # its on_exit command stops the forward
  # The upstream output has unredacted tokens: delete it on every exit.
  WS_API_LOG="$(mktemp)"
  # shellcheck disable=SC2016  # expanded at exit, on purpose
  on_exit 'rm -f "$WS_API_LOG"'
  if (( ! GATEWAY_LOCALHOST )); then
    ok "workspaces API: upstream's workspaces_test.sh skipped, it calls localhost:8080 and the Gateway serves only $GATEWAY_BASE (#230)"
    gateway_authz_check "/workspaces/api/v1/workspaces/$PROFILE" "$PROFILE" "workspaces API"
    return 0
  fi
  # Upstream's curl writes the body with --output /dev/stderr. With stderr redirected to a file, that
  # reopens and truncates the file, and the trace is lost. So pipe it through cat; pipefail keeps the
  # script's exit status (#235).
  # A 503 right after the rollout is most likely Envoy not yet reaching the backend (the gateway's route
  # or endpoints, or the backend's sidecar). Retry only for that answer: a 503 with Envoy's own body
  # ("upstream connect error" or "no healthy upstream"), which curl -v writes into the log. A 503 from the
  # backend itself is a real failure. This follows dashboard.py get_env_info for the gateway's 403 (#142).
  api_ok=0; attempt=0
  for attempt in $(seq "$API_ATTEMPTS"); do
    if bash "$UP/tests/workspaces_test.sh" "$PROFILE" 2>&1 | cat >"$WS_API_LOG"; then api_ok=1; break; fi
    api_ok=0
    grep -aq 'STATUS_CODE=503' "$WS_API_LOG" \
      && grep -aqE 'upstream connect error|no healthy upstream' "$WS_API_LOG" \
      && (( attempt < API_ATTEMPTS )) || break
    log "WARN workspaces API answered Envoy's 503 (attempt $attempt of $API_ATTEMPTS, last $(grep -ao 'STATUS_CODE=[0-9]*' "$WS_API_LOG" | tail -1)); retrying in 10s"
    sleep 10
  done
  if (( api_ok )); then
    if (( attempt > 1 )); then
      log "WARN workspaces API needed $attempt tries"
      echo "::warning title=workspaces API needed $attempt tries::see #235"
    fi
    ok "workspaces API: 200 for default-editor, 403 otherwise"
  else
    # The upstream script traces each command (set -x) and prints curl's verbose output. Show the end,
    # with the ServiceAccount tokens (JWTs) redacted. The pattern covers only JWTs: if upstream ever
    # prints other secrets (cookies, passwords), extend it.
    echo "--- upstream workspaces_test.sh output (last 60 lines, attempt $attempt of $API_ATTEMPTS)"
    # tr -d is defensive: older runs left NULs in the file (#235).
    tail -n 60 "$WS_API_LOG" | tr -d '\000' | sed -E 's/eyJ[A-Za-z0-9._-]+/<token>/g; s/^/  /'
    dump_backend_diag
    fail "upstream workspaces_test.sh failed"
  fi
}
ws_api_test

# 5. No caBundle fight: force a sync, then the webhook still has a CA and the app stays Synced.
before="$(app workspaces '{.status.operationState.startedAt}')"
rev="$(app workspaces '{.spec.source.targetRevision}')"
kubectl -n "$ARGOCD_NS" patch applications.argoproj.io workspaces --type merge \
  -p "{\"operation\":{\"initiatedBy\":{\"username\":\"keelson-workspaces-smoke\"},\"sync\":{\"revision\":\"$rev\"}}}" >/dev/null
start=$(date +%s); phase=""
while (( $(date +%s) - start < SYNC_TIMEOUT )); do
  started="$(app workspaces '{.status.operationState.startedAt}')"; phase="$(app workspaces '{.status.operationState.phase}')"
  [[ -n "$started" && "$started" != "$before" && "$phase" =~ ^(Succeeded|Failed|Error)$ ]] && break
  sleep 5
done
[[ "$phase" == Succeeded ]] && ok "forced sync of workspaces: Succeeded" || fail "forced sync of workspaces: ${phase:-Timeout}"
empty="$(kubectl get validatingwebhookconfiguration "$WEBHOOK" -o json \
  | python3 -c 'import json,sys; print(sum(1 for w in json.load(sys.stdin)["webhooks"] if not w["clientConfig"].get("caBundle")))')"
[[ "$empty" == 0 ]] && ok "every workspaces webhook has a caBundle after the sync" || fail "$empty webhook(s) without caBundle"
sync="$(app workspaces '{.status.sync.status}')"
[[ "$sync" == Synced ]] && ok "workspaces Application is Synced" || fail "workspaces Application sync status: $sync"

echo '{"workspaces-smoke": "passed"}'
