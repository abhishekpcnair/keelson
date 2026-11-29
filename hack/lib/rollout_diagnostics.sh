#!/usr/bin/env bash
# Sourced by hack/kind-up.sh (#145). Not run on its own.
#
# rollout_or_diagnose <namespace> <kind/name> <timeout>
#   Runs `kubectl rollout status`. If it fails, it prints `describe` for the workload and its pods,
#   the namespace's events and the last 50 events of the cluster, writes them to $KIND_UP_DIAG,
#   and returns the rollout's exit code.
#   If $KIND_UP_DIAG can't be written, it writes to a temporary directory instead. If that fails
#   too, it only prints. It never fails for its own reasons: it always returns the rollout's code.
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

  # Collect everything first, so a directory we can't write never loses the output.
  local pods events nsevents all
  pods="$(
    printf '$ kubectl -n %s describe %s\n' "$ns" "$res"
    k --request-timeout=20s -n "$ns" describe "$res" 2>&1 || true
    printf '\n$ kubectl -n %s describe pod -l %s\n' "$ns" "$selector"
    k --request-timeout=20s -n "$ns" describe pod -l "$selector" 2>&1 || true
  )"
  # Captured before tail, so tail can't SIGPIPE kubectl under pipefail.
  all="$(k --request-timeout=20s get events -A --sort-by=.lastTimestamp 2>&1 || true)"
  events="$(printf '$ kubectl get events -A --sort-by=.lastTimestamp | tail -n 50\n'; tail -n 50 <<<"$all")"
  # Events from events.k8s.io (for example FailedScheduling) have no lastTimestamp, so they can
  # fall out of the tail above. Keep the namespace's events in full, by creation time.
  nsevents="$(
    printf '$ kubectl -n %s get events --sort-by=.metadata.creationTimestamp\n' "$ns"
    k --request-timeout=20s -n "$ns" get events --sort-by=.metadata.creationTimestamp 2>&1 || true
  )"

  local dir="$KIND_UP_DIAG" where
  if ! { mkdir -p "$dir" && [[ -w "$dir" ]]; } 2>/dev/null; then
    dir="$(mktemp -d 2>/dev/null || true)"
  fi
  if [[ -n "$dir" ]] \
    && { printf '%s\n' "$pods" >"$dir/describe-pod-$name.txt" \
      && printf '%s\n' "$events" >"$dir/events.txt" \
      && printf '%s\n' "$nsevents" >"$dir/events-$ns.txt"; } 2>/dev/null; then
    where="are in $dir"
  else
    where="could not be written to $KIND_UP_DIAG"
  fi
  printf 'error: rollout of %s in namespace %s failed (exit %s). Diagnostics follow and %s\n' \
    "$res" "$ns" "$rc" "$where" >&2
  printf '%s\n\n%s\n\n%s\n' "$pods" "$events" "$nsevents" >&2
  return "$rc"
}
