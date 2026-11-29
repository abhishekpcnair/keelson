#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#145). Not run on its own.
#
# rollout_or_diagnose <namespace> <kind/name> <timeout>
#   Runs `kubectl rollout status`. If it fails, it prints `describe pod` for the workload's pods
#   and the last 50 events, writes them to $KIND_UP_DIAG, and returns the rollout's exit code.
#
# Needs: a k() function that runs kubectl against the right context (kind-up.sh defines it),
# and KIND_UP_DIAG, the diagnostics directory (.cache/e2e/diagnostics/kind-up in kind-up.sh).

rollout_or_diagnose() {
  local ns="$1" res="$2" timeout="$3" rc=0
  k -n "$ns" rollout status "$res" --timeout="$timeout" || rc=$?
  if (( rc == 0 )); then return 0; fi

  local name="${res#*/}" selector=""
  # Use the workload's own selector. Fall back to the name label if it can't be read.
  selector="$(k --request-timeout=20s -n "$ns" get "$res" \
    -o go-template='{{range $k, $v := .spec.selector.matchLabels}}{{$k}}={{$v}},{{end}}' 2>/dev/null || true)"
  selector="${selector%,}"
  [[ -n "$selector" ]] || selector="app.kubernetes.io/name=$name"

  mkdir -p "$KIND_UP_DIAG"
  local pods="$KIND_UP_DIAG/describe-pod-$name.txt" events="$KIND_UP_DIAG/events.txt"
  printf 'error: rollout of %s in namespace %s failed (exit %s). Diagnostics follow and are in %s\n' \
    "$res" "$ns" "$rc" "$KIND_UP_DIAG" >&2
  {
    printf '$ kubectl -n %s describe pod -l %s\n' "$ns" "$selector"
    k --request-timeout=20s -n "$ns" describe pod -l "$selector" 2>&1 || true
  } >"$pods"
  {
    printf '$ kubectl get events -A --sort-by=.lastTimestamp | tail -n 50\n'
    # Capture first, so tail can't SIGPIPE kubectl under pipefail.
    local all
    all="$(k --request-timeout=20s get events -A --sort-by=.lastTimestamp 2>&1 || true)"
    tail -n 50 <<<"$all"
  } >"$events"
  cat "$pods" "$events" >&2
  return "$rc"
}
