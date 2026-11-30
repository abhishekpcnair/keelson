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
# E2E_EXIT_RC holds the script's exit code while they run.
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

# gateway_values: set how the smoke tests reach the gateway, from the installed release (#230).
# With `domain` set and tls.issuer neither none nor external, the Gateway serves only that domain,
# over HTTPS on 443, and port 80 only redirects. Then:
#   GATEWAY_TLS=1, GATEWAY_TARGET_PORT=443, GATEWAY_BASE=https://<domain>:$GATEWAY_PORT,
#   GATEWAY_CURL=(-k --connect-to ::127.0.0.1:$GATEWAY_PORT)
# --connect-to with empty host and port sends every request, redirects too, to the port-forward,
# with the domain in SNI and Host. -k: the certificate may be self-signed.
# Otherwise: GATEWAY_TLS=0, GATEWAY_TARGET_PORT=80, GATEWAY_BASE=http://localhost:$GATEWAY_PORT,
# GATEWAY_CURL=() (no extra options).
# GATEWAY_CURL is an array, so it is not exported; use it as: curl ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"}
gateway_values() {
  local values parsed domain issuer
  GATEWAY_TLS=0
  GATEWAY_TARGET_PORT=80
  GATEWAY_BASE="http://localhost:$GATEWAY_PORT"
  GATEWAY_CURL=()
  values="$(helm get values keelson -n "${ARGOCD_NS:-argocd}" -o yaml 2>/dev/null)" || {
    log "could not read the values of release keelson; reaching the gateway at $GATEWAY_BASE"
    export GATEWAY_TLS GATEWAY_BASE
    return 0
  }
  parsed="$(printf '%s\n' "$values" | py -c '
import sys, yaml
v = yaml.safe_load(sys.stdin) or {}
print(v.get("domain") or "-", (v.get("tls") or {}).get("issuer") or "none")
')" || fail "could not parse the values of release keelson"
  read -r domain issuer <<<"$parsed"
  if [[ "$domain" != - && "$issuer" != none && "$issuer" != external ]]; then
    GATEWAY_TLS=1
    GATEWAY_TARGET_PORT=443
    GATEWAY_BASE="https://$domain:$GATEWAY_PORT"
    GATEWAY_CURL=(-k --connect-to "::127.0.0.1:$GATEWAY_PORT")
  fi
  export GATEWAY_TLS GATEWAY_BASE
}

# Forward the Istio ingress gateway to localhost:$GATEWAY_PORT, as upstream's
# tests/port_forward_gateway.sh does. The forward is stopped when the calling shell exits.
# It forwards port 443 or 80, as gateway_values decides, and sets the GATEWAY_* values above.
port_forward_gateway() {
  local svc i
  gateway_values
  svc="$(kubectl get svc -n istio-system -l app=istio-ingressgateway -o jsonpath='{.items[0].metadata.name}')" \
    || fail "no istio-ingressgateway Service in istio-system"
  [[ -n "$svc" ]] || fail "no istio-ingressgateway Service in istio-system"
  mkdir -p "$E2E_CACHE"
  log "Forwarding the gateway port $GATEWAY_TARGET_PORT to localhost:$GATEWAY_PORT ($GATEWAY_BASE)"
  kubectl port-forward -n istio-system "svc/$svc" "$GATEWAY_PORT:$GATEWAY_TARGET_PORT" >"$E2E_CACHE/port-forward.log" 2>&1 &
  E2E_PF_PID=$!
  # shellcheck disable=SC2016  # expanded at exit, on purpose
  on_exit 'kill "${E2E_PF_PID:-}" 2>/dev/null'
  for i in $(seq 1 30); do
    if curl -s -o /dev/null ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"} "$GATEWAY_BASE/"; then return 0; fi
    kill -0 "$E2E_PF_PID" 2>/dev/null || fail "port-forward exited: $(cat "$E2E_CACHE/port-forward.log")"
    sleep 2
  done
  fail "gateway did not answer at $GATEWAY_BASE (localhost:$GATEWAY_PORT) after 60s"
}
