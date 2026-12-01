# Classifiers for upstream kserve_test.sh stdout (#262), tested by tests/e2e/test_kserve_classify.sh.
# Whole stdout lines only (stderr has `set -x` echoes). `^FAIL` also catches pytest `FAILED`: keep it exact.

# kserve_test5_on_base <stdout>: the one failure accepted on base. Test 5 forwards
# svc/cluster-local-gateway 8081:80, a Gateway port with no routes, so both requests get 404 and the
# test checks nothing about auth. Tests 3 and 4 printed; tests 6 and 7 did not start.
kserve_test5_on_base() {
  local out="$1"
  [[ "$(grep -E '^FAIL' "$out" || true)" == 'FAIL: Cluster-local-gateway unauthenticated access should return 403, got 404' ]] \
    && grep -q '^Test 3 KServe UI (unauthorized): HTTP ' "$out" \
    && grep -q '^Test 4 Knative Service (invalid token): HTTP ' "$out" \
    && grep -Eq '^Test 5 cluster-local \(with token\): HTTP 404 \| ?$' "$out" \
    && grep -Eq '^Test 5 cluster-local \(no token\): HTTP 404 \| ?$' "$out" \
    && ! grep -Eq '^Test [67]' "$out"
}

# kserve_propagation_race <stdout>: upstream's policy poll stopped on a 404 (no host route yet), and
# test 2b then got 403 because the AuthorizationPolicy was not yet in force.
kserve_propagation_race() {
  local out="$1"
  [[ "$(grep -E '^FAIL' "$out" || true)" == 'FAIL: Host-based: Expected 200/404/503 with token, got 403' ]] \
    && grep -Eq '^AuthorizationPolicy propagated after [0-9]+ seconds \(HTTP 404\)$' "$out"
}
