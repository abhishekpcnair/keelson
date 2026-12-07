# shellcheck shell=bash
# The Dex login retry for the 401 flake (#265), tested by tests/e2e/test_dex_login.sh.
# Source tests/e2e/lib.sh first (log, fail, dex_state, dex_pod_logs).

# dex_login_401 <output>: upstream dex_login_test.py failed with Dex's 401 on the local-password POST.
# The one failure that is retried. A pure match on the saved stdout and stderr.
dex_login_401() {
  grep -Eq "HTTP status code '401' for POST against: .*/dex/auth/local/login" "$1"
}

# dex_login_retry <out> <command...>: run the login test, its stdout and stderr shown and saved to <out>.
# dex_state before each attempt. Retried only on dex_login_401: 3 attempts in total, 20 s apart. Before
# each retry: a ::warning:: naming #265, dex_state, and the last 40 log lines of each Dex pod. A pass on
# a retry keeps its warning, so the flake stays visible (as #139 in dashboard.py). Any other failure fails at once.
dex_login_retry() {
  local - out="$1" attempt
  shift
  set -o pipefail   # the command's exit code, not tee's; `local -` restores the caller's options
  for attempt in 1 2 3; do
    dex_state
    if "$@" 2>&1 | tee "$out"; then return 0; fi
    dex_login_401 "$out" || fail "upstream Dex login failed (not the #265 401 on the login POST, so no retry)"
    (( attempt < 3 )) || fail "Dex answered 401 to the login POST on all 3 attempts (#265)"
    echo "::warning title=Dex login 401 on attempt $attempt of 3 (#265)::Dex rejected the login POST; retrying in 20s. See #265."
    dex_state
    dex_pod_logs
    sleep 20
  done
}
