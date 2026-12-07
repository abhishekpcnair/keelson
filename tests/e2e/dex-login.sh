#!/usr/bin/env bash
# Full Dex login through oauth2-proxy, using upstream's own test at the pinned tag
# (tests/dex_login_test.py), run unchanged from .cache/upstream/<tag>/ (wrap, don't copy).
# It needs something serving "/" behind the gateway, so it is the dashboard module's
# smokeTest (#7), not core's. Run auth-redirect.sh first: upstream's test passes
# without logging in when "/" doesn't redirect.
# Before the login it waits for the Dex rollout, then for the gateway's config to hold a Dex key id
# (#265). The login runs once. On a 401 on the last hop after the login POST it prints a diagnostics
# group (tests/e2e/lib/dex_login.sh).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
# shellcheck source=tests/e2e/lib/dex_login.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/dex_login.sh"

test_py="$(upstream_dir)/tests/dex_login_test.py"
[[ -f "$test_py" ]] || fail "$test_py not found; upstream may have moved it (check during /upstream-bump)"
[[ "$GATEWAY_PORT" == 8080 ]] || fail "upstream's dex_login_test.py hard-codes localhost:8080; unset GATEWAY_PORT"

wait_dex_settled   # before the skip below, so the tls scope gets it too
gateway_values
if (( ! GATEWAY_LOCALHOST )); then
  # Upstream's test hard-codes http://localhost:8080. With `domain` set the Gateway serves only that
  # domain, so localhost gets no route (#230). dashboard.py does the same Dex login at $GATEWAY_BASE.
  log "dex-login: skipped, the Gateway serves only $GATEWAY_BASE and upstream's test calls http://localhost:8080 (#230)"
  exit 0
fi
port_forward_gateway
wait_gateway_dex_jwks
dex_state
log "Running upstream $test_py"
dex_login_run "$E2E_CACHE/dex-login.out" py "$test_py"
log "dex-login: OK"
