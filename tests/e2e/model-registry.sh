#!/usr/bin/env bash
# Smoke test for the model-registry module (#162), run by tests/e2e/run.sh after every
# Application is Synced and Healthy.
#
# 1. The registry runs in the profile named by hub.modelRegistry.profile: the four VirtualService
#    and DestinationRule hosts and the three ClusterRoleBinding subjects name that namespace.
#    With the bundled database, PVC metadata-postgres has sync-options Prune=false,Delete=false (#170).
# 2. Upstream's own tests/model_registry_test.sh from .cache/upstream/<tag>. Upstream hard-codes
#    kubeflow-user-example-com, so the namespace is swapped to the profile with sed into a temp
#    file at run time. Nothing else changes, and nothing is copied into this repo (the same
#    wrapping as db-mysql.sh). Tests 6 to 8 go through the gateway on localhost:8080.
# 3. Per-user access to the REST API /api/model_registry/ through the gateway (#173): a default-editor
#    token from the profile gets 200 and the default token of namespace default gets 403
#    (gateway_authz_check), and the Dex user, the profile owner, gets 200 (model_registry.py).
#
# Environment: PROFILE (default: hub.modelRegistry.profile of the golden hub scenario).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

[[ "$GATEWAY_PORT" == 8080 ]] || fail "upstream's model_registry_test.sh uses localhost:8080; unset GATEWAY_PORT"
UPSTREAM="$(upstream_dir)"
TEST="$UPSTREAM/tests/model_registry_test.sh"
[[ -f "$TEST" ]] || fail "$TEST not found; run 'make upstream-cache'"
PROFILE="${PROFILE:-$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['hub']['modelRegistry']['profile'])" \
  "$E2E_ROOT/tests/golden/hub/values.yaml")}" || fail "could not read hub.modelRegistry.profile"
log "Model Registry profile: $PROFILE"

# 1. Hosts and ClusterRoleBinding subjects.
want_hosts="model-registry-service.$PROFILE.svc.cluster.local model-registry-ui-service.$PROFILE.svc.cluster.local"
for o in virtualservice/model-registry virtualservice/model-registry-ui; do
  h="$(kubectl -n "$PROFILE" get "$o" -o jsonpath='{.spec.http[0].route[0].destination.host}')" || fail "no $o in $PROFILE"
  [[ " $want_hosts " == *" $h "* ]] || fail "$o routes to '$h', not a Service in $PROFILE"
done
for o in destinationrule/model-registry-service destinationrule/model-registry-ui; do
  h="$(kubectl -n "$PROFILE" get "$o" -o jsonpath='{.spec.host}')" || fail "no $o in $PROFILE"
  [[ " $want_hosts " == *" $h "* ]] || fail "$o has host '$h', not a Service in $PROFILE"
done
for b in model-registry-create-sars-binding model-registry-retrieve-clusterrolebindings-binding model-registry-ui-services-reader-binding; do
  ns="$(kubectl get clusterrolebinding "$b" -o jsonpath='{.subjects[*].namespace}')" || fail "no ClusterRoleBinding $b"
  [[ "$ns" == "$PROFILE" ]] || fail "ClusterRoleBinding $b subjects are in '$ns', not $PROFILE"
done
log "hosts and ClusterRoleBinding subjects name $PROFILE"
# With an external database (#169, KEELSON_HUB_DB=external from run.sh), Keelson deletes the bundled
# model-registry-db, so it must be absent; with the bundled one it must roll out, and its PVC must
# carry Prune=false,Delete=false (#170).
deps=(model-registry-deployment model-registry-ui)
if [[ "${KEELSON_HUB_DB:-bundled}" == external ]]; then
  ! kubectl -n "$PROFILE" get deployment/model-registry-db >/dev/null 2>&1 \
    || fail "model-registry-db still exists in $PROFILE, but the registry uses an external database"
  log "model-registry-db is absent (external database)"
else
  deps=(model-registry-db "${deps[@]}")
  opts="$(kubectl -n "$PROFILE" get pvc metadata-postgres -o jsonpath='{.metadata.annotations.argocd\.argoproj\.io/sync-options}')" \
    || fail "no PVC metadata-postgres in $PROFILE"
  py -c 'import sys;o={x.strip() for x in sys.argv[1].split(",") if x.strip()};sys.exit(o!={"Prune=false","Delete=false"})' "$opts" \
    || fail "PVC metadata-postgres has sync-options '$opts', not Prune=false,Delete=false (#170)"
  log "PVC metadata-postgres has Prune=false,Delete=false"
fi
for d in "${deps[@]}"; do
  kubectl -n "$PROFILE" rollout status "deployment/$d" --timeout=300s >/dev/null || fail "$d did not roll out in $PROFILE"
done

# 2. Upstream's test, with only the namespace swapped.
port_forward_gateway
work="$(mktemp -d)"
on_exit "rm -rf '$work'"
sed "s/kubeflow-user-example-com/$PROFILE/g" "$TEST" >"$work/model_registry_test.sh"
log "Running upstream tests/model_registry_test.sh (namespace $PROFILE)"
if ! bash "$work/model_registry_test.sh"; then
  diag="$E2E_CACHE/diagnostics/model-registry"
  mkdir -p "$diag"
  kubectl -n "$PROFILE" get pods,svc,virtualservice,destinationrule,authorizationpolicy -o wide >"$diag/objects.txt" 2>&1 || true
  kubectl -n "$PROFILE" logs deployment/model-registry-ui --all-containers --tail=300 >"$diag/ui.log" 2>&1 || true
  kubectl -n "$PROFILE" logs deployment/model-registry-deployment --all-containers --tail=300 >"$diag/server.log" 2>&1 || true
  kubectl -n oauth2-proxy logs -l app.kubernetes.io/name=oauth2-proxy --tail=300 >"$diag/oauth2-proxy.log" 2>&1 || true
  fail "upstream tests/model_registry_test.sh failed (diagnostics in $diag)"
fi

# 3. Per-user access to the REST API (#173). On a failure, the profile's AuthorizationPolicies
#    go to the diagnostics.
api_diag() {
  local diag="$E2E_CACHE/diagnostics/model-registry"
  mkdir -p "$diag"
  kubectl -n "$PROFILE" get authorizationpolicy -o yaml >"$diag/authorizationpolicies.yaml" 2>&1 || true
  echo "AuthorizationPolicies of $PROFILE: $diag/authorizationpolicies.yaml" >&2
}
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit '(( E2E_EXIT_RC == 0 )) || api_diag'
gateway_authz_check /api/model_registry/v1alpha3/registered_models "$PROFILE" "model-registry API"
log "Running tests/e2e/model_registry.py (the profile owner through the gateway)"
KEELSON_ENDPOINT="$GATEWAY_BASE" py "$E2E_ROOT/tests/e2e/model_registry.py"
log "model-registry: PASS"
