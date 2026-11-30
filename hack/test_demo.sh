#!/usr/bin/env bash
# Offline test for hack/demo.sh (#196): the stop path and what the demo reads from other files.
# Needs no cluster. Run: hack/test_demo.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'kill "${pid:-}" "${other:-}" 2>/dev/null || true; rm -rf "$tmp"' EXIT
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=1; fi; }

# 1. stop kills the recorded port-forward and removes the PID file. A stand-in process whose
#    command line says port-forward plays the kubectl port-forward.
bash -c 'exec -a kubectl-port-forward-test sleep 300' & pid=$!
sleep 0.2
echo "$pid" >"$tmp/port-forward.pid"
DEMO_CACHE="$tmp" hack/demo.sh stop >/dev/null
sleep 0.2
check "stop kills the recorded port-forward" '! kill -0 "$pid" 2>/dev/null'
check "stop removes the PID file" '[[ ! -e "$tmp/port-forward.pid" ]]'

# 1b. A PID file that points at another process (PID reuse after a reboot) leaves it running.
sleep 300 & other=$!
echo "$other" >"$tmp/port-forward.pid"
DEMO_CACHE="$tmp" hack/demo.sh stop >/dev/null
sleep 0.2
check "stop leaves a process that is not a port-forward" 'kill -0 "$other" 2>/dev/null'
check "stop removes the stale PID file" '[[ ! -e "$tmp/port-forward.pid" ]]'
kill "$other" 2>/dev/null || true

# 2. A second stop, with no PID file, is a no-op that exits 0 (rerun-safe).
check "stop without a PID file exits 0" 'DEMO_CACHE="$tmp" hack/demo.sh stop >/dev/null'

# 3. The demo reads the kfp pin from tests/e2e/pipelines.sh with this exact line shape.
check "pipelines.sh has a KFP_VERSION=\"x.y.z\" line" "grep -Eq '^KFP_VERSION=\"[0-9.]+\"\$' tests/e2e/pipelines.sh"

# 4. The upstream fixtures the demo applies are in the pinned cache (skipped when it is absent).
tag="$(python3 -c "import yaml;print(yaml.safe_load(open('charts/keelson/values.yaml'))['upstream']['manifestsRef'])")"
up=".cache/upstream/$tag"
if [[ -d "$up" ]]; then
  for f in common/user-namespace/base/kustomization.yaml tests/workspace.test.kubeflow-user-example-com.yaml tests/pipeline_v2_test.py; do
    check "upstream $f exists" "[[ -f '$up/$f' ]]"
  done
else
  echo "skip upstream fixtures: $up not fetched"
fi
exit "$fails"
