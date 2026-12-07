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

# dex_state: best effort, a few lines on deploy/dex for the login 401 (#265). Revision 1 and no
# terminating pod mean there was no second rollout.
dex_state() {
  local rev='.metadata.annotations.deployment\.kubernetes\.io/revision'
  echo "dex_state at $(date -u +%FT%TZ)"
  kubectl -n auth get deploy/dex --request-timeout=10s 2>&1 -o jsonpath='deploy/dex generation={.metadata.generation} observed={.status.observedGeneration} revision={'"$rev"'} replicas spec={.spec.replicas} updated={.status.updatedReplicas} ready={.status.readyReplicas} available={.status.availableReplicas}{"\n"}' || true
  kubectl -n auth get replicasets -l app=dex --request-timeout=10s 2>&1 \
    -o custom-columns="REPLICASET:.metadata.name,REVISION:$rev,DESIRED:.spec.replicas,READY:.status.readyReplicas" || true
  kubectl -n auth get pods -l app=dex --request-timeout=10s 2>&1 \
    -o custom-columns='POD:.metadata.name,CREATED:.metadata.creationTimestamp,DELETED:.metadata.deletionTimestamp,READY:.status.conditions[?(@.type=="Ready")].status' || true
}

# dex_pod_logs: best effort, the last 40 log lines of each Dex pod, in a log group (#265).
dex_pod_logs() {
  local pod
  echo "::group::Dex pod logs, last 40 lines each (#265)"
  for pod in $(kubectl -n auth get pods -l app=dex --request-timeout=10s -o name 2>/dev/null || true); do
    kubectl -n auth logs "$pod" --tail=40 --request-timeout=10s 2>&1 | sed "s#^#${pod#pod/} #" || true
  done
  echo "::endgroup::"
}

# wait_dex_settled: the gate before a Dex login (#265). ArgoCD can report Healthy while a Dex pod is
# not Ready yet. Waits for the rollout of deploy/dex (120 s), then up to DEX_SETTLE_TIMEOUT (60) s
# until the app=dex pods number spec.replicas and none is terminating. Fails with dex_state.
wait_dex_settled() {
  local end want pods
  if ! kubectl -n auth rollout status deploy/dex --timeout=120s; then
    dex_state; fail "deploy/dex did not finish its rollout in 120s (#265)"
  fi
  end=$((SECONDS + ${DEX_SETTLE_TIMEOUT:-60}))
  while :; do
    want="$(kubectl -n auth get deploy/dex --request-timeout=10s -o jsonpath='{.spec.replicas}' 2>/dev/null)" || want=
    pods="$(kubectl -n auth get pods -l app=dex --request-timeout=10s \
      -o jsonpath='{range .items[*]}{.metadata.name}={.metadata.deletionTimestamp}{"\n"}{end}' 2>/dev/null)" || pods=
    if [[ -n "$want" && "$(grep -c . <<<"$pods" || true)" == "$want" ]] && ! grep -q '=.' <<<"$pods"; then
      log "deploy/dex settled: $want pods, none terminating (#265)"
      return 0
    fi
    (( SECONDS < end )) || break
    sleep 2
  done
  dex_state; fail "the app=dex pods did not settle to spec.replicas with none terminating in ${DEX_SETTLE_TIMEOUT:-60}s (#265)"
}

# gateway_values: set how the smoke tests reach the gateway, from the installed values (#230).
# The values come from release keelson (helm mode) or, with no release, from the root Application
# keelson-root (root-app mode, tests/e2e/lib/root-app.sh). With E2E_INSTALL=root-app and neither
# readable, it fails. Otherwise, with no values, it falls back to http://localhost.
#
# With `domain` set, the Gateway serves only that domain (_translate_domain.tpl), so http://localhost
# gets no route. Then GATEWAY_LOCALHOST=0, every request goes to the port-forward with
# --connect-to (empty host and port: redirects too, with the domain in SNI and Host), and
# NO_PROXY and no_proxy get the domain, so a proxy in the shell does not take the request.
#   tls.issuer selfsigned, letsencrypt or existing: Istio serves HTTPS on 443 and port 80 only redirects.
#     GATEWAY_TLS=1, GATEWAY_TARGET_PORT=443, GATEWAY_BASE=https://<domain>:$GATEWAY_PORT,
#     GATEWAY_CURL=(-k --connect-to ::127.0.0.1:$GATEWAY_PORT). -k: the certificate may be self-signed.
#   tls.issuer none or external: HTTP on 80.
#     GATEWAY_TLS=0, GATEWAY_TARGET_PORT=80, GATEWAY_BASE=http://<domain>:$GATEWAY_PORT,
#     GATEWAY_CURL=(--connect-to ::127.0.0.1:$GATEWAY_PORT)
# With no `domain`: GATEWAY_LOCALHOST=1, GATEWAY_TLS=0, GATEWAY_TARGET_PORT=80,
# GATEWAY_BASE=http://localhost:$GATEWAY_PORT, GATEWAY_CURL=() (no extra options).
# GATEWAY_CURL is an array, so it is not exported; use it as: curl ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"}
gateway_values() {
  local ns="${ARGOCD_NS:-argocd}" src=release values parsed domain issuer
  GATEWAY_TLS=0
  GATEWAY_LOCALHOST=1
  GATEWAY_TARGET_PORT=80
  GATEWAY_BASE="http://localhost:$GATEWAY_PORT"
  GATEWAY_CURL=()
  if ! values="$(helm get values keelson -n "$ns" -o yaml 2>/dev/null)"; then
    src=root-app
    if ! values="$(kubectl -n "$ns" get applications.argoproj.io keelson-root -o json 2>/dev/null)"; then
      [[ "${E2E_INSTALL:-}" != root-app ]] \
        || fail "E2E_INSTALL=root-app, but the root Application keelson-root in $ns could not be read"
      log "could not read the values of release keelson or of the root Application keelson-root; reaching the gateway at $GATEWAY_BASE"
      export GATEWAY_TLS GATEWAY_LOCALHOST GATEWAY_BASE
      return 0
    fi
  fi
  parsed="$(printf '%s\n' "$values" | py -c '
import sys, yaml
v = yaml.safe_load(sys.stdin) or {}
if sys.argv[1] == "root-app":
    v = (((v.get("spec") or {}).get("source") or {}).get("helm") or {}).get("valuesObject") or {}
print(v.get("domain") or "-", (v.get("tls") or {}).get("issuer") or "none")
' "$src")" || fail "could not parse the values from the $src"
  read -r domain issuer <<<"$parsed"
  if [[ "$domain" != - ]]; then
    GATEWAY_LOCALHOST=0
    if [[ "$issuer" != none && "$issuer" != external ]]; then
      GATEWAY_TLS=1
      GATEWAY_TARGET_PORT=443
      GATEWAY_BASE="https://$domain:$GATEWAY_PORT"
      GATEWAY_CURL=(-k --connect-to "::127.0.0.1:$GATEWAY_PORT")
    else
      GATEWAY_BASE="http://$domain:$GATEWAY_PORT"
      GATEWAY_CURL=(--connect-to "::127.0.0.1:$GATEWAY_PORT")
    fi
    [[ ",${NO_PROXY:-}," == *",$domain,"* ]] || NO_PROXY="$domain${NO_PROXY:+,$NO_PROXY}"
    [[ ",${no_proxy:-}," == *",$domain,"* ]] || no_proxy="$domain${no_proxy:+,$no_proxy}"
    export NO_PROXY no_proxy
  fi
  export GATEWAY_TLS GATEWAY_LOCALHOST GATEWAY_BASE
}

# gateway_authz_check <path> <profile> <what>: through the gateway, a default-editor token from
# <profile> gets 200 at <path>, and the default token of namespace default (not a profile) gets 403.
# A small check of our own for a Gateway that upstream's tests can't reach (they call
# http://localhost:8080; #230). Call port_forward_gateway first.
gateway_authz_check() {
  local path="$1" ns="$2" what="$3" token code
  token="$(kubectl -n "$ns" create token default-editor)" || fail "$what: no default-editor token in $ns"
  code="$(curl -s -o /dev/null --max-time 15 ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"} -w '%{http_code}' \
    -H "Authorization: Bearer $token" "$GATEWAY_BASE$path")" || true
  [[ "$code" == 200 ]] || fail "$what: GET $GATEWAY_BASE$path with a default-editor token from $ns -> ${code:-no answer}, want 200"
  token="$(kubectl -n default create token default)" || fail "$what: no default token in namespace default"
  code="$(curl -s -o /dev/null --max-time 15 ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"} -w '%{http_code}' \
    -H "Authorization: Bearer $token" "$GATEWAY_BASE$path")" || true
  [[ "$code" == 403 ]] || fail "$what: GET $GATEWAY_BASE$path with the default token of namespace default -> ${code:-no answer}, want 403"
  log "$what: 200 for default-editor, 403 for default/default at $GATEWAY_BASE"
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

# gateway_keep_hint: print the URL that reaches the kept forward of KEEP=1 (#244), from the GATEWAY_*
# values that gateway_values set. With no `domain`, one line with http://localhost:$GATEWAY_PORT.
# With `domain`, the Gateway serves only that domain, so it also prints a hosts-file line for a
# browser and a curl line that needs no hosts change. It never edits a hosts file.
gateway_keep_hint() {
  local domain curl_line arg
  if [[ "$GATEWAY_LOCALHOST" == 1 ]]; then
    log "KEEP=1: forwarding the gateway port $GATEWAY_TARGET_PORT to $GATEWAY_BASE (Ctrl-C to stop)"
    return 0
  fi
  domain="${GATEWAY_BASE#*://}"
  domain="${domain%:*}"
  # Quoted with %q, so a copy and paste runs as printed.
  curl_line=curl
  for arg in ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"} "$GATEWAY_BASE/"; do
    curl_line+=" $(printf '%q' "$arg")"
  done
  log "KEEP=1: forwarding the gateway port $GATEWAY_TARGET_PORT to localhost:$GATEWAY_PORT (Ctrl-C to stop)"
  log "Open $GATEWAY_BASE/ . The Gateway serves only $domain, so http://localhost:$GATEWAY_PORT gets no route."
  log 'For a browser, add this line to /etc/hosts (on WSL with a Windows browser, to C:\Windows\System32\drivers\etc\hosts):'
  log "  127.0.0.1 $domain"
  if [[ "$GATEWAY_TLS" == 1 ]]; then
    log "If the certificate is not from a public CA (tls.issuer selfsigned), the browser warns once."
  fi
  log "Without a hosts entry: $curl_line"
}

# keep_gateway_forward: for KEEP=1 (#244). Forward the gateway port the install serves (443 or 80,
# as gateway_values decides) to localhost:$GATEWAY_PORT in the foreground, after printing the URL
# to open. It fails before the hint when there is no gateway Service. It ends in exec, so it never
# returns; the caller clears its EXIT cleanups first, so they don't stop the kept forward.
keep_gateway_forward() {
  local svc
  gateway_values
  svc="$(kubectl get svc -n istio-system -l app=istio-ingressgateway -o jsonpath='{.items[0].metadata.name}')" \
    || fail "no istio-ingressgateway Service in istio-system"
  [[ -n "$svc" ]] || fail "no istio-ingressgateway Service in istio-system"
  gateway_keep_hint
  exec kubectl port-forward -n istio-system "svc/$svc" "$GATEWAY_PORT:$GATEWAY_TARGET_PORT"
}
