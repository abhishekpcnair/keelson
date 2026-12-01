#!/usr/bin/env bash
# Smoke test for the model-catalog module (#162), run by tests/e2e/run.sh after every
# Application is Synced and Healthy.
#
# 1. Deployment/model-catalog-server runs without the demo init container (its busybox image has
#    no tag, so keelson.translate.hub drops it) and without the --performance-metrics arg.
# 2. Upstream's own tests/model_catalog_test.sh from .cache/upstream/<tag>, unchanged
#    (CLAUDE.md rule 1: wrap, don't copy). It port-forwards svc/model-catalog to localhost:8082.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

UPSTREAM="$(upstream_dir)"
TEST="$UPSTREAM/tests/model_catalog_test.sh"
[[ -f "$TEST" ]] || fail "$TEST not found; run 'make upstream-cache'"

spec="$(kubectl -n kubeflow get deployment model-catalog-server -o json)" || fail "no Deployment model-catalog-server in kubeflow"
py -c '
import json, sys
s = json.load(sys.stdin)["spec"]["template"]["spec"]
init = [c["name"] for c in s.get("initContainers") or []]
args = [a for c in s["containers"] for a in c.get("args") or [] if a.startswith("--performance-metrics")]
if init or args:
    sys.exit(f"model-catalog-server still has init containers {init} or args {args}")
' <<<"$spec" || fail "the hub translation did not drop the demo init container"
log "model-catalog-server has no demo init container"

kubectl -n kubeflow rollout status deployment/model-catalog-server --timeout=300s >/dev/null \
  || fail "model-catalog-server did not roll out"
log "Running upstream tests/model_catalog_test.sh"
bash "$TEST" || fail "upstream tests/model_catalog_test.sh failed"
log "model-catalog: PASS"
