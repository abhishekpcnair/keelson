#!/usr/bin/env bash
# Smoke test for the kserve and kserve-ui modules (#157, ADR 0008).
#
# Run by tests/e2e/run.sh (make e2e MODULES=kserve or kserve-jwt). Needs a running Keelson install with
# knative-serving, cluster-local-gateway, kserve and kserve-ui on. Uses only upstream test content
# from .cache/upstream/<tag> (wrap, don't copy):
#   tests/kserve_test.sh        upstream's KServe test, run unchanged
#   common/user-namespace/base  the test Profile, when the namespace is missing
#
# Upstream's test 5 forwards svc/cluster-local-gateway 8081:80, a Gateway port with no routes.
# upstream-fact: that is so at 26.10.0. So on base it gets 404 with and without a token and checks
# nothing about auth (#262). The script stops there: tests 6 and 7 do not run, and that row does not test cluster-local auth.
# With auth.clusterLocalGateway.requireJwt (#172, the kserve-jwt row) the gateway has upstream's
# m2m-auth overlay: then exit 0 of upstream's script (tests 1 to 7) is the only pass. Test 2b can race upstream's policy
# poll; the wrapper prints race diagnostics (#265) and runs upstream's script once more, with a ::warning.
# Upstream accepts 404 and 503 in test 2b. The wrapper then asks the same host for up to 60s and needs a 200
# (#265). lib/kserve_kubectl.sh does that from inside upstream's run, just before its delete of isvc-sklearn.
# Step 2b checks that the KServe controller watches Knative Services (#265), before the profile step.
# A failed host route check prints only the race diagnostics (none after a 200 without a prediction).
# Any other failure of upstream's script that the wrapper does not accept prints an InferenceService diagnostics group.
#
# Needs: localhost:8080 (upstream's test 3 hard-codes it) and a free localhost:8081 (the script makes
# its own cluster-local-gateway port-forward there). Egress to storage.googleapis.com (models),
# Docker Hub, gcr.io and ghcr.io. Python 3.10 to 3.13 (the kserve SDK's range); python3.12 is used
# when it exists, as upstream CI uses 3.12.
#
# Environment: KEELSON_KSERVE_TIMEOUT (300s), the wait for each Deployment.
# Upstream bump: re-check KSERVE_NO_KSVC_WATCH (the log line), the control-plane=kserve-controller-manager
# selector and the manager container in lib/kserve_classify.sh against the new controller (#265).
# Re-check upstream's test 2b line and its "kubectl delete inferenceservice isvc-sklearn" (lib/kserve_kubectl.sh) too.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"   # fail, log, on_exit, upstream_dir, port_forward_gateway
# shellcheck source=tests/e2e/lib/kserve_classify.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/kserve_classify.sh"   # kserve_test5_on_base, kserve_propagation_race, kserve_host_route_*, *_diagnostics, kserve_watch_verdicts, clg_jwt_on
# shellcheck source=tests/e2e/lib/kserve_art.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/kserve_art.sh"   # kserve_art_default_check (#223)

# Python packages for upstream's script. Upstream gives version ranges only (kserve_test.sh runs
# pip install "pytest>=7.0.0" "kserve>=0.16.0" "kubernetes>=18.20.0,<37" "requests>=2.18.4") and its
# CI pins none. These exact pins sit inside those ranges; kserve matches the controller (v0.21.0).
# Check them on each upstream bump.
KSERVE_PIP_PINS=("kserve==0.21.0" "kubernetes==36.0.3" "pytest==9.2.0" "requests==2.34.2")

UP="$(upstream_dir)"
PROFILE="kubeflow-user-example-com"
SMOKE="$UP/tests/kserve_test.sh"
TIMEOUT="${KEELSON_KSERVE_TIMEOUT:-300}s"
LOCAL_PF='kubectl port-forward -n istio-system svc/cluster-local-gateway 8081:80'   # upstream's test 5
[[ -f "$SMOKE" ]] || fail "$SMOKE not found; run 'make upstream-cache'"
grep -q '^kubectl delete inferenceservice isvc-sklearn ' "$SMOKE" \
  || fail "$SMOKE has no 'kubectl delete inferenceservice isvc-sklearn' line; update the match in tests/e2e/lib/kserve_kubectl.sh (#265)"
[[ "$GATEWAY_PORT" == 8080 ]] || fail "GATEWAY_PORT must be 8080: upstream's kserve_test.sh test 3 hard-codes localhost:8080"

ok() { echo "ok   $*"; }

# 0. Port 8081 must be free before the upstream script starts its port-forward there.
if (exec 3<>/dev/tcp/127.0.0.1/8081) 2>/dev/null; then
  fail "localhost:8081 is in use; upstream's kserve_test.sh forwards svc/cluster-local-gateway to it. Free the port and rerun"
fi

# 1. The Deployments upstream's install test waits for, plus Knative and the local gateway.
for d in kserve-controller-manager kserve-localmodel-controller-manager llmisvc-controller-manager \
  kserve-models-web-application; do
  kubectl -n kserve wait --for=condition=Available "deployment/$d" --timeout="$TIMEOUT" >/dev/null \
    || fail "deployment kserve/$d is not Available"
done
ok "kserve Deployments Available"
for d in activator autoscaler controller webhook net-istio-controller net-istio-webhook; do
  kubectl -n knative-serving wait --for=condition=Available "deployment/$d" --timeout="$TIMEOUT" >/dev/null \
    || fail "deployment knative-serving/$d is not Available; turn on the knative-serving module"
done
kubectl -n istio-system wait --for=condition=Available deployment/cluster-local-gateway --timeout="$TIMEOUT" >/dev/null \
  || fail "deployment istio-system/cluster-local-gateway is not Available; turn on the cluster-local-gateway module"
eps="$(kubectl -n istio-system get endpoints knative-local-gateway -o jsonpath='{.subsets[*].addresses[*].ip}')" \
  || fail "no Endpoints istio-system/knative-local-gateway"
[[ -n "$eps" ]] || fail "istio-system/knative-local-gateway has no endpoints"
ok "Knative Deployments and cluster-local-gateway Available"
# The JWT check at the local gateway (#172): with it, upstream's test 5 failure is not accepted.
jwt=0; clg_jwt_on || jwt=$?
(( jwt != 2 )) || fail "could not read RequestAuthentication istio-system/cluster-local-gateway-jwt"
if (( jwt == 0 )); then ok "cluster-local-gateway has the JWT check (m2m-auth): upstream tests 1 to 7 must pass"; fi

# 2. The ClusterServingRuntimes can fail the KServe webhook on the first sync, if the webhook
# configuration is applied before the controller is ready; ArgoCD's retry then applies them. All of
# upstream's runtimes exist, so the sync (with any retries) applied them. The expected count comes
# from the pinned upstream build, so an upstream bump that adds or removes a runtime does not fail here.
want="$(kubectl kustomize "$UP/applications/kserve/kserve" | grep -c '^kind: ClusterServingRuntime$')" \
  || fail "could not count ClusterServingRuntimes in $UP/applications/kserve/kserve"
n="$(kubectl get clusterservingruntimes.serving.kserve.io -o name | wc -l)" \
  || fail "could not list ClusterServingRuntimes"
(( n == want )) || fail "expected $want ClusterServingRuntimes, found $n (did the kserve sync retry finish?)"
ok "$want ClusterServingRuntimes"

# 2b. The KServe controller watches Knative Services (#265). At start it asks discovery for Knative's
# Service CRD once and caches a "not found" for the life of the process (KServe v0.21.0), then rejects
# every Knative-mode InferenceService (event ServerlessModeRejected). A plain helm install has no wave
# order, so the controller can start first. Like trainer.sh 0b (#143): restart once under helm only.
WATCH_DIR="$E2E_CACHE/kserve-watch"   # before/ and after/ keep the logs of each check
rm -rf "$WATCH_DIR"
watch_ok() {
  local v
  mkdir -p "$WATCH_DIR/$1"
  v="$(kserve_watch_verdicts "$WATCH_DIR/$1")" \
    || fail "no running kserve-controller pod, or its manager log could not be read; that is not a pass"
  awk '{ print "  kserve-controller " $0 }' <<<"$v"
  kserve_verdicts_ok "$v"
}
if ! watch_ok before; then
  case "$(kserve_watch_action "${E2E_INSTALL:-}")" in
    fail-unset) fail "E2E_INSTALL is not set (run.sh exports it; set helm or root-app when you run this script alone)" ;;
    fail-root-app) fail "kserve-controller logged \"$KSERVE_NO_KSVC_WATCH\" although the sync waves order the install (knative-serving 30, kserve 40).
  It rejects every Knative-mode InferenceService until it restarts. Restart it with:
  kubectl -n kserve rollout restart deployment/kserve-controller-manager" ;;
  esac
  echo "::warning::kserve.sh: kserve-controller started before Knative's Service CRD existed (helm install, no wave order); restarting it once (#265)"
  kubectl -n kserve rollout restart deployment/kserve-controller-manager >/dev/null || fail "could not restart kserve-controller-manager"
  kubectl -n kserve rollout status deployment/kserve-controller-manager --timeout=300s >/dev/null \
    || fail "deployment kserve/kserve-controller-manager did not roll out after the restart"
  watch_ok after || fail "kserve-controller still logs \"$KSERVE_NO_KSVC_WATCH\" after the restart; check that Knative's CRDs are installed"
fi
ok "kserve-controller watches Knative Services (no \"$KSERVE_NO_KSVC_WATCH\" line)"

# 3. The test profile namespace with its default-editor ServiceAccount (the profile controller makes it).
if ! kubectl get namespace "$PROFILE" >/dev/null 2>&1; then
  kubectl apply -k "$UP/common/user-namespace/base" >/dev/null || fail "could not apply upstream test Profile"
fi
for _ in $(seq 60); do kubectl -n "$PROFILE" get serviceaccount default-editor >/dev/null 2>&1 && break; sleep 5; done
kubectl -n "$PROFILE" get serviceaccount default-editor >/dev/null 2>&1 \
  || fail "no default-editor ServiceAccount in $PROFILE after 300s"
ok "profile namespace $PROFILE with default-editor"

# 3b. The ART explainer default tag is pinned (#223): a server-side dry run, no pod, no image pull.
kserve_art_default_check "$PROFILE"

# 4. The gateway on localhost:8080, then upstream CI's wait for the local gateway config to propagate.
port_forward_gateway
log "Waiting 60s for the Istio configuration to propagate (as upstream CI does)"
sleep 60

# 5. A venv with the pins first on PATH, so the upstream script's pip and python are the venv's.
PY="$(command -v python3.12 || command -v python3)" || fail "no python3 on PATH"
py_ok() { "$1" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 14) else 1)'; }
py_ok "$PY" || fail "$PY is $("$PY" -V 2>&1); the kserve SDK needs Python 3.10 to 3.13"
VENV="$E2E_CACHE/kserve-venv"
mkdir -p "$E2E_CACHE"
# Recreate a cached venv whose interpreter is missing or outside the supported range.
if [[ -x "$VENV/bin/python" ]] && ! py_ok "$VENV/bin/python" 2>/dev/null; then rm -rf "$VENV"; fi
[[ -x "$VENV/bin/python" ]] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install --quiet --disable-pip-version-check "${KSERVE_PIP_PINS[@]}" \
  || fail "pip install of ${KSERVE_PIP_PINS[*]} failed"

# 6. Cleanup on every exit and before a re-run (foreground: each ISVC outlives its Knative Service).
# Upstream keeps its fixtures and its 8081 port-forward. Kill only that port-forward, by whole command.
delete_fixtures() {
  pkill -f "^([^ ]*/)?${LOCAL_PF}\$" 2>/dev/null || true
  kubectl -n "$PROFILE" delete inferenceservices.serving.kserve.io isvc-sklearn sklearn-iris isvc-sklearn-raw --ignore-not-found --cascade=foreground --wait=false >/dev/null 2>&1 || true
  kubectl -n "$PROFILE" delete authorizationpolicies.security.istio.io allow-isvc-sklearn allow-isvc-sklearn-raw --ignore-not-found >/dev/null 2>&1 || true
  kubectl -n "$PROFILE" delete services.serving.knative.dev secure-model-predictor --ignore-not-found --cascade=foreground --wait=false >/dev/null 2>&1 || true
  kubectl delete namespace attacker-namespace --ignore-not-found --wait=false >/dev/null 2>&1 || true
  rm -f /tmp/kserve_xcrf.txt
}
on_exit delete_fixtures

# 7. Fixtures from an earlier run may still be terminating; let them go before upstream applies them again.
wait_fixtures_gone() {
  kubectl -n "$PROFILE" wait --for=delete inferenceservices.serving.kserve.io/isvc-sklearn \
    inferenceservices.serving.kserve.io/sklearn-iris inferenceservices.serving.kserve.io/isvc-sklearn-raw \
    services.serving.knative.dev/secure-model-predictor --timeout=120s >/dev/null 2>&1 || true
}
wait_fixtures_gone

# 8. Upstream's test, unchanged. stdout and stderr go to separate files per attempt (kept for diagnosis).
SHIM="$E2E_CACHE/kserve-shim" ROUTE="$E2E_CACHE/kserve-host-route.txt" KUBECTL="$(command -v kubectl)"
mkdir -p "$SHIM"; ln -sf "$E2E_ROOT/tests/e2e/lib/kserve_kubectl.sh" "$SHIM/kubectl"
run_upstream() {
  OUT="$E2E_CACHE/kserve-smoke-attempt$1.stdout" ERR="$E2E_CACHE/kserve-smoke-attempt$1.stderr" rc=0
  rm -f "$ROUTE"
  # shellcheck disable=SC2094  # the probe reads $OUT while upstream writes it, on purpose
  KSERVE_SHIM_KUBECTL="$KUBECTL" KSERVE_SHIM_NS="$PROFILE" KSERVE_SHIM_STDOUT="$OUT" KSERVE_SHIM_ROUTE="$ROUTE" \
    PATH="$SHIM:$VENV/bin:$PATH" bash "$SMOKE" "$PROFILE" >"$OUT" 2>"$ERR" || rc=$?
  sed 's/^/  stdout: /' "$OUT"
  [[ ! -s "$ROUTE" ]] || cat "$ROUTE"   # the probe after an accepted 404 or 503 in test 2b
  tail -n 100 "$ERR" | sed 's/^/  stderr: /'
  log "Full stderr trace: $ERR"
}
attempt=1; run_upstream 1
if (( rc != 0 )) && kserve_propagation_race "$OUT"; then
  echo "::warning::kserve.sh: upstream test 2b raced the AuthorizationPolicy propagation (poll stopped on HTTP 404); running upstream's script once more (#262)"
  kserve_race_diagnostics "$PROFILE" "${KSERVE_INGRESS_HOST_PORT:-localhost:8080}" || true   # before the fixtures go
  delete_fixtures; wait_fixtures_gone
  attempt=2; run_upstream 2
fi
FREEZE="$E2E_CACHE/kserve-pip-freeze.txt"
"$VENV/bin/pip" freeze --disable-pip-version-check >"$FREEZE" || true
log "Python packages used (full list for a reproducible run: $FREEZE):"
grep -iE '^(kserve|kubernetes|pytest|requests)==' "$FREEZE" | sed 's/^/  /' || true

# Upstream accepts 404 for test 2a with a token, so path-based routing is not shown to work (#263).
code2a="$(sed -nE 's/^Test 2a path-based \(with token\): HTTP ([0-9]+) .*/\1/p' "$OUT" | head -n 1)"
tried="$( ((attempt == 2)) && echo "attempt 2 of 2" || echo "no re-run"); test 2a path-based (with token) got HTTP ${code2a:-none}, see #263"
host_route_ok() {
  route="$(kserve_host_route_verdict "$OUT" "$ROUTE")" \
    || fail "upstream accepted HTTP $(kserve_code_2b "$OUT") in test 2b, but the host route gave no prediction (#265): $(sed -n 's/^host-route down: //p' "$ROUTE" 2>/dev/null | grep -m 1 . || echo "no probe result (after a 200, see the test 2b line above)")"
}
if (( rc == 0 )); then
  host_route_ok
  ok "upstream kserve_test.sh passed tests 1 to 7 (host-based route with a token: $route; $tried)"
  exit 0
fi

# 9. A non-zero exit passes only for test 5 on base (kserve_test5_on_base), judged on whole stdout lines.
# With the JWT check on (#172) nothing is accepted.
if (( jwt != 0 )) && kserve_test5_on_base "$OUT"; then
  host_route_ok
  ok "upstream kserve_test.sh tests 1 to 4: SDK prediction, host-based route with a token ($route), models web app API, Knative auth at kubeflow-gateway ($tried)"
  echo "note on base, upstream test 5 reaches a cluster-local-gateway port with no routes (404 with and without a token), so it checks nothing about auth." \
    "Upstream tests 6 (namespace isolation) and 7 (Standard mode) did not run. This row does not test cluster-local auth." \
    "Follow-up: https://github.com/abhishekpcnair/keelson/issues/172"
  exit 0
fi
if (( attempt == 2 )) && kserve_propagation_race "$OUT"; then
  kserve_race_diagnostics "$PROFILE" "${KSERVE_INGRESS_HOST_PORT:-localhost:8080}" || true
fi
kserve_isvc_diagnostics "$PROFILE" "$WATCH_DIR" || true   # in the job log, before the fixtures go (#265)
fail "upstream kserve_test.sh failed (exit $rc, attempt $attempt of 2); see the stdout lines above and $ERR"
