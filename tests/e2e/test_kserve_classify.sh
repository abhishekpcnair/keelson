#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/kserve_classify.sh (#262, #265). Run by `make rules`; needs no cluster.
# race-gateway-synthetic.log is synthetic (Istio's default access-log format): no raced run has printed one yet.
# Its addresses are illustrative; port-forwarded requests come from 127.0.0.1 inside the gateway pod.
# Fixtures: stdout cut from v0.2 matrix jobs 142415297424 (test 5) and 142415045396 (race; HTML body lines dropped).
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh   # on_exit: no raw EXIT trap in tests/e2e (#226)
# shellcheck source=tests/e2e/lib/kserve_classify.sh
source tests/e2e/lib/kserve_classify.sh
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
T5=tests/e2e/fixtures/kserve/test5-142415297424.stdout
RACE=tests/e2e/fixtures/kserve/race-142415045396.stdout
failures=0

# check <name> <classifier> <want: yes|no> <file>
check() {
  local got=no
  "$2" "$4" && got=yes
  if [[ "$got" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: $2 said $got, want $3"; failures=$((failures + 1)); fi
}

check "test 5: the 404 pair on base is accepted" kserve_test5_on_base yes "$T5"
check "test 5: the race is not a test 5 acceptance" kserve_test5_on_base no "$RACE"
check "race: the job log matches" kserve_propagation_race yes "$RACE"
check "race: test 5 on base is not the race" kserve_propagation_race no "$T5"

# Negative: test 5 without a token got 200 (the old, never-observed acceptance) must fail.
sed -e 's/(no token): HTTP 404 |/(no token): HTTP 200 |/' -e 's/got 404$/got 200/' "$T5" >"$tmp/t5-200"
check "test 5: 200 without a token is rejected" kserve_test5_on_base no "$tmp/t5-200"
# Negative: test 5 with a body (a route answered) is not the exact pair.
sed 's/(with token): HTTP 404 | $/(with token): HTTP 404 | no route/' "$T5" >"$tmp/t5-body"
check "test 5: a 404 with a body is rejected" kserve_test5_on_base no "$tmp/t5-body"
# Negative: test 6 started.
{ cat "$T5"; echo 'Test 6 namespace isolation: HTTP 403 |'; } >"$tmp/t5-t6"
check "test 5: a later test that started is rejected" kserve_test5_on_base no "$tmp/t5-t6"
# Negative: the 2b FAIL without the 404 poll line (the policy was in force, still 403).
sed 's/propagated after 5 seconds (HTTP 404)/propagated after 10 seconds (HTTP 200)/' "$RACE" >"$tmp/race-200"
check "race: 2b FAIL after a 200 poll is not the race" kserve_propagation_race no "$tmp/race-200"
# Negative: two FAIL lines.
{ cat "$RACE"; echo 'FAIL: Path-based: Expected 403/302 without token, got 200'; } >"$tmp/race-2fail"
check "race: two FAIL lines are not the race" kserve_propagation_race no "$tmp/race-2fail"
{ cat "$T5"; echo 'FAIL: Cluster-local-gateway unauthenticated access should return 403, got 404'; } >"$tmp/t5-2fail"
check "test 5: two FAIL lines are rejected" kserve_test5_on_base no "$tmp/t5-2fail"

# Race diagnostics (#265): stub kubectl and curl first on PATH. They record their arguments.
mkdir "$tmp/bin"
cat >"$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "$*" >>"$STUB_DIR/kubectl.args"
[[ -n "${STUB_FAIL:-}" ]] && { echo "stub kubectl error" >&2; exit 1; }
case "$*" in
  *" logs "*) cat "$STUB_LOG" ;;
  *"create token"*) echo STUB-TOKEN-265 ;;
  *" get "*) printf '%s\n' 'KIND NAME CREATED READY REASON GATEWAYS' 'InferenceService isvc-sklearn 2026-12-01T10:00:00Z True <none> <none>' \
    'InferenceService sklearn-iris 2026-12-01T09:00:00Z True <none> <none>' 'VirtualService isvc-sklearn-predictor-ingress 2026-12-01T10:00:01Z <none> <none> [knative-serving/knative-ingress-gateway]' ;;
esac
STUB
cat >"$tmp/bin/curl" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$@" >"$STUB_DIR/curl.args"
[[ -n "${STUB_FAIL:-}" ]] && exit 1
printf 'HTTP/1.1 404 Not Found\r\nserver: istio-envoy\r\ncontent-length: 9\r\n\r\nnot found'
STUB
chmod +x "$tmp/bin/kubectl" "$tmp/bin/curl"
export STUB_DIR="$tmp" STUB_LOG=tests/e2e/fixtures/kserve/race-gateway-synthetic.log
NS=kubeflow-user-example-com
diag() { PATH="$tmp/bin:$PATH" kserve_race_diagnostics "$NS" localhost:8080 >"$tmp/diag" 2>&1 || true; }
expect() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; failures=$((failures + 1)); fi; }

diag
expect "diag: two gw-log lines, the host-route 404s" '[[ $(grep -c "^gw-log" "$tmp/diag") == 2 ]] && grep -q "^gw-log  \[istio-ingressgateway-[^]]*\] .* 404 NR route_not_found .*\"isvc-sklearn.$NS.example.com\" \"-\" - " "$tmp/diag"'
expect "diag: a host-route 404 from an upstream keeps its cluster, not the addresses" 'grep -q " 404 - via_upstream .*\"isvc-sklearn.$NS.example.com\" \"10.244.0.40:8082\" outbound|80||centraldashboard.kubeflow.svc.cluster.local - -$" "$tmp/diag" && ! grep -q "127.0.0.1:52348" "$tmp/diag"'
expect "diag: now status line and server header" 'grep -qx "now     HTTP/1.1 404 Not Found | server: istio-envoy" "$tmp/diag" && grep -qx "now     body: not found" "$tmp/diag"'
expect "diag: only isvc-sklearn objects, with the header" '[[ $(grep -c "^objects" "$tmp/diag") == 3 ]] && ! grep -q sklearn-iris "$tmp/diag"'
expect "diag: the token is never printed (stdout and stderr)" '! grep -q STUB-TOKEN-265 "$tmp/diag"'
expect "diag: curl gets the host route and URL" 'grep -qx "Host: isvc-sklearn.$NS.example.com" "$tmp/curl.args" && grep -qx "http://localhost:8080/v1/models/isvc-sklearn:predict" "$tmp/curl.args" && ! grep -Eqx -- "-v|--verbose|--trace.*" "$tmp/curl.args"'
expect "diag: kubectl logs sets --tail and --since" 'grep "^-n istio-system logs " "$tmp/kubectl.args" | grep -q -- "--tail=5000 .*--since=20m\|--since=20m .*--tail=5000"'
for _ in $(seq 125); do cat "$STUB_LOG"; done >"$tmp/big.log"
STUB_LOG="$tmp/big.log" diag
expect "diag: at most 15 lines with a 500-line log" '(( $(wc -l <"$tmp/diag") <= 15 )) && [[ $(grep -c "^gw-log" "$tmp/diag") == 3 ]]'
(set -euo pipefail; STUB_FAIL=1 diag; echo returned >"$tmp/returned")
expect "diag: failing stubs under set -euo pipefail return" '[[ -f "$tmp/returned" ]] && grep -q "^::endgroup::" "$tmp/diag"'

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
