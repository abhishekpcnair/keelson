#!/usr/bin/env bash
# Shared helpers for the e2e harness. Source this file; don't run it.
# shellcheck disable=SC2034  # variables are used by the scripts that source this file

E2E_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
E2E_CACHE="$E2E_ROOT/.cache/e2e"
E2E_VENV="$E2E_CACHE/venv"
GATEWAY_PORT="${GATEWAY_PORT:-8080}"

log()  { printf '==> %s\n' "$*"; }
fail() { printf 'e2e: FAIL: %s\n' "$*" >&2; exit 1; }

# on_exit <command>: run <command> when the script exits, after the commands added before it.
# Each call adds to one list, so several cleanups don't replace each other's EXIT trap (#109).
# Commands run in reverse order, and each one runs with `|| true`. Expansion happens at exit.
# E2E_EXIT_RC holds the script's exit code while they run; cleanups read it, not `$?`.
# Never set a raw `trap ... EXIT` next to on_exit: a raw EXIT trap and on_exit replace each other,
# whichever runs second wins (#226).
# The final `exit "$E2E_EXIT_RC"` is defensive: bash already keeps the script's exit code after an
# EXIT trap that ends without `exit`, even when the trap's last command fails.
E2E_ON_EXIT=()
on_exit() {
  E2E_ON_EXIT+=("$1")
  if (( ${#E2E_ON_EXIT[@]} == 1 )); then trap '_e2e_run_on_exit' EXIT; fi
}
_e2e_run_on_exit() {
  E2E_EXIT_RC=$?   # first, before any command resets $?: cleanups that report on failure read it
  local i
  for (( i=${#E2E_ON_EXIT[@]}-1; i>=0; i-- )); do
    eval "${E2E_ON_EXIT[$i]}" || true
  done
  exit "$E2E_EXIT_RC"
}

# Python with PyYAML and requests, from the harness venv when run.sh created it.
py() {
  if [[ -x "$E2E_VENV/bin/python" ]]; then "$E2E_VENV/bin/python" "$@"; else python3 "$@"; fi
}

# .cache/upstream/<manifestsRef>, read from the chart values the same way the Makefile reads it.
upstream_dir() {
  local tag
  tag="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['upstream']['manifestsRef'])" \
    "$E2E_ROOT/charts/keelson/values.yaml")" || fail "could not read upstream.manifestsRef"
  [[ -d "$E2E_ROOT/.cache/upstream/$tag" ]] || fail ".cache/upstream/$tag missing; run 'make upstream-cache'"
  printf '%s\n' "$E2E_ROOT/.cache/upstream/$tag"
}

# restart_without_sidecar <namespace>: a helm install has no sync waves, so pods can start before
# istiod's injector is ready and run without an istio-proxy sidecar. Upstream's DestinationRules
# require mesh mTLS, so the gateway then gets a 503 from such a pod (#12, #235). With E2E_INSTALL=helm
# this restarts those Deployments; with the root Application (waves ordered) it is a failure.
deploys_without_sidecar() {
  kubectl -n "$1" get pods -o json | python3 "$(dirname "${BASH_SOURCE[0]}")/lib/no_sidecar.py"
}
restart_without_sidecar() {
  local ns="$1" deploys
  deploys="$(deploys_without_sidecar "$ns")"
  [[ -n "$deploys" ]] || return 0
  [[ -n "${E2E_INSTALL:-}" ]] || fail "E2E_INSTALL is not set (run.sh exports it; set helm or root-app when you run this script alone)"
  if [[ "$E2E_INSTALL" != helm ]]; then
    fail "Deployments in $ns have no istio-proxy sidecar although the sync waves order the install: $deploys"
  fi
  log "restarting Deployments in $ns with no istio-proxy sidecar (helm install, no wave order): $deploys"
  for d in $deploys; do kubectl -n "$ns" rollout restart "deployment/$d" >/dev/null; done
  for d in $deploys; do kubectl -n "$ns" rollout status "deployment/$d" --timeout=300s >/dev/null; done
  deploys="$(deploys_without_sidecar "$ns")"
  [[ -z "$deploys" ]] || fail "still no istio-proxy sidecar in $ns after the restart: $deploys"
}

# Forward the Istio ingress gateway to localhost:$GATEWAY_PORT, as upstream's
# tests/port_forward_gateway.sh does. The forward is stopped when the calling shell exits.
port_forward_gateway() {
  local svc i
  svc="$(kubectl get svc -n istio-system -l app=istio-ingressgateway -o jsonpath='{.items[0].metadata.name}')" \
    || fail "no istio-ingressgateway Service in istio-system"
  [[ -n "$svc" ]] || fail "no istio-ingressgateway Service in istio-system"
  mkdir -p "$E2E_CACHE"
  kubectl port-forward -n istio-system "svc/$svc" "$GATEWAY_PORT:80" >"$E2E_CACHE/port-forward.log" 2>&1 &
  E2E_PF_PID=$!
  # shellcheck disable=SC2016  # expanded at exit, on purpose
  on_exit 'kill "${E2E_PF_PID:-}" 2>/dev/null'
  for i in $(seq 1 30); do
    if curl -s -o /dev/null "http://localhost:$GATEWAY_PORT/"; then return 0; fi
    kill -0 "$E2E_PF_PID" 2>/dev/null || fail "port-forward exited: $(cat "$E2E_CACHE/port-forward.log")"
    sleep 2
  done
  fail "gateway did not answer on localhost:$GATEWAY_PORT after 60s"
}
