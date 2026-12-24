#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/engine.sh and lib/engine_argocd.sh (#383), with a stub kubectl and
# a stub helm that log their arguments. Needs no cluster. Run: tests/e2e/test_engine_argocd.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
unset ARGOCD_NS E2E_ENGINE E2E_ENGINE_NS E2E_INSTALL E2E_SETTLE_TIMEOUT
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh
# shellcheck source=tests/e2e/lib/root-app.sh
source tests/e2e/lib/root-app.sh
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
mkdir "$tmp/bin" "$tmp/diag"
export LOG="$tmp/calls.log" STUB_DIR="$tmp"
export E2E_REG_REPO   # from lib/root-app.sh; the stub prints it
# stub kubectl: logs "kubectl <args>" and answers from $STUB_DIR. apps.json is the Application list,
# one.json a single Application. After a patch, the operation is a new one by keelson-e2e in $STUB_PHASE.
cat > "$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "kubectl $*" >>"$LOG"
[ -z "${STUB_FAIL:-}" ] || { echo "stub: the API server does not answer" >&2; exit 1; }
case "$*" in
  *"get deployment argocd-server") exit "${STUB_NO_ARGOCD:-0}" ;;
  *"jsonpath={range .items[*]}{.metadata.labels"*) printf 'istio\ndashboard\n' ;;
  *"jsonpath={range .items[*]}{.metadata.name}"*) printf 'keelson-profiles %s %s\n' "$E2E_REG_REPO" "${STUB_COMPONENT_VERSION:-}" ;;
  *"keelson-root -o jsonpath="*) printf '%s' "${STUB_ROOT_SYNC:-}" ;;
  *"jsonpath={.status.operationState.phase}") echo Succeeded ;;
  *"jsonpath={.status.operationState.startedAt}") echo t0 ;;
  *"jsonpath={.spec.source.targetRevision}") echo 26.10.0 ;;
  *"jsonpath={.status.operationState.operation.initiatedBy.username}"*)
    if [ -e "$STUB_DIR/patched" ]; then echo "keelson-e2e t1 ${STUB_PHASE:-Succeeded}"; else echo "someone t0 Succeeded"; fi ;;
  *" patch applications.argoproj.io "*) touch "$STUB_DIR/patched" ;;
  *" annotate applications.argoproj.io "*) : ;;
  "apply -f -") cat >"$STUB_DIR/applied.yaml" ;;
  *" logs statefulset/argocd-application-controller "*) echo "controller log" ;;
  *"get applications.argoproj.io -l "*" -o json") cat "$STUB_DIR/apps.json" ;;
  *"get applications.argoproj.io -l "*" -o "*) echo "NAME SYNC" ;;
  *"get applications.argoproj.io "*" -o json") [ -e "$STUB_DIR/one.json" ] || exit 1; cat "$STUB_DIR/one.json" ;;
  *"get applications.argoproj.io "*" -o "*) echo "NAME SYNC (named)" ;;
  *) echo "stub kubectl: unexpected args: $*" >&2; exit 2 ;;
esac
STUB
cat > "$tmp/bin/helm" <<'STUB'
#!/usr/bin/env bash
echo "helm $*" >>"$LOG"
case "$1 $2" in "get manifest"|"template keelson") printf 'kind: Application\nkind: Secret\nkind: Application\n' ;; esac
STUB
chmod +x "$tmp/bin/kubectl" "$tmp/bin/helm"
export PATH="$tmp/bin:$PATH"
sleep() { :; }   # the waits poll a stub

fails=0
# expect <name> <got> <want>
expect() {
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; fails=$((fails + 1)); fi
}
# rc <command...>: the exit code, output dropped. In a subshell, so a `fail` inside does not end the test.
rc() { local r=0; ( "$@" ) >/dev/null 2>&1 || r=$?; echo "$r"; }
last() { tail -n 1 "$LOG"; }
app() {   # app <name> <module or -> <sync> <health> [operation phase]
  python3 -c 'import json, sys
n, m, s, h, p = (sys.argv[1:] + [""])[:5]
print(json.dumps({"metadata": {"name": n, "labels": {"keelson.io/module": m} if m != "-" else {}},
                  "spec": {"source": {"kustomize": {"patches": [{"target": {"name": n + "-config"}, "patch": "x"}]}}},
                  "status": {"sync": {"status": s, "revision": "26.10.0"}, "health": {"status": h}, "operationState": {"phase": p}}}))' "$@"
}
printf '{"items": [%s, %s, %s, {"metadata": {"name": "new"}}]}' "$(app istio istio Synced Healthy)" \
  "$(app dashboard dashboard OutOfSync Progressing)" "$(app dex dex Synced Degraded)" >"$tmp/apps.json"

# engine.sh
expect "E2E_ENGINE defaults to argocd and is exported" "$(bash -c 'echo "$E2E_ENGINE"')" argocd
expect "an unknown E2E_ENGINE is an error" "$(E2E_ENGINE=pigeon bash -c 'source tests/e2e/lib.sh' 2>&1)" \
  "e2e: FAIL: unknown E2E_ENGINE 'pigeon' (use argocd)"
expect "engine_ported: argocd runs a listed script" "$(rc engine_ported tests/e2e/workspaces.sh)" 0
E2E_ENGINE=other
expect "engine_ported: another engine refuses a listed script" "$(rc engine_ported tests/e2e/workspaces.sh)" 1
expect "engine_ported: an absolute path, and a wrapper of a listed file" "$(rc engine_ported "$PWD/tests/e2e/profiles.sh")" 1
expect "engine_ported: another engine runs a script that is not listed" "$(rc engine_ported tests/e2e/pss.sh)" 0
E2E_ENGINE=argocd

# engine_namespace
expect "engine_namespace: default" "$(engine_namespace)" argocd
expect "engine_namespace: ARGOCD_NS" "$(ARGOCD_NS=old engine_namespace)" old
expect "engine_namespace: E2E_ENGINE_NS wins" "$(ARGOCD_NS=old E2E_ENGINE_NS=gitops engine_namespace)" gitops
printf 'argocd:\n  namespace: gitops\n' >"$tmp/scenario.yaml"
expect "engine_namespace: from the chart values" "$(engine_namespace charts/keelson/values.yaml tests/golden/kind-core/values.yaml)" argocd
expect "engine_namespace: the scenario wins" "$(engine_namespace charts/keelson/values.yaml "$tmp/scenario.yaml")" gitops

# engine_preflight
expect "engine_preflight: ArgoCD there" "$(rc engine_preflight)" 0
expect "engine_preflight: no ArgoCD" "$(STUB_NO_ARGOCD=1 engine_preflight 2>&1 || true)" \
  "e2e: FAIL: ArgoCD not found (no argocd-server in namespace 'argocd'); run 'make kind-up' (#3)"

# engine_status, engine_ready, engine_modules
expect "engine_status: every Application" "$(engine_status)" "dashboard dashboard progress 26.10.0 OutOfSync/Progressing
dex dex failed 26.10.0 Synced/Degraded
istio istio ready 26.10.0 Synced/Healthy
new - progress - Unknown/Unknown"
expect "engine_status: the read" "$(last)" "kubectl --request-timeout=20s -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson -o json"
expect "engine_status: the API server does not answer" "$(STUB_FAIL=1 rc engine_status)" 1
app keelson-root - OutOfSync Healthy Failed >"$tmp/one.json"
expect "engine_status <name>: a failed operation" "$(engine_status keelson-root)" "keelson-root - failed 26.10.0 OutOfSync/Healthy"
expect "engine_ready: not ready in time" "$(rc engine_ready keelson-root 0)" 1
app dex dex Synced Healthy >"$tmp/one.json"
expect "engine_ready: ready" "$(rc engine_ready dex 0)" 0
rm "$tmp/one.json"
expect "engine_ready: no such object" "$(engine_ready gone 0 2>&1 || true)" "engine_ready gone: not ready after 0s: not found"
expect "engine_modules" "$(engine_modules | tr '\n' ' ')" "istio dashboard "

# engine_sync: only the operation this call started counts
: >"$LOG"; rm -f "$tmp/patched"
expect "engine_sync: Succeeded" "$(rc engine_sync dashboard 60)" 0
expect "engine_sync: the request" "$(grep ' patch ' "$LOG")" \
  'kubectl --request-timeout=20s -n argocd patch applications.argoproj.io dashboard --type merge -p {"operation":{"initiatedBy":{"username":"keelson-e2e"},"sync":{"revision":"26.10.0"}}}'
rm -f "$tmp/patched"
expect "engine_sync: Failed" "$(STUB_PHASE=Failed engine_sync dashboard 60 2>&1 || true)" "engine_sync dashboard: Failed"
rm -f "$tmp/patched"
expect "engine_sync: still running at the deadline" "$(STUB_PHASE=Running engine_sync dashboard 0 2>&1 || true)" "engine_sync dashboard: not finished after 0s"

# engine_module_patches, engine_root_values
printf '{"items": [%s]}' "$(app dashboard dashboard Synced Healthy)" >"$tmp/apps.json"
expect "engine_module_patches" "$(engine_module_patches dashboard)" '[{"target": {"name": "dashboard-config"}, "patch": "x"}]'
expect "engine_module_patches: the read" "$(last)" "kubectl --request-timeout=20s -n argocd get applications.argoproj.io -l keelson.io/module=dashboard -o json"
echo '{"items": []}' >"$tmp/apps.json"
expect "engine_module_patches: module not installed" "$(engine_module_patches spark 2>&1 || true)" \
  "engine_module_patches: no Application has the label keelson.io/module=spark"
echo '{"spec": {"source": {"helm": {"valuesObject": {"domain": "kubeflow.test"}}}}}' >"$tmp/one.json"
expect "engine_root_values" "$(engine_root_values)" '{"domain": "kubeflow.test"}'
rm "$tmp/one.json"
expect "engine_root_values: no root Application" "$(rc engine_root_values)" 1

# engine_info_check and engine_order_check run today's Python checks on the live list
printf '{"items": [%s]}' "$(app istio istio Synced Healthy)" >"$tmp/apps.json"
expect "engine_info_check: an Application without info rows fails" "$(rc engine_info_check)" 1
expect "engine_order_check: helm install" "$(E2E_INSTALL=helm engine_order_check)" "not applicable: only a root Application orders the install by sync wave"
python3 - "$tmp/apps.json" <<'PY'
import json, sys
def a(name, wave, start, end):
    return {"metadata": {"name": name, "annotations": {"argocd.argoproj.io/sync-wave": wave}},
            "status": {"history": [{"id": 0, "deployStartedAt": f"2026-01-01T00:0{start}:00Z", "deployedAt": f"2026-01-01T00:0{end}:00Z"}]}}
json.dump({"items": [a("istio", "0", 1, 2), a("dex", "10", 3, 4)]}, open(sys.argv[1], "w"))
json.dump({"items": [a("istio", "0", 1, 4), a("dex", "10", 3, 5)]}, open(sys.argv[1] + ".bad", "w"))
PY
expect "engine_order_check: root-app, waves in order" "$(E2E_INSTALL=root-app rc engine_order_check)" 0
cp "$tmp/apps.json.bad" "$tmp/apps.json"
expect "engine_order_check: root-app, a wave started early" "$(E2E_INSTALL=root-app engine_order_check 2>&1 | tail -n 1)" \
  "e2e: FAIL: sync-wave order is not respected (see the table above)"

# engine_register_registry, engine_self_source_args, engine_install, engine_expected
E2E_CHART_VERSION=0.5.2-e2e.1.gabc RELEASE=keelson CHART=charts/keelson SCENARIO=tests/golden/profiles/values.yaml
engine_register_registry
expect "engine_register_registry: the repository Secret" \
  "$(grep -cE "namespace: argocd|argocd.argoproj.io/secret-type: repository|url: $E2E_REG_REPO|insecureOCIForceHttp" "$tmp/applied.yaml")" 4
expect "engine_self_source_args" "$(engine_self_source_args | tr '\n' ' ')" \
  "--set keelson.selfSource.repoURL=$E2E_REG_REPO --set keelson.selfSource.targetRevision=0.5.2-e2e.1.gabc "
# The helm call of a component scope (MODULES=profiles), built as run.sh builds it.
mapfile -t self_source < <(engine_self_source_args)
E2E_INSTALL=helm engine_install "${self_source[@]}" --set extra=1
expect "engine_install: helm arguments of a component scope" "$(last)" \
  "helm upgrade --install keelson charts/keelson -n argocd -f tests/golden/profiles/values.yaml --set keelson.selfSource.repoURL=registry.e2e-registry.svc:5000/charts --set keelson.selfSource.targetRevision=0.5.2-e2e.1.gabc --set extra=1"
expect "engine_expected: helm" "$(E2E_INSTALL=helm engine_expected --set extra=1)" 2
expect "engine_expected: helm reads the release" "$(last)" "helm get manifest keelson -n argocd"
expect "engine_expected: root-app" "$(E2E_INSTALL=root-app engine_expected --set extra=1)" 2
expect "engine_expected: root-app renders the chart" "$(last)" "helm template keelson charts/keelson -n argocd -f tests/golden/profiles/values.yaml --set extra=1"
root_app_install() { echo "root_app_install $*"; }
expect "engine_install: root-app" "$(E2E_INSTALL=root-app engine_install)" "root_app_install "
expect "engine_ordered: helm is not" "$(E2E_INSTALL=helm rc engine_ordered)" 1
expect "engine_ordered: root-app is" "$(E2E_INSTALL=root-app rc engine_ordered)" 0

# engine_settle: waits for the root, the components and the refresh; one shared deadline
echo '{"items": []}' >"$tmp/apps.json"
export STUB_ROOT_SYNC="$E2E_CHART_VERSION/Succeeded/$E2E_CHART_VERSION" STUB_COMPONENT_VERSION="$E2E_CHART_VERSION"
expect "engine_settle: settled" "$(E2E_INSTALL=root-app engine_settle | tr '\n' '|')" \
  "==> settle: keelson-root sync of chart $E2E_CHART_VERSION|==> settle: component Applications on chart $E2E_CHART_VERSION|==> settle: refresh of every Keelson Application|"
expect "engine_settle: asks for a refresh" "$(grep -c ' annotate applications.argoproj.io -l app.kubernetes.io/part-of=keelson argocd.argoproj.io/refresh=normal --overwrite' "$LOG")" 1
expect "engine_settle: a component on the old chart" "$(STUB_COMPONENT_VERSION=0.5.1 E2E_SETTLE_TIMEOUT=0m E2E_INSTALL=helm engine_settle 2>&1 || true)" \
  "e2e: FAIL: settle: no component Applications on chart $E2E_CHART_VERSION after 0m; still: keelson-profiles=0.5.1 "

# engine_diagnostics
expect "engine_diagnostics: prints the table" "$(engine_diagnostics "$tmp/diag")" "NAME SYNC"
expect "engine_diagnostics: files" "$(cd "$tmp/diag" && echo *)" "applications.txt applications.yaml argocd-application-controller.log"
expect "engine_diagnostics <names>" "$(engine_diagnostics "$tmp/diag" dex oauth2-proxy)" "NAME SYNC (named)"

# engine_cli.sh, for Python tests
app dex dex Synced Healthy >"$tmp/one.json"
expect "engine_cli.sh engine_status dex" "$(tests/e2e/lib/engine_cli.sh engine_status dex)" "dex dex ready 26.10.0 Synced/Healthy"
expect "engine_cli.sh refuses other functions" "$(tests/e2e/lib/engine_cli.sh fail 2>&1 || true)" \
  "e2e: FAIL: usage: engine_cli.sh <engine function> [args...] (got 'fail')"

if (( fails )); then echo "$fails test(s) failed" >&2; exit 1; fi
echo "all engine tests passed"
