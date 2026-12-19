# shellcheck shell=bash
# The Dex login check of #265 (Advisor ruling 2), tested by tests/e2e/test_dex_login.sh.
# Source tests/e2e/lib.sh first: it has dex_state, wait_gateway_dex_jwks and dex_login_diagnostics.
# The login 401 is the status of the last hop after the login POST, not Dex's answer: upstream posts
# with allow_redirects=True (Dex, then /oauth2/callback, then / with the Dex JWT that the gateway's
# RequestAuthentication checks). Upstream documents a start-up window: istiod gives the gateway
# placeholder keys until its next JWKS refresh after Dex answers (PILOT_JWT_PUB_KEY_REFRESH_INTERVAL=1m;
# common/oauth2-proxy/components/README.md, "Jwks doesn't have key to match kid"). So the gate waits
# for Dex's kids in each gateway pod's config, and the login runs once. In the diagnostics, the 401's
# access-log path tells the hop: /oauth2/callback is oauth2-proxy, / is the gateway's JWT check.

# dex_login_401 <output>: upstream dex_login_test.py failed only with a 401 on the last hop after the login
# POST. A pure match on the saved stdout and stderr. It selects the diagnostics; nothing is retried.
# It reads the `Dex authentication test failed:` line. A `Parallel authentication session failures:`
# summary joins the sessions' errors with "; session=", so every session must match, never just one.
# /upstream-bump: the error string is upstream tests/dex_login_test.py:220 (upstream-fact: at 26.10.0) (the summary is
# at :489); check both when the tag moves.
dex_login_401() {
  local line seg re="^HTTP status code '401' for POST against: [^ ;]*/dex/auth/local/login(\\?|$)"
  line="$(grep -m 1 '^Dex authentication test failed: ' "$1")" || return 1
  line="${line#Dex authentication test failed: }"
  if [[ "$line" != 'Parallel authentication session failures: session='* ]]; then
    [[ "$line" =~ $re ]]
    return
  fi
  line="${line#Parallel authentication session failures: session=}"
  while :; do
    seg="${line%%; session=*}"            # "<n> error=<message>"
    [[ "$seg" == *' error='* && "${seg#* error=}" =~ $re ]] || return 1
    [[ "$line" == *'; session='* ]] || return 0
    line="${line#*; session=}"
  done
}

# dex_kids: the `kid` values of a JWKS document (GET /dex/keys) on stdin, one per line. Kids shorter
# than 16 characters are skipped (too short for a substring match). None on bad input.
dex_kids() {
  python3 -c '
import json, sys
try:
    keys = json.load(sys.stdin).get("keys") or []
except (ValueError, AttributeError):
    keys = []
for k in keys:
    if isinstance(k, dict) and len(str(k.get("kid") or "")) >= 16:
        print(k["kid"])
' 2>/dev/null || true
}

# dex_kid_in <config dump file> <kid...>: true when the gateway's Envoy config holds every kid.
# istiod puts the fetched JWKS inline in the jwt_authn filter (from memory: the default while
# PILOT_JWT_ENABLE_REMOTE_JWKS is unset), so a plain substring match is enough. No kid: false.
dex_kid_in() {
  local dump="$1" kid n=0
  shift
  for kid in "$@"; do
    [[ -n "$kid" ]] || continue
    grep -qF -- "$kid" "$dump" || return 1
    n=$((n + 1))
  done
  (( n > 0 ))
}

# The diagnostics selectors: raw lines, no parsing of the access-log format (#265).
# gw_denied_lines: access-log lines whose response status (after the request's protocol) is 401, 403 or 5xx.
gw_denied_lines() { grep -E 'HTTP/[0-9.]+" (401|403|5[0-9][0-9]) ' || true; }
# istiod_jwt_lines: istiod lines about JWT keys.
istiod_jwt_lines() { grep -iE 'jwks|jwt|public key' || true; }
# dex_login_lines: Dex's `login successful` and `level=ERROR` lines.
dex_login_lines() { grep -E 'msg="login successful"|level=ERROR' || true; }

# cap_lines <n>: at most <n> lines of stdin; when there are more, <n>-1 lines and `-- truncated`.
cap_lines() { awk -v n="$1" 'NR < n { print; next } NR == n { last = $0 } END { if (NR == n) print last; else if (NR > n) print "-- truncated" }'; }

# dex_login_run <out> <command...>: run the login test once, its stdout and stderr shown and saved to
# <out>. On a failure: the #265 diagnostics group when dex_login_401 matches, dex_state otherwise.
dex_login_run() {
  local - out="$1"
  shift
  set -o pipefail   # the command's exit code, not tee's; `local -` restores the caller's options
  if "$@" 2>&1 | tee "$out"; then return 0; fi
  if dex_login_401 "$out"; then
    dex_login_diagnostics
    fail "upstream Dex login: 401 on the last hop after the login POST (#265; see the diagnostics group above)"
  fi
  dex_state
  fail "upstream Dex login failed"
}
