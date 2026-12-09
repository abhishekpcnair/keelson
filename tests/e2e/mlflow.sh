#!/usr/bin/env bash
# Smoke test for the mlflow module (#161, ADR 0009), run by tests/e2e/run.sh after every
# Application is Synced and Healthy (MODULES=mlflow). Forwards the gateway to localhost:8080,
# then runs tests/e2e/mlflow.py. On failure, mlflow.py prints the pod state, logs and the
# AuthorizationPolicies of each MLflow namespace, and the API server's MLflow log lines.
# mlflow.py also checks the Pipelines link (#220), so it runs in a venv with kfp, pinned to the
# KFP_VERSION of tests/e2e/pipelines.sh (one pin, read from there).
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

[[ "$GATEWAY_PORT" == 8080 ]] || fail "mlflow.py and upstream's dex_login_test.py use localhost:8080; unset GATEWAY_PORT"
KFP_VERSION="$(sed -n 's/^KFP_VERSION="\([0-9.]*\)".*/\1/p' "$E2E_ROOT/tests/e2e/pipelines.sh")"
[[ -n "$KFP_VERSION" ]] || fail "no KFP_VERSION in tests/e2e/pipelines.sh"

port_forward_gateway
VENV="$(mktemp -d)"
cleanup() { rm -rf "$VENV"; }
on_exit cleanup
python3 -m venv "$VENV"
"$VENV/bin/pip" install --quiet "kfp==$KFP_VERSION" "kfp-kubernetes==$KFP_VERSION"
log "Running tests/e2e/mlflow.py (kfp $KFP_VERSION)"
"$VENV/bin/python" "$E2E_ROOT/tests/e2e/mlflow.py"
log "mlflow: OK"
