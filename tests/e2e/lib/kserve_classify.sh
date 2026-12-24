# shellcheck shell=bash
# Classifiers for upstream kserve_test.sh stdout (#262), race and controller diagnostics (#265), tested by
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

# clg_jwt_on: the JWT check at cluster-local-gateway is installed (#172, auth.clusterLocalGateway.requireJwt):
# RequestAuthentication istio-system/cluster-local-gateway-jwt exists. Returns 0 (on), 1 (off) or 2 (kubectl
# failed: neither, so a caller can fail instead of falling back to the test 5 acceptance).
clg_jwt_on() {
  local out
  out="$(kubectl -n istio-system get requestauthentications.security.istio.io cluster-local-gateway-jwt \
    --ignore-not-found -o name --request-timeout=10s 2>/dev/null)" || return 2
  [[ -n "$out" ]]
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

# kserve_code_2b <stdout>: the HTTP code of upstream's test 2b with a token (empty when it did not run).
kserve_code_2b() { sed -nE 's/^Test 2b host-based \(with token\): HTTP ([0-9]+) .*/\1/p' "$1" | head -n 1; }

KSERVE_PREDICTION='"predictions": *\[ *[0-9]'   # a prediction in a reply body

# kserve_host_route_probe <stdout> <ns> <host:port>: upstream accepts 404 and 503 in test 2b. After one of
# them, send the same request for up to 60s (#265). Prints one "host-route up: " line on a 200 with a
# prediction, else "host-route down: " and the race diagnostics. Needs a live isvc-sklearn: see kserve_kubectl.sh.
kserve_host_route_probe() {
  local ns="$2" hp="$3" code tok="" reply last t0=$SECONDS
  code="$(kserve_code_2b "$1")"
  [[ "$code" == 404 || "$code" == 503 ]] || return 0
  while :; do
    [[ -n "$tok" ]] || tok="$(kubectl -n "$ns" create token default-editor --duration=10m --request-timeout=10s 2>/dev/null)" || true
    reply="$(curl -s --max-time 10 -w '\n%{http_code}' -H "Authorization: Bearer $tok" -H "Host: isvc-sklearn.$ns.example.com" \
      -H 'Content-Type: application/json' "http://$hp/v1/models/isvc-sklearn:predict" \
      -d '{"instances": [[6.8, 2.8, 4.8, 1.4], [6.0, 3.4, 4.5, 1.6]]}' 2>/dev/null)" || true
    last="HTTP ${reply##*$'\n'}"
    if [[ "$last" == "HTTP 200" ]]; then
      if grep -Eq "$KSERVE_PREDICTION" <<<"$reply"; then
        echo "host-route up: HTTP 200 with a prediction $((SECONDS - t0))s after test 2b got HTTP $code"
        return 0
      fi
      last+=" without a prediction"
    fi
    [[ -n "$tok" ]] || last+=", no token from kubectl"
    (( SECONDS - t0 < 60 )) || break
    sleep 2
  done
  echo "host-route down: test 2b got HTTP $code, and the same request got no prediction for 60s after it (last: $last)"
  kserve_race_diagnostics "$ns" "$hp" || true
}

# kserve_host_route_verdict <stdout> <probe output>: prints what was shown for the host route with a token.
# Returns 1 when neither test 2b nor the probe got a 200 with a prediction; a missing probe output is not a pass.
kserve_host_route_verdict() {
  if [[ "$(kserve_code_2b "$1")" == 200 ]]; then
    grep -Eq "^Test 2b host-based \(with token\): HTTP 200 .*$KSERVE_PREDICTION" "$1" || return 1
    echo "HTTP 200 with a prediction in test 2b"; return 0
  fi
  sed -n 's/^host-route up: //p' "$2" 2>/dev/null | grep -m 1 .
}

# The kserve-controller logs this once at start when discovery finds no Knative Service CRD
# (pkg/controller/v1beta1/inferenceservice/controller.go, SetupWithManager, KServe v0.21.0). KServe
# caches that "not found" for the life of the process (pkg/utils/utils.go, GetAvailableResourcesForApi)
# and rejects every Knative-mode InferenceService with the event ServerlessModeRejected (#265).
KSERVE_NO_KSVC_WATCH="won't watch serving.knative.dev/v1/Service"

# kserve_knative_watch_missing <log>: the manager log has that line. The KEDA, OpenTelemetry and other
# "won't watch" lines are normal and do not match.
kserve_knative_watch_missing() { grep -qF "$KSERVE_NO_KSVC_WATCH" "$1"; }

# kserve_watch_verdicts <dir>: one line per running, not Terminating, kserve-controller pod:
# "<pod> missing|ok (...)", with the manager's startedAt and restartCount and the CRD's Established
# time as a cross-check only (a pod's startTime is before its image pull). A missing pod also gets
# "<pod> line: <the matched log line>". Saves each manager log in <dir>. Returns 1 when there is no
# such pod or a log can't be read: that is not a pass.
kserve_watch_verdicts() {
  local dir="$1" est pods p del started restarts v n=0
  local m='.status.containerStatuses[?(@.name=="manager")]'
  est="$(kubectl get crd services.serving.knative.dev --request-timeout=10s \
    -o jsonpath='{.status.conditions[?(@.type=="Established")].lastTransitionTime}' 2>/dev/null)" || est=""
  pods="$(kubectl -n kserve get pods -l control-plane=kserve-controller-manager --field-selector=status.phase=Running \
    --request-timeout=10s -o jsonpath="{range .items[*]}{.metadata.name}|{.metadata.deletionTimestamp}|{$m.state.running.startedAt}|{$m.restartCount}{\"\n\"}{end}")" \
    || return 1
  while IFS='|' read -r p del started restarts; do
    [[ -n "$p" && -z "$del" ]] || continue
    timeout 40 kubectl -n kserve logs "pod/$p" -c manager --request-timeout=30s >"$dir/$p.log" 2>/dev/null || return 1
    v=ok; kserve_knative_watch_missing "$dir/$p.log" && v=missing
    echo "$p $v (manager started ${started:-?}, restarts ${restarts:-?}; CRD services.serving.knative.dev Established ${est:-none})"
    [[ "$v" == ok ]] || echo "$p line: $(grep -F -m1 "$KSERVE_NO_KSVC_WATCH" "$dir/$p.log" | cut -c 1-300)"
    n=$((n + 1))
  done <<<"$pods"
  (( n > 0 ))
}

# kserve_verdicts_ok <verdicts>: no pod in kserve_watch_verdicts' output is "missing".
kserve_verdicts_ok() { ! grep -q '^[^ ]* missing ' <<<"$1"; }

# kserve_watch_action <E2E_INSTALL>: what to do when a pod is missing the watch. Unset: fail-unset.
# helm (no wave order): restart, once. root-app or anything else (the waves should prevent it): fail-root-app.
kserve_watch_action() {
  case "$1" in
    "") echo fail-unset ;;
    helm) echo restart ;;
    *) echo fail-root-app ;;
  esac
}

# kserve_isvc_diagnostics <ns> <dir>: best effort, at most 80 lines, when upstream's test failed (#265).
kserve_isvc_diagnostics() {
  local ns="$1" dir="$2/diag"
  echo "::group::kserve InferenceService diagnostics (#265) at $(date -u +%FT%TZ)"
  mkdir -p "$dir" 2>/dev/null && rm -f "$dir"/*.log
  { kserve_watch_verdicts "$dir" || echo "no running pod, or a manager log could not be read"; } 2>&1 | head -n 6 | sed 's/^/verdict  /'
  # Every "won't watch" line first, once each (stop condition 4 needs them), then the newest others.
  cat "$dir"/*.log 2>/dev/null | grep -F "won't watch" | awk '!seen[$0]++' | head -n 6 | cut -c 1-300 | sed 's/^/ctrl-log /'
  cat "$dir"/*.log 2>/dev/null | grep -E 'not available|isvc-sklearn' | grep -vF "won't watch" | tail -n 24 | cut -c 1-300 | sed 's/^/ctrl-log /'
  kubectl -n "$ns" get events --no-headers --sort-by=.lastTimestamp --request-timeout=10s 2>&1 | tail -n 20 | cut -c 1-250 | sed 's/^/event    /'
  kubectl -n "$ns" get inferenceservices.serving.kserve.io,services.serving.knative.dev,revisions.serving.knative.dev,pods \
    --request-timeout=10s 2>&1 | head -n 12 | cut -c 1-250 | sed 's/^/objects  /'
  kubectl -n knative-serving get pods -o wide --request-timeout=10s 2>&1 | head -n 10 | cut -c 1-250 | sed 's/^/knative  /'
  echo "::endgroup::"
}
