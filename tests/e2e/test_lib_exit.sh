#!/usr/bin/env bash
# Offline tests for on_exit in tests/e2e/lib.sh (#226). Run by `make rules`; needs no cluster.
# A script that registers two cleanups and fails after the second must run both and exit non-zero.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
failures=0

# run_case <name> <want rc> <want output> <script body>: run the body after sourcing lib.sh.
run_case() {
  local name="$1" want_rc="$2" want_out="$3" body="$4" rc=0 out
  printf 'set -euo pipefail\nsource %q\n%s\n' "$here/lib.sh" "$body" >"$tmp/case.sh"
  out="$(bash "$tmp/case.sh" 2>/dev/null)" || rc=$?
  out="$(printf '%s' "$out" | tr '\n' ' ')"
  if [[ "$rc" == "$want_rc" && "$out" == "$want_out" ]]; then
    echo "ok   $name"
  else
    echo "FAIL $name: rc=$rc (want $want_rc), output '$out' (want '$want_out')"
    failures=$((failures + 1))
  fi
}

run_case "two cleanups, then fail: both run, rc 1" 1 "second rc=1 first rc=1" '
on_exit '\''echo "first rc=$E2E_EXIT_RC"'\''
on_exit '\''echo "second rc=$E2E_EXIT_RC"'\''
fail "after the second cleanup"'

run_case "a function cleanup, then a set -e failure: rc kept" 3 "pf cleanup rc=3" '
cleanup() { echo "cleanup rc=$E2E_EXIT_RC"; }
on_exit cleanup
on_exit '\''echo pf'\''
(exit 3)'

run_case "a failing cleanup doesn't stop the others or change rc" 2 "after first" '
on_exit '\''echo first'\''
on_exit '\''false'\''
on_exit '\''echo after'\''
exit 2'

run_case "success: rc 0 kept although a cleanup fails" 0 "rc=0" '
on_exit '\''echo "rc=$E2E_EXIT_RC"; false'\''
true'

# No raw EXIT trap next to on_exit in the e2e scripts: a raw trap and on_exit replace each other.
# Catches `foo; trap x EXIT`, `trap x 0` and `trap -- x EXIT`. `trap - EXIT` (clear before exec) is fine.
raw="$(grep -nE '(^|[;&|[:space:]])trap[[:space:]]+(--[[:space:]]+)?[^-[:space:]].*[[:space:]](EXIT|0)([[:space:]]|$)' "$here"/*.sh "$here"/lib/*.sh \
  | grep -v "^$here/test_lib_exit.sh:" || true)"
if [[ -z "$raw" ]]; then
  echo "ok   no raw 'trap ... EXIT' in tests/e2e scripts"
else
  echo "FAIL raw 'trap ... EXIT' in tests/e2e scripts; use on_exit (lib.sh):"
  echo "$raw"
  failures=$((failures + 1))
fi

(( failures == 0 )) || { echo "test_lib_exit.sh: $failures failed"; exit 1; }
echo "test_lib_exit.sh: all passed"
