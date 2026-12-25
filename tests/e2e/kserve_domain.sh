#!/usr/bin/env bash
# E2E (#164): with `domain` set, Knative and KServe get the Keelson domain, not upstream's example.com.
# Run it after `make e2e MODULES=kserve` (helm install mode), on the same cluster, after kserve.sh
# (it needs the test profile namespace). It works under both engines (E2E_ENGINE, #435): it reads the
# state of kubeflow-istio-resources, knative-serving and kserve through lib/engine.sh. It upgrades the Keelson release with
# tests/e2e/scenarios/kserve-domain/values.yaml (domain: kubeflow.test), then checks:
#   1. ConfigMap knative-serving/config-domain has the key kubeflow.test and no example.com key;
#   2. the `ingress` JSON of ConfigMap kserve/inferenceservice-config has ingressDomain kubeflow.test;
#   3. a test Knative Service gets a Ready Revision, and its Route's .status.url is
#      http://<name>.<profile>.kubeflow.test (Knative sets the URL before it probes the Ingress; not yet verified at the pinned Knative tag);
#   4. a `note` line with the Route's Ready condition. Diagnostic only, never a failure: with `domain`,
#      kubeflow-gateway does not serve Knative hosts yet, so IngressNotConfigured is expected.
# Every wait has a timeout; the whole script takes at most about 17 minutes.
# On exit it deletes the test Knative Service and its AuthorizationPolicy, upgrades the release back to the values it had before,
# waits until config-domain and the kubeflow-gateway host are back, and then until
# kubeflow-istio-resources, knative-serving and kserve are ready again. A failed
# restore prints a warning. On failure it writes diagnostics to .cache/e2e/diagnostics/kserve-domain/.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

RELEASE_NS="$(engine_namespace)"
RELEASE=keelson
CHART="$E2E_ROOT/charts/keelson"
SCENARIO="$E2E_ROOT/tests/e2e/scenarios/kserve-domain/values.yaml"
FIXTURE="$E2E_ROOT/tests/e2e/fixtures/knative-domain-ksvc.yaml"
PROFILE="${PROFILE:-kubeflow-user-example-com}"
DOMAIN=kubeflow.test
KSVC=keelson-domain-echo
APPS=(kubeflow-istio-resources knative-serving kserve)
# Main steps get 720s in total; the restore gets at most 300s. Flux looks at a dependency that is
# not ready again after 30s, and kserve is the third in a chain.
DEADLINE=$((SECONDS + 720))
INGRESS_WAIT=120; [[ "$E2E_ENGINE" != flux ]] || INGRESS_WAIT=240

for bin in kubectl helm; do command -v "$bin" >/dev/null || fail "missing '$bin' on PATH"; done
for app in "${APPS[@]}"; do
  engine_status "$app" >/dev/null 2>&1 || fail "the engine has no '$app'; run 'make e2e MODULES=kserve' first"
done
kubectl get namespace "$PROFILE" >/dev/null 2>&1 || fail "no namespace $PROFILE; run tests/e2e/kserve.sh first"

# until <seconds> <command...>: run the command every 5s until it succeeds, for at most <seconds>,
# and never past DEADLINE. Returns 1 on timeout.
until_ok() {
  local limit=$((SECONDS + $1)); shift
  (( limit > DEADLINE )) && limit=$DEADLINE
  while (( SECONDS < limit )); do
    "$@" >/dev/null 2>&1 && return 0
    sleep 5
  done
  "$@" >/dev/null 2>&1
}
# app_state <name>: "<state> (<detail>)" of engine_status, for example "ready (Synced/Healthy)". Empty on an error.
app_state() { engine_status "$1" 2>/dev/null | awk '{print $3 " (" $5 ")"}' || true; }
ready() { [[ "$(app_state "$1")" == "ready "* ]]; }
domain_keys() { kubectl -n knative-serving get configmap config-domain -o json | py -c 'import json,sys; print(" ".join(sorted(json.load(sys.stdin).get("data") or {})))'; }
domain_ok() { local k; k=" $(domain_keys) "; [[ "$k" == *" $DOMAIN "* && "$k" != *" example.com "* ]]; }
# reverted: a successful read shows example.com back and no $DOMAIN. A failed read is not a revert.
reverted() { local k; k=" $(domain_keys) " || return 1; [[ "$k" == *" example.com "* && "$k" != *" $DOMAIN "* ]]; }
gateway_host() { kubectl -n kubeflow get gateways.networking.istio.io kubeflow-gateway -o jsonpath='{.spec.servers[0].hosts[0]}'; }
ingress_domain() {
  kubectl -n kserve get configmap inferenceservice-config -o json \
    | py -c 'import json,sys; print(json.loads(json.load(sys.stdin)["data"]["ingress"]).get("ingressDomain", ""))'
}
ingress_ok() { [[ "$(ingress_domain)" == "$DOMAIN" ]]; }
route_url() { kubectl -n "$PROFILE" get routes.serving.knative.dev "$KSVC" -o jsonpath='{.status.url}' 2>/dev/null || true; }
want_url="http://$KSVC.$PROFILE.$DOMAIN"
url_ok() { [[ "$(route_url)" == "$want_url" ]]; }
# The Route's Ready condition as "<status> <reason>", for messages.
route_ready() {
  kubectl -n "$PROFILE" get routes.serving.knative.dev "$KSVC" \
    -o jsonpath='{.status.conditions[?(@.type=="Ready")].status} {.status.conditions[?(@.type=="Ready")].reason}' 2>/dev/null || true
}

diagnostics() {
  local d="$E2E_CACHE/diagnostics/kserve-domain"
  mkdir -p "$d"
  log "Writing diagnostics to $d"
  kubectl -n knative-serving get configmap config-domain -o yaml >"$d/config-domain.yaml" 2>&1 || true
  kubectl -n kserve get configmap inferenceservice-config -o yaml >"$d/inferenceservice-config.yaml" 2>&1 || true
  kubectl -n "$PROFILE" get services.serving.knative.dev,routes.serving.knative.dev,revisions.serving.knative.dev,pods -o yaml >"$d/knative-objects.yaml" 2>&1 || true
  engine_diagnostics "$d" "${APPS[@]}" >/dev/null 2>&1 || true
  kubectl -n "$PROFILE" get events --sort-by=.lastTimestamp >"$d/events.txt" 2>&1 || true
}
gateway_reverted() { [[ "$(gateway_host)" == "$installed_host" ]]; }
restore() {  # registered with on_exit: reads E2E_EXIT_RC, and lib.sh exits with it
  if (( E2E_EXIT_RC != 0 )); then diagnostics; fi
  log "Cleaning up"
  kubectl -n "$PROFILE" delete services.serving.knative.dev "$KSVC" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  kubectl -n "$PROFILE" delete authorizationpolicies.security.istio.io "$KSVC" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  if ! helm upgrade "$RELEASE" "$CHART" -n "$RELEASE_NS" -f "$installed" >/dev/null 2>&1; then
    printf '::warning::kserve-domain: could not upgrade release %s back to its installed values\n' "$RELEASE" >&2
    return 0
  fi
  DEADLINE=$((SECONDS + 300))
  # First wait for the change itself: right after the upgrade, the state can still be the old spec's.
  until_ok 90 reverted || printf '::warning::kserve-domain: config-domain is not back to example.com after the restore\n' >&2
  if [[ -n "$installed_host" ]]; then
    until_ok 60 gateway_reverted \
      || printf '::warning::kserve-domain: kubeflow-gateway host is not back to %s after the restore\n' "$installed_host" >&2
  fi
  local app
  for app in "${APPS[@]}"; do
    until_ok 300 ready "$app" \
      || printf '::warning::kserve-domain: %s is %s after the restore, not ready\n' "$app" "$(app_state "$app")" >&2
  done
}
# The values of the installed release (the MODULES scenario plus run.sh's --set overrides).
# The upgrade adds the scenario on top; restore() goes back to them.
installed="$E2E_CACHE/kserve-domain-installed-values.yaml"
mkdir -p "$E2E_CACHE"
helm get values "$RELEASE" -n "$RELEASE_NS" -o yaml >"$installed" || fail "could not read the values of release $RELEASE"
# The installed kubeflow-gateway host, so restore() can wait for the revert, not read a stale status.
installed_host="$(gateway_host 2>/dev/null || true)"
on_exit restore

log "0/4 Upgrading Keelson with domain: $DOMAIN"
helm upgrade "$RELEASE" "$CHART" -n "$RELEASE_NS" -f "$installed" -f "$SCENARIO" >/dev/null

# 1. Knative's config-domain. Read the ConfigMap, not the engine's status: it can
# still be the one of the old spec right after the upgrade.
log "1/4 Waiting for config-domain to have $DOMAIN and no example.com"
until_ok 240 domain_ok || fail "config-domain keys are '$(domain_keys 2>/dev/null || true)', want $DOMAIN and no example.com"

# 2. KServe's ingressDomain.
log "2/4 Waiting for inferenceservice-config ingressDomain $DOMAIN"
until_ok "$INGRESS_WAIT" ingress_ok || fail "inferenceservice-config ingressDomain is '$(ingress_domain 2>/dev/null || true)', want $DOMAIN"
for app in knative-serving kserve; do
  until_ok 120 ready "$app" || fail "$app is $(app_state "$app"), not ready"
done

# 3. A Knative Service gets a URL on the domain.
log "3/4 Applying the test Knative Service in $PROFILE"
kubectl -n "$PROFILE" apply -f "$FIXTURE" >/dev/null
rev_ready() {
  local rev
  rev="$(kubectl -n "$PROFILE" get services.serving.knative.dev "$KSVC" -o jsonpath='{.status.latestCreatedRevisionName}')"
  [[ -n "$rev" && "$(kubectl -n "$PROFILE" get revisions.serving.knative.dev "$rev" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')" == True ]]
}
until_ok 240 rev_ready || fail "the Revision of Knative Service $KSVC is not Ready"
until_ok 60 url_ok || fail "Route $KSVC .status.url is '$(route_url)', want $want_url (Route Ready: '$(route_ready)')"
log "  Route URL $(route_url)"
ksvc_url="$(kubectl -n "$PROFILE" get services.serving.knative.dev "$KSVC" -o jsonpath='{.status.url}' 2>/dev/null || true)"
[[ -z "$ksvc_url" || "$ksvc_url" == "$want_url" ]] || fail "Knative Service $KSVC .status.url is '$ksvc_url', want $want_url"

# 4. Diagnostic only (never fails): is the Route Ready? Expected: no, IngressNotConfigured, because
# kubeflow-gateway serves only $DOMAIN, not $KSVC.$PROFILE.$DOMAIN.
ready="$(route_ready)"
log "4/4 note: Route $KSVC Ready condition: ${ready:-unknown} (diagnostic only; not a check)"

log "kserve-domain: OK"
