#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2030,SC2031  # expect() evals its single-quoted checks; PATH is set per subshell on purpose
# Offline tests for the Dex login check of #265: dex_login_401, the kid detection (dex_kids, dex_kid_in,
# gateway_dex_kid_lines, wait_gateway_dex_jwks), the diagnostics selectors and dex_login_run
# (tests/e2e/lib/dex_login.sh, tests/e2e/lib.sh). Run by `make rules`; needs no cluster.
# The fixtures in tests/e2e/fixtures/dex are synthetic. The *.out files use the error strings of upstream
# upstream-fact: tests/dex_login_test.py at 26.10.0 (:220 and the "; " join at :489); parallel-mixed.out and
# parallel-cross.out are the review's repros of an over-match. The logs and config dumps are shaped like
# Istio's default access log, istiod and Dex logs, and an Envoy config_dump; no 401 run could be read.
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh   # on_exit: no raw EXIT trap in tests/e2e (#226)
# shellcheck source=tests/e2e/lib/dex_login.sh
source tests/e2e/lib/dex_login.sh
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
FIX=tests/e2e/fixtures/dex
failures=0
expect() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; failures=$((failures + 1)); fi; }

# The 401 signature (it selects the diagnostics only).
expect "401 on the login POST is the signature" 'dex_login_401 "$FIX/login-401.out"'
expect "401 in a parallel session is the signature" 'dex_login_401 "$FIX/parallel-401.out"'
sed "s/\\(session=3 error=.*\\)$/\\1; session=5 error=HTTP status code '401' for POST against: http:\\/\\/localhost:8080\\/dex\\/auth\\/local\\/login/" "$FIX/parallel-401.out" >"$tmp/two401"
expect "two parallel sessions, both the 401, is the signature" 'dex_login_401 "$tmp/two401" && grep -q "; session=5 error=" "$tmp/two401"'
expect "a timeout in one session and a 401 in another is not" '! dex_login_401 "$FIX/parallel-mixed.out"'
expect "a 401 on the approval and a 500 on the login POST is not (no match across sessions)" '! dex_login_401 "$FIX/parallel-cross.out"'
sed 's#/dex/auth/local/login?.*#/dex/auth/local/loginx#' "$FIX/login-401.out" >"$tmp/loginx"
expect "a longer path than local/login is not" '! dex_login_401 "$tmp/loginx"'
sed "s/'401'/'403'/" "$FIX/login-401.out" >"$tmp/403"
expect "403 on the login POST is not" '! dex_login_401 "$tmp/403"'
sed 's/for POST against/for GET against/' "$FIX/login-401.out" >"$tmp/get"
expect "401 on a GET is not" '! dex_login_401 "$tmp/get"'
sed 's#/dex/auth/local/login?.*#/dex/approval?req=x#' "$FIX/login-401.out" >"$tmp/approval"
expect "401 on the approval POST is not" '! dex_login_401 "$tmp/approval"'
echo "Dex authentication test failed: Expected at least 2 Dex pods (selector: app=dex) in namespace auth, found: ['dex-a']." >"$tmp/pods"
expect "too few Dex pods is not" '! dex_login_401 "$tmp/pods"'

# Kid detection.
expect "kids: two keys give two kids" '[[ $(dex_kids <"$FIX/dex-keys.json" | wc -l) == 2 ]] && dex_kids <"$FIX/dex-keys.json" | grep -qx 5f1c0e2a9b7d4c36a1e8f02b4d6c9a71e3b5d7f9'
expect "kids: an empty or bad /dex/keys gives none" '[[ -z $(echo "{\"keys\":[]}" | dex_kids) && -z $(echo "<html>503</html>" | dex_kids) && -z $(dex_kids </dev/null) ]]'
expect "kids: a kid shorter than 16 characters is skipped" '[[ -z $(echo "{\"keys\":[{\"kid\":\"abc123456789012\"}]}" | dex_kids) ]]'
mapfile -t KIDS < <(dex_kids <"$FIX/dex-keys.json")
expect "kid in: both Dex kids inline in the jwt_authn filter are present" 'dex_kid_in "$FIX/gateway-config-dump-dex.json" "${KIDS[@]}"'
expect "kid in: istiod placeholder keys are absent" '! dex_kid_in "$FIX/gateway-config-dump-placeholder.json" "${KIDS[@]}"'
sed 's/8a2d4f6b1c3e5a7092b4d6f8e0a2c4e6b8d0f2a4/rotated-away-0001/' "$FIX/gateway-config-dump-dex.json" >"$tmp/one-kid.json"
expect "kid in: one of two kids is absent" '! dex_kid_in "$tmp/one-kid.json" "${KIDS[@]}" && dex_kid_in "$tmp/one-kid.json" "${KIDS[0]}"'
expect "kid in: no kid is absent" '! dex_kid_in "$FIX/gateway-config-dump-dex.json" && ! dex_kid_in "$FIX/gateway-config-dump-dex.json" ""'

# Diagnostics selectors: raw lines.
expect "select: gateway lines with 401, 403 and 5xx in the status field only (not a 401 byte count)" '[[ $(gw_denied_lines <"$FIX/gateway-access.log" | wc -l) == 3 ]] && gw_denied_lines <"$FIX/gateway-access.log" | grep -q "\"GET / HTTP/1.1\" 401 " && ! gw_denied_lines <"$FIX/gateway-access.log" | grep -q "Envoy proxy is ready"'
expect "select: Dex login successful and level=ERROR lines" '[[ $(dex_login_lines <"$FIX/dex.log" | wc -l) == 2 ]]'
seq 200 | cap_lines 98 >"$tmp/cap200"; seq 98 | cap_lines 98 >"$tmp/cap98"
expect "cap: 200 lines give 97 and -- truncated; 98 lines pass whole" '[[ $(wc -l <"$tmp/cap200") == 98 && $(tail -n 1 "$tmp/cap200") == "-- truncated" && $(sed -n 97p "$tmp/cap200") == 97 ]] && [[ $(wc -l <"$tmp/cap98") == 98 && $(tail -n 1 "$tmp/cap98") == 98 ]]'
expect "the exec streams are bounded by timeout 30, not --request-timeout" 'grep -q "timeout 30 kubectl -n istio-system exec" tests/e2e/lib.sh && ! grep -q "exec .*--request-timeout" tests/e2e/lib.sh'
expect "select: istiod JWT and public key lines" '[[ $(istiod_jwt_lines <"$FIX/istiod.log" | wc -l) == 3 ]] && ! istiod_jwt_lines <"$FIX/istiod.log" | grep -q "Push debounce"'

# Stubs first on PATH. kubectl records its arguments: config_dump per pod from $STUB_DIR/dump-<pod>,
# logs from $STUB_LOG (60 times over). curl serves $STUB_KEYS, or nothing once while $STUB_DIR/keys-empty
# exists. sleep is a function: it records its argument and moves SECONDS on, so the 150 s deadline runs.
mkdir "$tmp/bin"
cat >"$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "$*" >>"$STUB_DIR/kubectl.args"
case "$*" in
  *"get pods -l app=istio-ingressgateway"*) printf '%s\n' pod/gw-a pod/gw-b ;;
  *"exec pod/gw-a "*) cat "$STUB_DIR/dump-gw-a" ;;
  *"exec pod/gw-b "*) cat "$STUB_DIR/dump-gw-b" ;;
  *" logs "*) for _ in $(seq 60); do cat "$STUB_LOG"; done ;;
  *) echo "stub kubectl $*" ;;
esac
STUB
printf '#!/usr/bin/env bash\nif [[ -f "$STUB_DIR/keys-empty" ]]; then rm "$STUB_DIR/keys-empty"; exit 0; fi\ncat "$STUB_KEYS"\n' >"$tmp/bin/curl"
chmod +x "$tmp/bin/kubectl" "$tmp/bin/curl"
sleep() { echo "$*" >>"$STUB_DIR/sleep.args"; SECONDS=$((SECONDS + $1)); }
export STUB_DIR="$tmp" STUB_KEYS="$FIX/dex-keys.json" STUB_LOG="$FIX/gateway-access.log"
GATEWAY_BASE=http://localhost:8080
GATEWAY_CURL=()
dumps() { cp "$FIX/gateway-config-dump-$1.json" "$tmp/dump-gw-a"; cp "$FIX/gateway-config-dump-$2.json" "$tmp/dump-gw-b"; }
# run <command...>: in a subshell (fail exits), stubs on PATH; output in $tmp/out, exit code in $tmp/rc.
run() {
  rm -f "$tmp/kubectl.args" "$tmp/sleep.args" "$tmp/calls"
  (PATH="$tmp/bin:$PATH"; "$@") >"$tmp/out" 2>&1 && echo 0 >"$tmp/rc" || echo $? >"$tmp/rc"
}
rc() { cat "$tmp/rc"; }
sleeps() { if [[ -f "$tmp/sleep.args" ]]; then wc -l <"$tmp/sleep.args"; else echo 0; fi; }

dumps dex placeholder; run gateway_dex_kid_lines "${KIDS[@]}"
expect "kid lines: two gateway pods, one absent: yes and no, false" '[[ $(rc) != 0 ]] && grep -q "^gateway gw-a has Dex kid .*: yes$" "$tmp/out" && grep -q "^gateway gw-b has Dex kid .*: no$" "$tmp/out" && grep -q "pilot-agent request GET config_dump" "$tmp/kubectl.args"'
# "waited" is real SECONDS, and the stub execs can cross a second boundary (CI job 147240194036). The
# sleep function adds 5 s, so no sleep and "waited" under 5 s together prove that nothing slept.
dumps dex dex; run wait_gateway_dex_jwks
expect "gate: present at the first poll, no sleep" '[[ $(rc) == 0 && $(sleeps) == 0 ]] && grep -q "first poll: kid present, 2 kid(s) from /dex/keys" "$tmp/out" && grep -Eq "kid present, first poll: kid present, waited [0-4]s$" "$tmp/out" && [[ $(grep -c "^gateway gw-.* yes$" "$tmp/out") == 2 ]]'
dumps placeholder placeholder; run wait_gateway_dex_jwks
# The stubs take real time too, so the deadline can come a poll or two early: up to 30 sleeps of 5 s.
expect "gate: timeout at the 150 s deadline warns, prints the group and returns 0" '[[ $(rc) == 0 ]] && (( $(sleeps) >= 25 && $(sleeps) <= 30 )) && [[ $(sort -u "$tmp/sleep.args") == 5 ]] && grep -q "first poll: kid absent, 2 kid(s)" "$tmp/out" && grep -Eq "^::warning .*still kid absent after 15[0-9]s.*#265" "$tmp/out" && grep -q "^::group::Dex login diagnostics" "$tmp/out"'
STUB_KEYS=/dev/null run wait_gateway_dex_jwks
expect "gate: an empty /dex/keys is its own state, never present" '(( $(sleeps) >= 25 )) && grep -q "first poll: no kids from /dex/keys, 0 kid(s)" "$tmp/out" && grep -Eq "still no kids from /dex/keys after 15[0-9]s" "$tmp/out"'
dumps dex dex; touch "$tmp/keys-empty"; run wait_gateway_dex_jwks
expect "gate: no kids at the first poll, then the kids, is not 'kid absent'" '[[ $(rc) == 0 && $(sleeps) == 1 ]] && grep -q "first poll: no kids from /dex/keys" "$tmp/out" && grep -Eq "kid present, first poll: no kids from /dex/keys, waited [5-9]s" "$tmp/out"'

# dex_login_run: the login runs once.
fake_login() {
  echo 1 >>"$tmp/calls"
  if [[ -n "${LOGIN_OUT:-}" ]]; then cat "$LOGIN_OUT" >&2; return 1; fi
  echo "Dex parallel authentication and GC validation passed"
}
dumps dex placeholder
run dex_login_run "$tmp/login.out" fake_login
expect "login: a pass prints no group" '[[ $(rc) == 0 ]] && ! grep -q "^::group::" "$tmp/out"'
LOGIN_OUT="$FIX/login-401.out" run dex_login_run "$tmp/login.out" fake_login
expect "login: a 401 runs once, then the group of at most 100 lines, and fails" '[[ $(rc) != 0 && $(wc -l <"$tmp/calls") == 1 ]] && sed -n "/^::group::/,/^::endgroup::/p" "$tmp/out" >"$tmp/group" && (( $(wc -l <"$tmp/group") <= 100 )) && grep -q "^::endgroup::" "$tmp/group" && grep -q "^gateway gw-b has Dex kid .*: no$" "$tmp/group" && grep -q "^dex_state at" "$tmp/group" && grep -q "FAIL: .*401 on the last hop" "$tmp/out"'
expect "login: the group keeps the oauth2-proxy section and its newest line, not truncated" 'grep -qx -- "-- oauth2-proxy, last 120s" "$tmp/group" && [[ $(tail -n 2 "$tmp/group" | head -n 1) == "$(tail -n 1 "$STUB_LOG")" ]] && ! grep -qx -- "-- truncated" "$tmp/group"'
expect "login: the group reads 120 s of the gateway, Dex and oauth2-proxy logs" 'grep -q "^-n istio-system logs -l app=istio-ingressgateway .*--since=120s" "$tmp/kubectl.args" && grep -q "^-n auth logs -l app=dex .*--since=120s" "$tmp/kubectl.args" && grep -q "^-n oauth2-proxy logs .*--since=120s" "$tmp/kubectl.args"'
expect "no retry: nothing sleeps in the login" '[[ $(sleeps) == 0 && $(wc -l <"$tmp/calls") == 1 ]]'
LOGIN_OUT="$FIX/parallel-mixed.out" run dex_login_run "$tmp/login.out" fake_login
expect "login: any other failure prints dex_state, no group" '[[ $(rc) != 0 ]] && ! grep -q "^::group::" "$tmp/out" && grep -q "^dex_state at" "$tmp/out"'

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
