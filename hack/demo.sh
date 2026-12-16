#!/usr/bin/env bash
# make demo (#196): from a clone to a Kind cluster with Keelson, a running notebook and a finished
# pipeline run, in one command. Kind and development only. Safe to rerun.
#
# It only puts existing pieces together:
#   1. make kind-up (hack/kind-up.sh), then the kubectl context kind-$CLUSTER_NAME
#   2. the kind-core scenario through a root Application, with root_app_install from
#      tests/e2e/lib/root-app.sh (the E2E_INSTALL=root-app mode of tests/e2e/run.sh)
#   3. a wait for every Application to be Synced and Healthy, with progress output
#   4-7. upstream's test Profile, test Workspace and pipeline_v2_test.py from .cache/upstream/<tag>
#      (wrap, don't copy), as in tests/e2e/workspaces.sh and tests/e2e/pipelines.sh. It keeps them.
#      The run needs the gateway, so a background port-forward starts first (PID in
#      .cache/demo/port-forward.pid). It stays up after the script ends.
#   8. a banner with the URL, the login and where the notebook and the run are
#
# Usage: hack/demo.sh        run the demo
#        hack/demo.sh stop   stop the port-forward (make demo-stop); the cluster stays
# Environment: CLUSTER_NAME (keelson), DEMO_TIMEOUT (seconds to wait for Healthy, default 2700),
#              DEMO_WORKSPACE_TIMEOUT (seconds to wait for the Workspace, default 900).
# Not yet verified end to end.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../tests/e2e/lib.sh"
# shellcheck source=tests/e2e/lib/root-app.sh
source "$E2E_ROOT/tests/e2e/lib/root-app.sh"

DEMO_CACHE="${DEMO_CACHE:-$E2E_ROOT/.cache/demo}"
PF_PID_FILE="$DEMO_CACHE/port-forward.pid"
PROFILE=kubeflow-user-example-com    # the namespace of upstream's common/user-namespace/base
CONTEXT="kind-${CLUSTER_NAME:-keelson}"

# Kill the recorded PID only while it is still a port-forward: after a reboot, or after the forward died,
# the same PID can belong to another process of this user.
stop_port_forward() {
  local pid
  [[ -f "$PF_PID_FILE" ]] || return 0
  pid="$(cat "$PF_PID_FILE")"
  if [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$(ps -p "$pid" -o args= 2>/dev/null || true)" == *port-forward* ]]; then
    kill "$pid" 2>/dev/null || true
    log "Stopped the demo port-forward"
  fi
  rm -f "$PF_PID_FILE"
}
if [[ "${1:-}" == stop ]]; then
  stop_port_forward
  exit 0
fi
[[ "$GATEWAY_PORT" == 8080 ]] || fail "upstream's pipeline_v2_test.py uses localhost:8080; unset GATEWAY_PORT"

# 1. Cluster.
if grep -q '^doctor:' "$E2E_ROOT/Makefile"; then make -C "$E2E_ROOT" doctor; fi
make -C "$E2E_ROOT" kind-up
kubectl config use-context "$CONTEXT" >/dev/null || fail "no kubectl context $CONTEXT"

# 2. Install kind-core through a root Application, as tests/e2e/run.sh does with E2E_INSTALL=root-app.
for bin in kubectl helm python3 curl; do command -v "$bin" >/dev/null || fail "missing '$bin' on PATH"; done
mkdir -p "$E2E_CACHE" "$DEMO_CACHE"
[[ -x "$E2E_VENV/bin/python" ]] || python3 -m venv "$E2E_VENV"
"$E2E_VENV/bin/pip" install -q --disable-pip-version-check -r "$E2E_ROOT/tests/e2e/requirements.txt"
CHART="$E2E_ROOT/charts/keelson"
SCENARIO="$E2E_ROOT/tests/golden/kind-core/values.yaml"
ARGOCD_NS="$(py -c "import yaml,sys;print(yaml.safe_load(open(sys.argv[1]))['argocd']['namespace'])" "$CHART/values.yaml")"
kd() { kubectl --request-timeout=20s "$@"; }
if helm status keelson -n "$ARGOCD_NS" >/dev/null 2>&1; then
  fail "a Helm release 'keelson' exists (from make e2e?); the root Application cannot take it over. Run 'make kind-down' first."
fi
# The quickstart's root Application ("Install Keelson") manages the same children. Two automated roots would fight.
if kd -n "$ARGOCD_NS" get applications.argoproj.io keelson >/dev/null 2>&1; then
  fail "an Application 'keelson' exists (quickstart "Install Keelson"?); it manages the same Applications as keelson-root. Run 'make kind-down' first."
fi
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'if [[ -n "${E2E_REG_PF:-}" ]]; then kill "$E2E_REG_PF" 2>/dev/null; fi'
log "Installing Keelson (tests/golden/kind-core/values.yaml) through the root Application keelson-root"
root_app_install
expected="$(helm template keelson "$CHART" -n "$ARGOCD_NS" -f "$SCENARIO" | grep -c '^kind: Application$' || true)"
(( expected > 0 )) || fail "the chart rendered no Applications"

# 3. Wait with progress.
timeout_s="${DEMO_TIMEOUT:-2700}"
start=$SECONDS
while :; do
  read -r ready present < <({ kd -n "$ARGOCD_NS" get applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
    -o json 2>/dev/null || echo '{"items": []}'; } | py -c '
import json, sys
try:
    items = json.load(sys.stdin)["items"]
except ValueError:
    print(0, 0)
    sys.exit(0)
ok = [a for a in items if a.get("status", {}).get("sync", {}).get("status") == "Synced"
      and a.get("status", {}).get("health", {}).get("status") == "Healthy"]
print(len(ok), len(items))') || true
  ready="${ready:-0}"; present="${present:-0}"
  elapsed=$(( SECONDS - start ))
  log "$ready of $expected Applications Healthy ($present present), ${elapsed}s elapsed"
  (( ready == expected )) && break
  (( elapsed < timeout_s )) || fail "timed out after ${elapsed}s; see 'kubectl -n $ARGOCD_NS get applications.argoproj.io'"
  sleep 20
done

# 4. Profile: upstream's test Profile, as in docs/quickstart-kind.md "Make a profile namespace".
UPSTREAM="$(upstream_dir)"
wait_for() {   # wait_for <seconds> <what> <command...>; the same helper as tests/e2e/pipelines.sh
  local deadline=$(( SECONDS + $1 )) what="$2"; shift 2
  until "$@" >/dev/null 2>&1; do (( SECONDS < deadline )) || fail "timed out waiting for $what"; sleep 5; done
}
kubectl apply -k "$UPSTREAM/common/user-namespace/base" >/dev/null
wait_for 300 "ServiceAccount default-editor in $PROFILE" kubectl -n "$PROFILE" get serviceaccount default-editor
log "Profile namespace $PROFILE is ready"

# 5. Workspace: upstream's test JupyterLab. It is kept. Error is normal while the readiness probe waits.
# The wait is a short form of the one in tests/e2e/workspaces.sh.
kubectl apply -f "$UPSTREAM/tests/workspace.test.kubeflow-user-example-com.yaml" >/dev/null
ws_start=$SECONDS; state=""; last="-"
while (( SECONDS - ws_start < ${DEMO_WORKSPACE_TIMEOUT:-900} )); do
  state="$(kubectl -n "$PROFILE" get workspace test -o jsonpath='{.status.state}' 2>/dev/null || true)"
  [[ "$state" != "$last" ]] && log "Workspace test: ${state:-<none>} after $(( SECONDS - ws_start ))s" && last="$state"
  [[ "$state" == Running ]] && break
  sleep 10
done
if [[ "$state" != Running ]]; then
  kubectl -n "$PROFILE" get events --sort-by=.lastTimestamp 2>&1 | tail -15 >&2 || true
  fail "Workspace test is '${state:-<none>}', not Running: $(kubectl -n "$PROFILE" get workspace test \
    -o jsonpath='{.status.stateMessage}' 2>/dev/null || true). Events are above; see docs/modules/workspaces.md"
fi

# 6. Background port-forward that outlives this script. A rerun replaces the old one. This is
# port_forward_gateway from tests/e2e/lib.sh, but kept running after the script exits.
stop_port_forward
if curl -s -o /dev/null "http://localhost:$GATEWAY_PORT/"; then
  fail "port $GATEWAY_PORT is in use; stop the other port-forward (quickstart "Open the dashboard" or KEEP=1 make e2e)"
fi
svc="$(kubectl get svc -n istio-system -l app=istio-ingressgateway -o jsonpath='{.items[0].metadata.name}')"
nohup kubectl --context "$CONTEXT" port-forward -n istio-system "svc/$svc" "$GATEWAY_PORT:80" \
  >"$DEMO_CACHE/port-forward.log" 2>&1 &
echo $! >"$PF_PID_FILE"
disown
pf_ok=0
for _ in $(seq 30); do
  kill -0 "$(cat "$PF_PID_FILE")" 2>/dev/null || fail "port-forward exited: $(cat "$DEMO_CACHE/port-forward.log")"
  if curl -s -o /dev/null "http://localhost:$GATEWAY_PORT/"; then pf_ok=1; break; fi
  sleep 2
done
(( pf_ok )) || fail "gateway did not answer on localhost:$GATEWAY_PORT after 60s"

# 7. One pipeline run with upstream's pipeline_v2_test.py and the kfp version tests/e2e/pipelines.sh pins.
KFP_VERSION="$(sed -n 's/^KFP_VERSION="\([0-9.]*\)"$/\1/p' "$E2E_ROOT/tests/e2e/pipelines.sh")"
[[ -n "$KFP_VERSION" ]] || fail "could not read KFP_VERSION from tests/e2e/pipelines.sh"
wait_for 300 "Secret mlpipeline-minio-artifact in $PROFILE" kubectl -n "$PROFILE" get secret mlpipeline-minio-artifact
[[ -x "$DEMO_CACHE/kfp-venv/bin/python" ]] || python3 -m venv "$DEMO_CACHE/kfp-venv"
"$DEMO_CACHE/kfp-venv/bin/pip" install -q --disable-pip-version-check "kfp==$KFP_VERSION" "kfp-kubernetes==$KFP_VERSION"
log "Submitting one pipeline run in $PROFILE and waiting for it"
TOKEN="$(kubectl -n "$PROFILE" create token default-editor)"
"$DEMO_CACHE/kfp-venv/bin/python" "$UPSTREAM/tests/pipeline_v2_test.py" run_pipeline "$TOKEN" "$PROFILE" \
  || fail "the pipeline run did not succeed"

# 8. Banner.
cat <<EOF

  Keelson demo is ready (after $(( SECONDS ))s).

  Open      http://localhost:$GATEWAY_PORT
  Log in    user@example.com / 12341234   (static Kind user; never use it on a shared cluster)
  Notebook  http://localhost:$GATEWAY_PORT/workspaces/  namespace $PROFILE, workspace "test"
  Run       http://localhost:$GATEWAY_PORT/pipeline/#/runs  experiment "v2-pipeline-test"

  Stop the port-forward:  make demo-stop
  Delete the cluster:     make kind-down

EOF
