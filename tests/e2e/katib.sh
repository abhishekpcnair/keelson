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
#      default-editor ServiceAccount and the metrics-collector label, and the Katib Deployments
#      are Available. katib-mysql is checked only when db-manager has no KATIB_MYSQL_DB_HOST (#167).
#   1. Upstream's tests/katib_test.sh passes.
#   2. The profile's default-editor ServiceAccount may list Experiments (kubectl auth can-i).
#   3. A ServiceAccount from a namespace that is not a profile is refused with Forbidden.
#      Steps 2 and 3 use impersonation (--as, --as-group). Kind's kubeconfig signs in with a client
#      certificate, and the API server uses it before any --token, so a token would not change the
#      identity. No tokens are created.
#   4. The katib-ui VirtualService routes /katib/ on kubeflow/kubeflow-gateway, the UI answers 200
#      on /katib/ over a port-forward to deployment/katib-ui (no gateway, no login), and an
#      unauthenticated GET /katib/ on the gateway reaches oauth2-proxy.
#   5. After a forced sync of the katib Application, every katib.kubeflow.org webhook still has a
#      caBundle, and the Application is Synced and Healthy (no ignoreDifferences needed).
#
# It keeps the Profile (pss.sh runs next on the same cluster). It deletes Experiment grid and the
# unauthorized namespace on exit.
# Environment: KEELSON_ARGOCD_NAMESPACE (argocd), KEELSON_SYNC_TIMEOUT (300s),
#   KATIB_UI_PORT (8082, the local end of the katib-ui port-forward).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

UPSTREAM="$(upstream_dir)"
KF_PROFILE=kubeflow-user-example-com   # the name in upstream's common/user-namespace/base
UNAUTH_NS="keelson-e2e-unauthorized"
ARGOCD_NS="${KEELSON_ARGOCD_NAMESPACE:-argocd}"
SYNC_TIMEOUT="${KEELSON_SYNC_TIMEOUT:-300}"
WEBHOOK=katib.kubeflow.org
KATIB_UI_PORT="${KATIB_UI_PORT:-8082}"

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
      echo "Experiment grid conditions:"
      kubectl -n "$KF_PROFILE" get experiments.kubeflow.org grid -o jsonpath='{.status.conditions}{"\n"}' 2>&1 || true
      kubectl -n "$KF_PROFILE" get experiments.kubeflow.org,trials.kubeflow.org -o wide 2>&1 || true
      kubectl -n "$KF_PROFILE" get trials.kubeflow.org -o yaml 2>&1 | tail -n 150 || true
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
deploys=(katib-controller katib-db-manager katib-ui)
# With database.external.katib on (#167) the chart deletes bundled katib-mysql and sets
# KATIB_MYSQL_DB_HOST on db-manager. Decide from that setting, so a missing katib-mysql still fails.
env=$(kubectl -n kubeflow get deployment katib-db-manager -o jsonpath='{.spec.template.spec.containers[*].env[*].name}') \
  || fail "can't read the katib-db-manager env"
grep -qw KATIB_MYSQL_DB_HOST <<<"$env" || deploys+=(katib-mysql)
for d in "${deploys[@]}"; do
  kubectl -n kubeflow wait --for=condition=Available "deployment/$d" --timeout=300s >/dev/null \
    || fail "Deployment $d in kubeflow is not Available after 300s"
done

log "1. upstream tests/katib_test.sh in $KF_PROFILE"
# A quick re-run can find the last run's Experiment still terminating (cleanup does not wait).
kubectl -n "$KF_PROFILE" wait --for=delete experiments.kubeflow.org/grid --timeout=120s >/dev/null 2>&1 || true
# The script uses tests/katib_test.yaml relative to the upstream repo root.
(cd "$UPSTREAM" && ./tests/katib_test.sh "$KF_PROFILE")

log "2. default-editor may list Experiments"
SA_GROUPS=(--as-group=system:serviceaccounts --as-group=system:authenticated)
answer="$(kubectl auth can-i list experiments.kubeflow.org -n "$KF_PROFILE" \
  --as="system:serviceaccount:$KF_PROFILE:default-editor" \
  --as-group="system:serviceaccounts:$KF_PROFILE" "${SA_GROUPS[@]}" 2>&1)" || true
[[ "$answer" == yes ]] \
  || fail "default-editor may not list experiments.kubeflow.org in $KF_PROFILE (can-i: $answer)"

log "3. a ServiceAccount from a namespace that is not a profile is refused"
kubectl create namespace "$UNAUTH_NS" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n "$UNAUTH_NS" create serviceaccount test-unauthorized --dry-run=client -o yaml | kubectl apply -f - >/dev/null
err="$(mktemp)"
on_exit "rm -f '$err'"
if kubectl get experiments.kubeflow.org -n "$KF_PROFILE" \
     --as="system:serviceaccount:$UNAUTH_NS:test-unauthorized" \
     --as-group="system:serviceaccounts:$UNAUTH_NS" "${SA_GROUPS[@]}" >/dev/null 2>"$err"; then
  fail "test-unauthorized could list experiments.kubeflow.org in $KF_PROFILE"
fi
# A network error is not a pass: the API server must answer Forbidden.
grep -q Forbidden "$err" \
  || fail "the unauthorized request failed, but not with Forbidden: $(head -n 3 "$err")"

log "4. the /katib/ route and the UI"
vs="$(kubectl -n kubeflow get virtualservice katib-ui -o jsonpath='{.spec.gateways[0]} {.spec.http[0].match[0].uri.prefix}')" \
  || fail "no VirtualService katib-ui in kubeflow"
# Upstream writes the short name. Istio resolves it in the VirtualService's
# own namespace (kubeflow), so both spellings name the same gateway.
[[ "$vs" == "kubeflow/kubeflow-gateway /katib/" || "$vs" == "kubeflow-gateway /katib/" ]] \
  || fail "VirtualService katib-ui: expected gateway kubeflow/kubeflow-gateway and prefix /katib/, got '$vs'"
# Straight to the app: no gateway, no AuthorizationPolicy, no login.
mkdir -p "$E2E_CACHE"
kubectl -n kubeflow port-forward deployment/katib-ui "$KATIB_UI_PORT:8080" >"$E2E_CACHE/katib-ui-port-forward.log" 2>&1 &
E2E_KATIB_PF=$!
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'kill "${E2E_KATIB_PF:-}" 2>/dev/null'
code=none
for _ in $(seq 1 20); do
  code="$(curl -s -o /dev/null --max-time 10 -w '%{http_code}' "http://localhost:$KATIB_UI_PORT/katib/")" || code=none
  [[ "$code" == 200 ]] && break
  kill -0 "$E2E_KATIB_PF" 2>/dev/null || fail "katib-ui port-forward exited: $(cat "$E2E_CACHE/katib-ui-port-forward.log")"
  sleep 3
done
log "katib-ui GET /katib/ -> $code"
[[ "$code" == 200 ]] || fail "katib-ui did not answer 200 on /katib/ over a port-forward (got '$code')"
# Through the gateway, without a login, oauth2-proxy must answer.
port_forward_gateway
body="$E2E_CACHE/katib-ui.body"
: > "$body"
read -r code loc <<<"$(curl -s -o "$body" --max-time 15 -w '%{http_code} %{redirect_url}' "http://localhost:$GATEWAY_PORT/katib/")" || true
log "gateway GET /katib/ -> ${code:-none} ${loc:-}"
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
counts="$(py - <(kubectl get mutatingwebhookconfiguration "$WEBHOOK" -o json) <(kubectl get validatingwebhookconfiguration "$WEBHOOK" -o json) <<'EOF'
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
