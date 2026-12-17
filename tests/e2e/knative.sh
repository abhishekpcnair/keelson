#!/usr/bin/env bash
# Smoke test for the knative-serving and cluster-local-gateway modules (#156, ADR 0008).
#
# Run by tests/e2e/run.sh (make e2e MODULES=knative). Needs a running Keelson install with both modules on.
# Uses only upstream test content from .cache/upstream/<tag> (wrap, don't copy):
#   tests/knative_serving_helm_smoke_test.sh  a cluster-local ksvc, routed through knative-local-gateway
#   common/user-namespace/base                the test Profile, when the namespace is missing
#
# The upstream script ends by expecting 403 without a JWT. That holds only with upstream's
# cluster-local-gateway m2m-auth overlay. Keelson installs base, as upstream's example does, and base
# does not check JWTs. So this wrapper accepts exactly one failure: the 403 check that got 200.
# By then the script has already routed the fixture body with a token, so routing is proven.
# With auth.clusterLocalGateway.requireJwt (#172) the gateway has m2m-auth: then nothing is accepted.
#
# Environment: KEELSON_KNATIVE_TIMEOUT (seconds, number only; default 300), the wait for each Deployment.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"   # fail, log, on_exit, upstream_dir
# shellcheck source=tests/e2e/lib/kserve_classify.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/kserve_classify.sh"   # clg_jwt_on

UP="$(upstream_dir)"
PROFILE="kubeflow-user-example-com"
FIXTURE="knative-helm-routing"   # the fixture name in the upstream script
SMOKE="$UP/tests/knative_serving_helm_smoke_test.sh"
TIMEOUT="${KEELSON_KNATIVE_TIMEOUT:-300}"
[[ $TIMEOUT =~ ^[0-9]+$ ]] || fail "KEELSON_KNATIVE_TIMEOUT must be a number of seconds, got '$TIMEOUT'"
TIMEOUT="${TIMEOUT}s"
[[ -f "$SMOKE" ]] || fail "$SMOKE not found; run 'make upstream-cache'"

ok() { echo "ok   $*"; }

# 1. The Deployments upstream's install test waits for, plus net-istio and the local gateway.
for d in activator autoscaler controller webhook net-istio-controller net-istio-webhook; do
  kubectl -n knative-serving wait --for=condition=Available "deployment/$d" --timeout="$TIMEOUT" >/dev/null \
    || fail "deployment knative-serving/$d is not Available"
done
ok "knative-serving Deployments Available"
kubectl -n istio-system wait --for=condition=Available deployment/cluster-local-gateway --timeout="$TIMEOUT" >/dev/null \
  || fail "deployment istio-system/cluster-local-gateway is not Available; turn on the cluster-local-gateway module"
ok "cluster-local-gateway Available"

# 2. Runtime guard: the Knative local gateway Service selects cluster-local-gateway pods.
# Poll: the EndpointSlice controller can lag the Deployment's Available condition.
eps=""
for _ in $(seq 15); do
  eps="$(kubectl -n istio-system get endpointslices -l kubernetes.io/service-name=knative-local-gateway \
    -o jsonpath='{.items[*].endpoints[?(@.conditions.ready==true)].addresses[*]}' 2>/dev/null || true)"
  [[ -n "$eps" ]] && break
  sleep 2
done
[[ -n "$eps" ]] || fail "istio-system/knative-local-gateway has no endpoints; turn on the cluster-local-gateway module"
ok "knative-local-gateway has endpoints"

# 3. The test profile namespace with its default-editor ServiceAccount (the profile controller makes it).
if ! kubectl get namespace "$PROFILE" >/dev/null 2>&1; then
  kubectl apply -k "$UP/common/user-namespace/base" >/dev/null || fail "could not apply upstream test Profile"
fi
for _ in $(seq 60); do kubectl -n "$PROFILE" get serviceaccount default-editor >/dev/null 2>&1 && break; sleep 5; done
kubectl -n "$PROFILE" get serviceaccount default-editor >/dev/null 2>&1 \
  || fail "no default-editor ServiceAccount in $PROFILE after 300s"
ok "profile namespace $PROFILE with default-editor"

# 4. Upstream's routing test, unchanged. It keeps its fixture on failure, so delete it on every exit path.
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'kubectl -n "$PROFILE" delete services.serving.knative.dev "$FIXTURE" --ignore-not-found --wait=false >/dev/null 2>&1'
# shellcheck disable=SC2016
on_exit 'kubectl -n "$PROFILE" delete authorizationpolicies.security.istio.io "$FIXTURE" --ignore-not-found >/dev/null 2>&1'
mkdir -p "$E2E_CACHE"
ERR="$E2E_CACHE/knative-smoke.stderr"
on_exit 'rm -f "$ERR"'
rc=0
bash "$SMOKE" "$PROFILE" 2>"$ERR" || rc=$?
sed 's/^/  stderr: /' "$ERR"
if (( rc == 0 )); then
  ok "upstream knative_serving_helm_smoke_test.sh passed"
  exit 0
fi
# A non-zero exit passes only for the 403 check that got 200 (base gateway, no JWT check).
jwt=0; clg_jwt_on || jwt=$?
(( jwt != 2 )) || fail "could not read RequestAuthentication istio-system/cluster-local-gateway-jwt"
(( jwt != 0 )) || fail "upstream knative_serving_helm_smoke_test.sh failed (exit $rc) with the JWT check on (#172); see the stderr lines above"
if grep -q '^Expected the fixture body' "$ERR"; then
  fail "the Knative route did not return the fixture body (upstream script exit $rc)"
fi
codes="$(sed -n 's/^Expected HTTP 403 without a JWT, received: //p' "$ERR" | sort -u)"
if grep -qx 'Expected HTTP 403 without a JWT, received: 200' "$ERR" && [[ "$codes" == 200 ]]; then
  ok "the Knative route returned the fixture body with a token"
  echo "note the request without a JWT got 200, not 403. The base cluster-local-gateway does not check JWTs" \
    "(upstream's example installs base; its test installs the m2m-auth overlay). Accepted."
  exit 0
fi
fail "upstream knative_serving_helm_smoke_test.sh failed (exit $rc); see the stderr lines above"
