#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2030,SC2031  # expect() evals its single-quoted checks; PATH is set per subshell on purpose
# Offline tests for the Dex login settle gate and retry (#265): dex_login_401 and dex_login_retry
# (tests/e2e/lib/dex_login.sh), wait_dex_settled (tests/e2e/lib.sh). Run by `make rules`; needs no cluster.
# The fixtures in tests/e2e/fixtures/dex are synthetic: built from the error strings of upstream
# tests/dex_login_test.py at 26.10.0. No CI log of a 401 run could be read (#265).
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

# The signature.
expect "401 on the login POST is the signature" 'dex_login_401 "$FIX/login-401.out"'
expect "401 in a parallel session is the signature" 'dex_login_401 "$FIX/parallel-401.out"'
sed "s/'401'/'403'/" "$FIX/login-401.out" >"$tmp/403"
expect "403 on the login POST is not" '! dex_login_401 "$tmp/403"'
sed 's/for POST against/for GET against/' "$FIX/login-401.out" >"$tmp/get"
expect "401 on a GET is not" '! dex_login_401 "$tmp/get"'
sed 's#/dex/auth/local/login?.*#/dex/approval?req=x#' "$FIX/login-401.out" >"$tmp/approval"
expect "401 on the approval POST is not" '! dex_login_401 "$tmp/approval"'
echo "Dex authentication test failed: Authentication credentials are probably invalid - no redirect after POST to: http://localhost:8080/dex/auth/local/login?back=&state=x" >"$tmp/nored"
expect "no redirect after the POST is not" '! dex_login_401 "$tmp/nored"'
echo "Dex authentication test failed: Expected at least 2 Dex pods (selector: app=dex) in namespace auth, found: ['dex-a']." >"$tmp/pods"
expect "too few Dex pods is not" '! dex_login_401 "$tmp/pods"'

# Stubs first on PATH: kubectl records its arguments and answers from files; sleep returns at once.
mkdir "$tmp/bin"
cat >"$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "$*" >>"$STUB_DIR/kubectl.args"
case "$*" in
  *"rollout status"*) exit "${STUB_ROLLOUT_RC:-0}" ;;
  *"get deploy/dex"*"{.spec.replicas}"*) echo 2 ;;
  *"get pods"*"{end}"*) cat "$STUB_DIR/pods" ;;
  *"get pods"*"-o name"*) printf '%s\n' pod/dex-a pod/dex-b ;;
  *" logs "*) echo "dex log line" ;;
  *) echo "stub kubectl $*" ;;
esac
STUB
printf '#!/usr/bin/env bash\n' >"$tmp/bin/sleep"
chmod +x "$tmp/bin/kubectl" "$tmp/bin/sleep"
export STUB_DIR="$tmp"
# fake_login: fails with the 401 until the call number reaches LOGIN_PASS_AT, or with LOGIN_OTHER.
fake_login() {
  local n; n=$(( $(cat "$tmp/calls" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$tmp/calls"
  if [[ -n "${LOGIN_OTHER:-}" ]]; then echo "$LOGIN_OTHER" >&2; return 1; fi
  (( n >= LOGIN_PASS_AT )) && { echo "Dex parallel authentication and GC validation passed"; return 0; }
  cat "$FIX/login-401.out" >&2; return 1
}
# run_retry <pass at>: dex_login_retry in a subshell (fail exits); output in $tmp/out, exit code in $tmp/rc.
run_retry() {
  rm -f "$tmp/calls" "$tmp/kubectl.args"
  (PATH="$tmp/bin:$PATH" LOGIN_PASS_AT="$1"; dex_login_retry "$tmp/login.out" fake_login) >"$tmp/out" 2>&1 && echo 0 >"$tmp/rc" || echo $? >"$tmp/rc"
}
warnings() { grep -c '^::warning .*#265' "$tmp/out" || true; }

run_retry 1
expect "retry: a pass at once has no warning, one dex_state" '[[ $(cat "$tmp/rc") == 0 && $(warnings) == 0 && $(grep -c "^dex_state at" "$tmp/out") == 1 ]]'
run_retry 2
expect "retry: a pass on attempt 2 passes and keeps its warning" '[[ $(cat "$tmp/rc") == 0 && $(cat "$tmp/calls") == 2 && $(warnings) == 1 ]]'
expect "retry: the warning is followed by dex_state and 40 log lines of each Dex pod" 'grep -A1 "^::warning" "$tmp/out" | grep -q "^dex_state at" && grep -q "logs pod/dex-a --tail=40" "$tmp/kubectl.args" && grep -q "logs pod/dex-b --tail=40" "$tmp/kubectl.args"'
run_retry 9
expect "retry: three 401s fail after 3 attempts, 2 warnings" '[[ $(cat "$tmp/rc") != 0 && $(cat "$tmp/calls") == 3 && $(warnings) == 2 ]] && grep -q "FAIL: .*401 .*3 attempts" "$tmp/out"'
LOGIN_OTHER="Dex authentication test failed: HTTP status code '500' for GET against oauth2/start" run_retry 9
expect "retry: any other failure fails at once, no warning" '[[ $(cat "$tmp/rc") != 0 && $(cat "$tmp/calls") == 1 && $(warnings) == 0 ]]'

# wait_dex_settled: a subshell each (fail exits). DEX_SETTLE_TIMEOUT=0: one poll only.
settle() { (PATH="$tmp/bin:$PATH" DEX_SETTLE_TIMEOUT=0; wait_dex_settled) >"$tmp/out" 2>&1 && echo 0 >"$tmp/rc" || echo $? >"$tmp/rc"; }
printf '%s\n' dex-a= dex-b= >"$tmp/pods"; settle
expect "settle: 2 pods of 2, none terminating, passes" '[[ $(cat "$tmp/rc") == 0 ]]'
printf '%s\n' dex-a= dex-b= dex-old=2026-12-07T14:14:40Z >"$tmp/pods"; settle
expect "settle: a terminating pod fails, with dex_state" '[[ $(cat "$tmp/rc") != 0 ]] && grep -q "^dex_state at" "$tmp/out"'
printf '%s\n' dex-a= >"$tmp/pods"; settle
expect "settle: 1 pod of 2 fails" '[[ $(cat "$tmp/rc") != 0 ]]'
printf '%s\n' dex-a= dex-b= >"$tmp/pods"; STUB_ROLLOUT_RC=1 settle
expect "settle: a rollout that does not finish fails, with dex_state" '[[ $(cat "$tmp/rc") != 0 ]] && grep -q "^dex_state at" "$tmp/out" && grep -q "rollout status deploy/dex --timeout=120s" "$tmp/kubectl.args"'

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
