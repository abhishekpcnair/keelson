#!/usr/bin/env bash
# Smoke test for the katib module (#158), run by tests/e2e/run.sh after every Application is
# Synced and Healthy (scope MODULES=katib).
#
# Runs upstream's own Katib test from .cache/upstream/<tag>/tests, unchanged (CLAUDE.md rule 1:
# wrap, don't copy): tests/katib_test.sh applies tests/katib_test.yaml (Experiment "grid", two
# batch Job trials) and waits for the trials to succeed. Its 60s waits are upstream's.
#
# Checks:
#   0. The profile namespace kubeflow-user-example-com (upstream's common/user-namespace/base) has a
#      default-editor ServiceAccount and the metrics-collector label, and the four Katib Deployments
#      are Available.
#   1. Upstream's tests/katib_test.sh passes.
#   2. A default-editor token can list Experiments in the profile.
#   3. A token from a namespace that is not a profile is refused with Forbidden.
#   4. An unauthenticated GET /katib/ reaches oauth2-proxy (the UI is behind the login).
#   5. After a forced sync of the katib Application, every katib.kubeflow.org webhook still has a
#      caBundle, and the Application is Synced and Healthy (no ignoreDifferences needed).
#
# It keeps the Profile (pss.sh runs next on the same cluster). It deletes Experiment grid and the
# unauthorized namespace on exit. Tokens are never printed.
# Environment: KEELSON_ARGOCD_NAMESPACE (argocd), KEELSON_SYNC_TIMEOUT (300s).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

UPSTREAM="$(upstream_dir)"
KF_PROFILE=kubeflow-user-example-com   # the name in upstream's common/user-namespace/base
UNAUTH_NS="keelson-e2e-unauthorized"
ARGOCD_NS="${KEELSON_ARGOCD_NAMESPACE:-argocd}"
SYNC_TIMEOUT="${KEELSON_SYNC_TIMEOUT:-300}"
WEBHOOK=katib.kubeflow.org

[[ -x "$UPSTREAM/tests/katib_test.sh" && -f "$UPSTREAM/tests/katib_test.yaml" ]] \
  || fail "$UPSTREAM/tests/katib_test.sh not found; run 'make upstream-cache'"

app() { kubectl -n "$ARGOCD_NS" get applications.argoproj.io katib -o "jsonpath=$1"; }
redact() { sed -E 's/eyJ[A-Za-z0-9._-]+/<token>/g'; }

# On failure: diagnostics first, then the cleanup deletes Experiment grid.
cleanup() {
  local rc="$E2E_EXIT_RC"
  if [[ "$rc" != 0 ]]; then
    {
      echo "---- katib.sh failed (rc=$rc)"
      kubectl -n kubeflow get pods -o wide 2>&1 || true
      kubectl -n "$KF_PROFILE" get pods -o wide 2>&1 || true
      kubectl -n "$KF_PROFILE" get experiments.kubeflow.org,trials.kubeflow.org -o yaml 2>&1 | tail -n 200 || true
      kubectl -n "$KF_PROFILE" get events --sort-by=.lastTimestamp 2>&1 | tail -n 30 || true
      kubectl -n kubeflow logs deployment/katib-controller --tail=100 2>&1 || true
      kubectl -n kubeflow logs deployment/katib-db-manager --tail=50 2>&1 || true
      kubectl -n "$ARGOCD_NS" get applications.argoproj.io katib -o jsonpath='{.status.sync.status}/{.status.health.status}{"\n"}' 2>&1 || true
      echo "---- end katib.sh diagnostics"
    } 2>&1 | redact >&2
  fi
  kubectl -n "$KF_PROFILE" delete experiments.kubeflow.org grid --ignore-not-found --wait=false >/dev/null 2>&1 || true
  kubectl delete namespace "$UNAUTH_NS" --ignore-not-found --wait=false >/dev/null 2>&1 || true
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
has_metrics_label() {
  [[ "$(kubectl get namespace "$KF_PROFILE" -o jsonpath='{.metadata.labels.katib\.kubeflow\.org/metrics-collector-injection}')" == enabled ]]
}

log "0. profile $KF_PROFILE and the Katib Deployments"
if kubectl get namespace "$KF_PROFILE" >/dev/null 2>&1; then
  log "namespace $KF_PROFILE already exists; using it"
else
  log "creating the example profile from upstream's common/user-namespace/base"
  kubectl apply -k "$UPSTREAM/common/user-namespace/base" >/dev/null
fi
wait_for 180 "ServiceAccount default-editor in $KF_PROFILE" \
  kubectl -n "$KF_PROFILE" get serviceaccount default-editor
wait_for 180 "label katib.kubeflow.org/metrics-collector-injection=enabled on $KF_PROFILE" has_metrics_label
for d in katib-controller katib-db-manager katib-mysql katib-ui; do
  kubectl -n kubeflow wait --for=condition=Available "deployment/$d" --timeout=300s >/dev/null \
    || fail "Deployment $d in kubeflow is not Available after 300s"
done

log "1. upstream tests/katib_test.sh in $KF_PROFILE"
# The script uses tests/katib_test.yaml relative to the upstream repo root.
(cd "$UPSTREAM" && ./tests/katib_test.sh "$KF_PROFILE")

log "2. default-editor can list Experiments"
TOKEN="$(kubectl -n "$KF_PROFILE" create token default-editor)"
kubectl get experiments.kubeflow.org -n "$KF_PROFILE" --token="$TOKEN" >/dev/null 2>&1 \
  || fail "default-editor could not list experiments.kubeflow.org in $KF_PROFILE"
unset TOKEN

log "3. a token from a namespace that is not a profile is refused"
kubectl create namespace "$UNAUTH_NS" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n "$UNAUTH_NS" create serviceaccount test-unauthorized --dry-run=client -o yaml | kubectl apply -f - >/dev/null
UNAUTH_TOKEN="$(kubectl -n "$UNAUTH_NS" create token test-unauthorized)"
err="$(mktemp)"
on_exit "rm -f '$err'"
if kubectl get experiments.kubeflow.org -n "$KF_PROFILE" --token="$UNAUTH_TOKEN" >/dev/null 2>"$err"; then
  fail "test-unauthorized could list experiments.kubeflow.org in $KF_PROFILE"
fi
unset UNAUTH_TOKEN
# A network error or a bad token is not a pass: the API server must answer Forbidden.
grep -q Forbidden "$err" \
  || fail "the unauthorized request failed, but not with Forbidden: $(redact <"$err" | head -n 3)"

log "4. GET /katib/ without a login reaches oauth2-proxy"
port_forward_gateway
body="$E2E_CACHE/katib-ui.body"
: > "$body"
read -r code loc <<<"$(curl -s -o "$body" --max-time 15 -w '%{http_code} %{redirect_url}' "http://localhost:$GATEWAY_PORT/katib/")" || true
log "GET /katib/ -> ${code:-none} ${loc:-}"
case "${code:-none}" in
  302) [[ "$loc" == */oauth2/start* ]] || fail "GET /katib/ redirected to '$loc', expected /oauth2/start" ;;
  401|403) grep -q 'action="/oauth2/start"' "$body" \
             || fail "GET /katib/ was refused with $code, but not by oauth2-proxy (no sign-in form)" ;;
  *) fail "an unauthenticated GET /katib/ must get oauth2-proxy's sign-in page or a redirect to /oauth2/start (got '${code:-none}')" ;;
esac

log "5. forced sync of katib keeps the webhook caBundles"
before="$(app '{.status.operationState.startedAt}')"
rev="$(app '{.spec.source.targetRevision}')"
kubectl -n "$ARGOCD_NS" patch applications.argoproj.io katib --type merge \
  -p "{\"operation\":{\"initiatedBy\":{\"username\":\"keelson-katib-smoke\"},\"sync\":{\"revision\":\"$rev\"}}}" >/dev/null
start=$SECONDS; phase=""
while (( SECONDS - start < SYNC_TIMEOUT )); do
  started="$(app '{.status.operationState.startedAt}')"; phase="$(app '{.status.operationState.phase}')"
  [[ -n "$started" && "$started" != "$before" && "$phase" =~ ^(Succeeded|Failed|Error)$ ]] && break
  sleep 5
done
[[ "$phase" == Succeeded ]] || fail "forced sync of katib: ${phase:-timeout after ${SYNC_TIMEOUT}s}"
# Three webhooks in all: two mutating (experiment defaulter, pod mutator), one validating.
counts="$(python3 - <(kubectl get mutatingwebhookconfiguration "$WEBHOOK" -o json) <(kubectl get validatingwebhookconfiguration "$WEBHOOK" -o json) <<'EOF'
import json, sys
hooks = [w for f in sys.argv[1:] for w in json.load(open(f)).get("webhooks", [])]
print(len(hooks), sum(1 for w in hooks if not w.get("clientConfig", {}).get("caBundle")))
EOF
)" || fail "could not read the $WEBHOOK webhook configurations"
read -r total empty <<<"$counts"
[[ "$total" == 3 ]] || fail "expected 3 webhooks in the $WEBHOOK configurations, found ${total:-none}"
[[ "$empty" == 0 ]] || fail "$empty of 3 $WEBHOOK webhook(s) have no caBundle after the sync"
deadline=$((SECONDS + SYNC_TIMEOUT))
until [[ "$(app '{.status.sync.status}/{.status.health.status}')" == Synced/Healthy ]]; do
  (( SECONDS < deadline )) || fail "katib Application is $(app '{.status.sync.status}/{.status.health.status}') after the forced sync"
  sleep 5
done

log "katib: OK"
