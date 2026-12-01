#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/kserve_classify.sh (#262). Run by `make rules`; needs no cluster.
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

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
