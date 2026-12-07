#!/usr/bin/env bash
# Offline test for hack/status.sh (#213) with a stub kubectl that prints tests/status/*.json.
# It also checks that status.sh only reads: the stub fails on any verb but get and config.
# Codes are matched by their lower-case docs anchor, so this file names no code (make error-codes).
# Run: hack/test_status.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
# stub: STUB_FIXTURE is the JSON to print; STUB_FAIL=1 fails the get like an unreachable cluster.
# STUB_NAMESPACES: the namespaces with istio-injection=enabled; STUB_PODS: the pod list (#277);
# STUB_PODS_FAIL=1 refuses the pod read like missing RBAC; STUB_NS_FAIL=1 fails the namespace read
# with no message on stderr.
echo "$*" >>"$STUB_LOG"
case "$*" in
  "config current-context") echo kind-test ;;
  "--request-timeout=20s -n ${STUB_NS:-argocd} get applications.argoproj.io -l app.kubernetes.io/part-of=keelson -o json")
    [[ "${STUB_FAIL:-0}" == 1 ]] && { echo "The connection to the server localhost:8080 was refused" >&2; exit 1; }
    cat "$STUB_FIXTURE" ;;
  "--request-timeout=20s get namespaces -l istio-injection=enabled -o jsonpath={.items[*].metadata.name}")
    [[ "${STUB_NS_FAIL:-0}" == 1 ]] && exit 1
    printf '%s' "${STUB_NAMESPACES-kubeflow kubeflow-system}" ;;
  "--request-timeout=20s get pods -A --field-selector=status.phase=Running -o json")
    [[ "${STUB_PODS_FAIL:-0}" == 1 ]] && { echo 'Error from server (Forbidden): pods is forbidden: User "dev" cannot list resource "pods"' >&2; exit 1; }
    cat "${STUB_PODS:-tests/status/pods-ok.json}" ;;
  *) echo "stub kubectl: unexpected args: $*" >&2; exit 2 ;;
esac
STUB
chmod +x "$tmp/bin/kubectl"
export PATH="$tmp/bin:$PATH" STUB_LOG="$tmp/calls.log"
fails=0
# run <fixture>: sets rc and out (stdout and stderr).
run() { : >"$STUB_LOG"; rc=0; out="$(STUB_FIXTURE="tests/status/$1" hack/status.sh 2>&1)" || rc=$?; }
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; echo "$out" | sed 's/^/     /'; fails=1; fi; }
has() { grep -qF -- "$1" <<<"$out"; }

run healthy.json
check "all Synced and Healthy exits 0" '(( rc == 0 ))'
check "summary counts" 'has "3 Applications: 3 Synced and Healthy, 0 in progress, 0 with a problem."'
check "no problems section" '! has "Problems:"'
check "names the namespace and context" 'has "Keelson Applications in namespace argocd (context kind-test)"'
check "sidecars checked, none missing" 'has "Istio sidecars in 2 namespaces: 0 Deployments without one."'

run progress.json
check "in progress only exits 2" '(( rc == 2 ))'
check "asks to run again" 'has "Run '\''make status'\'' again in a minute."'

run mixed.json
check "a problem exits 1" '(( rc == 1 ))'
check "table row by wave" 'has "-100  cert-manager      Synced     Healthy      Succeeded  ok"'
check "error condition code" 'has "dex: ArgoCD reports an error: ComparisonError:" && has "(docs: docs/troubleshooting/codes.md#ksn-006)"'
check "failed sync code" 'has "pipelines: the sync failed: last sync Failed:" && has "#ksn-007)"'
check "degraded code" 'has "workspaces: Degraded: Deployment/workspaces-controller" && has "#ksn-008)"'
check "out-of-sync code" 'has "dashboard: not in sync: OutOfSync/Healthy" && has "#ksn-009)"'
check "four problem lines" '(( $(grep -c "(docs: docs/troubleshooting/codes.md#ksn-" <<<"$out") == 4 ))'
check "summary with problems" 'has "7 Applications: 1 Synced and Healthy, 2 in progress, 4 with a problem."'

run empty.json
check "no Applications exits 1 with its code" '(( rc == 1 )) && has "no Applications labelled app.kubernetes.io/part-of=keelson in namespace argocd" && has "#ksn-005)"'

STUB_NS=kf ARGOCD_NS=kf run healthy.json
check "ARGOCD_NS picks the namespace" '(( rc == 0 )) && has "in namespace kf"'

STUB_FAIL=1 run healthy.json
check "kubectl failure exits 1 and shows its error" '(( rc == 1 )) && has "cannot list Applications in namespace argocd: The connection to the server"'

# Pods without the Istio sidecar (#277).
STUB_PODS=tests/status/pods-missing.json run healthy.json
check "missing sidecar exits 1" '(( rc == 1 ))'
check "one line per Deployment with its namespace" 'has "kubeflow/ml-pipeline-ui: running pods have no istio-proxy sidecar; restart: kubectl -n kubeflow rollout restart deployment/ml-pipeline-ui" && has "kubeflow-system/katib-controller:" && has "#ksn-010)"'
check "two sidecar lines, nothing else" '(( $(grep -c "#ksn-" <<<"$out") == 2 )) && has "Problems:" && has "Istio sidecars in 2 namespaces: 2 Deployments without one."'
check "never restarts" '! grep -q rollout "$STUB_LOG"'

STUB_PODS=tests/status/pods-missing.json run mixed.json
check "sidecar lines after Application problems" '(( rc == 1 )) && (( $(grep -c "#ksn-" <<<"$out") == 6 )) && (( $(grep -c "^Problems:" <<<"$out") == 1 ))'

STUB_PODS=tests/status/pods-missing.json STUB_NAMESPACES=kubeflow run healthy.json
check "only labelled namespaces count" '(( rc == 1 )) && has "kubeflow/ml-pipeline-ui:" && ! has "katib-controller" && has "Istio sidecars in 1 namespace: 1 Deployment without one."'

STUB_PODS_FAIL=1 run healthy.json
check "pod read refused: not checked, exit from Applications" '(( rc == 0 )) && has "pods not checked: Error from server (Forbidden): pods is forbidden"'
STUB_PODS_FAIL=1 run progress.json
check "pod read refused keeps exit 2" '(( rc == 2 )) && has "pods not checked:"'

STUB_NS_FAIL=1 run healthy.json
check "namespace read fails silently: not checked" '(( rc == 0 )) && has "pods not checked: kubectl get namespaces failed with no message" && ! has "Istio sidecars in" && ! grep -q "get pods" "$STUB_LOG"'

printf '{"kind": "Status", "status": "Failure"}\n' >"$tmp/status.json"
STUB_PODS="$tmp/status.json" run progress.json
check "bad pod list: not checked, summary printed, exit from Applications" '(( rc == 2 )) && has "pods not checked: sidecar_check: stdin is not a pod list" && has "Applications:" && has "Run '\''make status'\'' again"'

STUB_NAMESPACES="" run healthy.json
check "no injected namespace: not checked" '(( rc == 0 )) && has "pods not checked: no namespace is labelled istio-injection=enabled" && ! grep -q "get pods" "$STUB_LOG"'

STUB_PODS=tests/status/pods-missing.json run mixed.json
check "read-only: only get and config current-context" '! grep -vE "^(--request-timeout=20s (-n argocd )?get |config current-context$)" "$STUB_LOG"'
exit "$fails"
