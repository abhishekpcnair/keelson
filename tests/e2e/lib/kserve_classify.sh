# Classifiers for upstream kserve_test.sh stdout (#262) and race diagnostics (#265), tested by
# tests/e2e/test_kserve_classify.sh.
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

# kserve_race_diagnostics <ns> <host:port>: best effort, after a race (#265). Upstream's poll sends the
# 404 body to /dev/null, so print the gateway's access-log record of it, a fresh "now" request (status,
# server header, 200 body chars; the token is never printed) and the isvc-sklearn route objects.
# gw-log drops x-forwarded-for, user-agent, request id and the three address fields after the upstream
# cluster, so the cluster stays inside 300 chars. With --since=20m, gw-log can also hold attempt 1's
# poll 404s: compare their timestamps with the time in the group title.
kserve_race_diagnostics() {
  local ns="$1" hp="$2" host="isvc-sklearn.$1.example.com" tok reply
  local cols='KIND:.kind,NAME:.metadata.name,CREATED:.metadata.creationTimestamp,READY:.status.conditions[?(@.type=="Ready")].status,REASON:.status.conditions[?(@.type=="Ready")].reason,GATEWAYS:.spec.gateways'
  echo "::group::kserve 2b race diagnostics (#265) at $(date -u +%FT%TZ)"
  kubectl -n istio-system logs -l app=istio-ingressgateway --prefix --since=20m --tail=5000 --request-timeout=10s 2>/dev/null \
    | grep -F "\"$host\"" | grep -F '" 404 ' | tail -n 3 \
    | sed -E -e 's#^\[pod/([^/]+)/[^]]*\]#[\1]#' -e 's/ "[^"]*" "[^"]*" "[0-9a-f-]{36}"//' \
      -e 's/^(.*"[^"]*" "[^"]*" [^ ]+) [^ ]+ [^ ]+ [^ ]+ /\1 /' | cut -c 1-300 | sed 's/^/gw-log  /'
  tok="$(kubectl -n "$ns" create token default-editor --duration=10m --request-timeout=10s 2>/dev/null)"
  reply="$(curl -s -i --max-time 10 -H "Authorization: Bearer $tok" -H "Host: $host" -H 'Content-Type: application/json' \
    "http://$hp/v1/models/isvc-sklearn:predict" -d '{"instances": [[6.8, 2.8, 4.8, 1.4]]}' 2>/dev/null | tr -d '\r')"
  echo "now     $(head -n 1 <<<"$reply") | $(grep -i -m 1 '^server:' <<<"$reply")"
  echo "now     body: $(sed '1,/^$/d' <<<"$reply" | tr -d '\n' | cut -c 1-200)"
  kubectl -n "$ns" get --request-timeout=10s -o custom-columns="$cols" 2>/dev/null \
    inferenceservices.serving.kserve.io,services.serving.knative.dev,routes.serving.knative.dev,ingresses.networking.internal.knative.dev,virtualservices.networking.istio.io \
    | awk '($1 == "KIND" && !h++) || $2 ~ /^isvc-sklearn/' | head -n 8 | sed 's/^/objects /'
  echo "::endgroup::"
}
