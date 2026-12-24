#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/kserve_classify.sh (#262, #265). Run by `make rules`; needs no cluster.
# race-gateway-synthetic.log is synthetic (Istio's default access-log format): no raced run has printed one yet.
# Its addresses are illustrative; port-forwarded requests come from 127.0.0.1 inside the gateway pod.
# controller-start-synthetic.log is synthetic too: KServe v0.21.0's start lines in zap's JSON format.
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

# Knative watch check (#265): the exact line from controller.go, SetupWithManager (KServe v0.21.0).
CTRL=tests/e2e/fixtures/kserve/controller-start-synthetic.log
KSVC_LINE='{"level":"info","logger":"v1beta1Controllers.InferenceService","msg":"The InferenceService controller won'"'"'t watch serving.knative.dev/v1/Service resources because the CRD is not available."}'
{ cat "$CTRL"; echo "$KSVC_LINE"; } >"$tmp/ctrl-ksvc"
: >"$tmp/ctrl-empty"
sed 's#keda.sh/v1/ScaledObject#networking.istio.io/v1beta1/VirtualService#' "$CTRL" >"$tmp/ctrl-vs"
check "watch: the Knative Service line is found" kserve_knative_watch_missing yes "$tmp/ctrl-ksvc"
check "watch: only the KEDA and OpenTelemetry lines are normal" kserve_knative_watch_missing no "$CTRL"
check "watch: an empty log has no line" kserve_knative_watch_missing no "$tmp/ctrl-empty"
check "watch: the VirtualService line is not the Knative one" kserve_knative_watch_missing no "$tmp/ctrl-vs"

# Verdicts and diagnostics: kubectl stub only. Pod rows are name|deletionTimestamp|startedAt|restartCount.
# A pod named m-* logs the Knative Service line; any other pod logs $STUB_LOG.
cat >"$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "$*" >>"$STUB_DIR/kubectl.args"
[[ -n "${STUB_FAIL:-}" ]] && { echo "stub kubectl error" >&2; exit 1; }
case "$*" in
  *"get crd"*) echo 2026-12-07T23:31:20Z ;;
  *"-l control-plane=kserve-controller-manager"*) printf '%s\n' "${STUB_PODS-new-1||2026-12-07T23:31:00Z|0}" ;;
  *" logs pod/m-"*) cat "$STUB_DIR/big-ctrl" ;;
  *" logs "*) [[ -z "${STUB_NOLOG:-}" ]] || exit 1; cat "$STUB_LOG" ;;
  *) for i in $(seq 40); do echo "line $i"; done ;;
esac
STUB
printf '%s\n' '#!/usr/bin/env bash' 'echo "timeout $*" >>"$STUB_DIR/timeout.args"; shift; exec "$@"' >"$tmp/bin/timeout"
chmod +x "$tmp/bin/timeout"
verdicts() { PATH="$tmp/bin:$PATH" kserve_watch_verdicts "$tmp/w" >"$tmp/v" 2>&1; }
mkdir "$tmp/w"
for _ in $(seq 40); do cat "$tmp/ctrl-ksvc"; echo '{"msg":"Reconciling isvc-sklearn: Knative Serving is not available"}'; done >"$tmp/big-ctrl"
STUB_LOG="$tmp/ctrl-ksvc" STUB_PODS=$'new-1||2026-12-07T23:31:00Z|0\nold-1|2026-12-07T23:40:00Z|2026-12-07T23:30:00Z|1' verdicts
expect "verdicts: missing with the matched line, Terminating pod skipped" '[[ $(head -n 1 "$tmp/v") == "new-1 missing (manager started 2026-12-07T23:31:00Z, restarts 0; CRD services.serving.knative.dev Established 2026-12-07T23:31:20Z)" ]] && [[ $(sed -n 2p "$tmp/v") == "new-1 line: $KSVC_LINE" ]] && [[ $(wc -l <"$tmp/v") == 2 ]]'
expect "verdicts: the log is kept in the dir" 'grep -qF "$KSVC_LINE" "$tmp/w/new-1.log"'
STUB_LOG="$CTRL" verdicts
expect "verdicts: no line is ok" '[[ $(cat "$tmp/v") == "new-1 ok ("* ]] && [[ $(wc -l <"$tmp/v") == 1 ]] && kserve_verdicts_ok "$(cat "$tmp/v")"'
STUB_LOG="$CTRL" STUB_PODS=$'new-1||t|0\nm-2||t|0' verdicts
expect "verdicts: one pod ok and one missing is not ok" 'grep -q "^new-1 ok " "$tmp/v" && grep -q "^m-2 missing " "$tmp/v" && ! kserve_verdicts_ok "$(cat "$tmp/v")"'
expect "verdicts: a log that can't be read fails" '! STUB_LOG="$CTRL" STUB_NOLOG=1 verdicts'
expect "verdicts: no running pod fails" '! STUB_LOG="$CTRL" STUB_PODS="" verdicts'
expect "verdicts: kubectl logs runs under timeout 40 with --request-timeout" 'grep -qx "timeout 40 kubectl -n kserve logs pod/new-1 -c manager --request-timeout=30s" "$tmp/timeout.args"'

# The decision on a missing line: E2E_INSTALL unset, root-app (or anything else) fails, helm restarts.
expect "action: E2E_INSTALL unset fails" '[[ $(kserve_watch_action "") == fail-unset ]]'
expect "action: root-app fails" '[[ $(kserve_watch_action root-app) == fail-root-app ]]'
expect "action: helm restarts once" '[[ $(kserve_watch_action helm) == restart ]]'

idiag() { PATH="$tmp/bin:$PATH" kserve_isvc_diagnostics "$NS" "$tmp/w" >"$tmp/idiag" 2>&1 || true; }
STUB_PODS="$(for i in $(seq 6); do echo "m-$i||t|0"; done)" idiag
expect "idiag: 6 pods, every section full, at most 80 lines" '(( $(wc -l <"$tmp/idiag") <= 80 )) && grep -q "^verdict  m-1 missing" "$tmp/idiag" && [[ $(grep -c "^event" "$tmp/idiag") == 20 ]] && grep -q "^knative" "$tmp/idiag"'
expect "idiag: the won't-watch lines (each once) are not pushed out by reconcile lines" '[[ $(grep -c "^ctrl-log .*won.t watch" "$tmp/idiag") == 3 ]] && grep -q "^ctrl-log .*won.t watch serving" "$tmp/idiag" && [[ $(grep -c "^ctrl-log .*Reconciling isvc-sklearn" "$tmp/idiag") == 24 ]]'
(set -euo pipefail; STUB_FAIL=1 idiag; echo returned >"$tmp/returned2")
expect "idiag: failing stubs under set -euo pipefail return" '[[ -f "$tmp/returned2" ]] && grep -q "^verdict  no running pod" "$tmp/idiag" && grep -q "^::endgroup::" "$tmp/idiag"'

# clg_jwt_on (#172): a stub kubectl prints the object name, nothing, or fails.
printf '%s\n' '#!/usr/bin/env bash' 'echo "$*" >"$STUB_DIR/clg.args"' '[[ -n "${STUB_FAIL:-}" ]] && exit 1' \
  '[[ -n "${STUB_RA:-}" ]] && echo requestauthentication.security.istio.io/cluster-local-gateway-jwt; exit 0' >"$tmp/bin/kubectl"
clg() { local rc=0; PATH="$tmp/bin:$PATH" clg_jwt_on || rc=$?; echo "$rc"; }
expect "clg_jwt_on: the RequestAuthentication exists" '[[ $(STUB_RA=1 clg) == 0 ]] && grep -q "istio-system get requestauthentications.security.istio.io cluster-local-gateway-jwt" "$tmp/clg.args"'
expect "clg_jwt_on: no RequestAuthentication is off" '[[ $(clg) == 1 ]]'
expect "clg_jwt_on: a kubectl error is neither" '[[ $(STUB_FAIL=1 STUB_RA=1 clg) == 2 ]]'

# Host route after an accepted 404 or 503 in test 2b (#265): STUB_REPLIES has one "<code> <body>" per request (the last one repeats).
printf '%s\n' '#!/usr/bin/env bash' 'echo "kubectl $*" >>"$STUB_DIR/calls"' 'case "$*" in *"create token"*) echo STUB-TOKEN-265 ;; delete*) echo deleted; exit 7 ;; esac' >"$tmp/bin/kubectl"
cat >"$tmp/bin/curl" <<'STUB'
#!/usr/bin/env bash
[[ "$*" != *" -i "* ]] || { printf 'HTTP/1.1 404 Not Found\r\n\r\nCannot GET /v1'; exit 0; }   # the diagnostics request
echo "curl $*" >>"$STUB_DIR/calls"
n=$(grep -c '^curl ' "$STUB_DIR/calls"); total=$(wc -l <<<"$STUB_REPLIES")
r="$(sed -n "$((n < total ? n : total))p" <<<"$STUB_REPLIES")"
printf '%s\n%s' "${r#* }" "${r%% *}"
STUB
printf '#!/bin/sh\n' >"$tmp/bin/sleep"; chmod +x "$tmp/bin/sleep"
PRED='200 {"predictions":[1,1]}' NOTFOUND='404 <pre>Cannot GET /v1</pre>'
# route <2b code> <replies> [2b body]: probe with a fake clock (sleep moves SECONDS), then the verdict in $tmp/verdict and $vrc.
route() {
  echo "Test 2b host-based (with token): HTTP $1 | ${3-${PRED#* }}" >"$tmp/2b"; : >"$tmp/calls"
  (sleep() { SECONDS=$((SECONDS + $1)); }; PATH="$tmp/bin:$PATH" STUB_REPLIES="$2" kserve_host_route_probe "$tmp/2b" "$NS" localhost:8080) >"$tmp/route" 2>&1
  # shellcheck disable=SC2034  # used in the expect strings
  if kserve_host_route_verdict "$tmp/2b" "$tmp/route" >"$tmp/verdict"; then vrc=0; else vrc=1; fi
}
route 200 "$NOTFOUND"
expect "route: 200 in test 2b asks nothing more" '[[ $vrc == 0 && ! -s "$tmp/calls" && ! -s "$tmp/route" ]] && grep -qx "HTTP 200 with a prediction in test 2b" "$tmp/verdict"'
route 200 "$PRED" '<html>'
expect "route: 200 without a prediction in test 2b fails" '[[ $vrc == 1 && ! -s "$tmp/verdict" ]]'
route 404 "$NOTFOUND"$'\n'"$NOTFOUND"$'\n'"$PRED"
expect "route: 404 then 200 passes and prints the time" '[[ $vrc == 0 ]] && grep -Eqx "HTTP 200 with a prediction [45]s after test 2b got HTTP 404" "$tmp/verdict"'
expect "route: same host and URL, bounded calls, no token printed" 'grep "^curl " "$tmp/calls" | grep -F -- "--max-time 10" | grep -F "Host: isvc-sklearn.$NS.example.com" | grep -Fq "http://localhost:8080/v1/models/isvc-sklearn:predict" && grep "create token default-editor" "$tmp/calls" | grep -q -- --request-timeout=10s && ! grep -q STUB-TOKEN "$tmp/route"'
route 503 "$PRED"
expect "route: 503 then 200 passes" '[[ $vrc == 0 ]] && grep -q "after test 2b got HTTP 503$" "$tmp/verdict"'
route 404 "$NOTFOUND"
expect "route: 404 until the deadline fails, with the last status and the diagnostics" '[[ $vrc == 1 ]] && grep -q "^host-route down: .* 60s .*(last: HTTP 404)$" "$tmp/route" && grep -q "^now     body: Cannot GET" "$tmp/route" && (( $(grep -c "^curl " "$tmp/calls") <= 31 ))'
route 404 '200 <html>login</html>'
expect "route: 200 without a prediction fails" '[[ $vrc == 1 ]] && grep -q "(last: HTTP 200 without a prediction)$" "$tmp/route"'
expect "route: no probe output fails" '! kserve_host_route_verdict "$tmp/2b" "$tmp/no-such-file"'
# The kubectl that upstream's script gets: the probe runs before the delete, and only there.
ln -s "$PWD/tests/e2e/lib/kserve_kubectl.sh" "$tmp/shim-kubectl"   # through a symlink, as kserve.sh does
shim() { : >"$tmp/calls"; rc=0; PATH="$tmp/bin:$PATH" STUB_REPLIES="$PRED" KSERVE_SHIM_KUBECTL="$tmp/bin/kubectl" KSERVE_SHIM_NS="$NS" KSERVE_SHIM_STDOUT="$tmp/2b" \
  KSERVE_SHIM_ROUTE="$tmp/route" "$tmp/shim-kubectl" "$@" >"$tmp/shim.out" 2>&1 || rc=$?; }
rm "$tmp/route"
echo "Test 2b host-based (with token): HTTP 404 | x" >"$tmp/2b"   # the probe would run if the wrapper matched
for name in sklearn-iris isvc-sklearn-raw; do
  shim delete inferenceservice "$name" -n "$NS"
  expect "shim: delete $name goes straight to kubectl" '[[ $rc == 7 && ! -e "$tmp/route" && $(wc -l <"$tmp/calls") == 1 ]]'
done
shim delete inferenceservice isvc-sklearn -n "$NS"
expect "shim: probe, then the delete with its own output and exit code" '[[ $rc == 7 && $(cat "$tmp/shim.out") == deleted ]] && grep -q "^host-route up: " "$tmp/route" && [[ $(tail -n 1 "$tmp/calls") == "kubectl delete inferenceservice isvc-sklearn -n $NS" ]]'

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
