#!/usr/bin/env bash
# Smoke test for the mlflow module (#161, ADR 0009), run by tests/e2e/run.sh after every
# Application is Synced and Healthy (MODULES=mlflow). Forwards the gateway to localhost:8080,
# then runs tests/e2e/mlflow.py. On failure, mlflow.py prints the pod state, logs and the
# AuthorizationPolicies of each MLflow namespace.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

[[ "$GATEWAY_PORT" == 8080 ]] || fail "mlflow.py and upstream's dex_login_test.py use localhost:8080; unset GATEWAY_PORT"

port_forward_gateway
log "Running tests/e2e/mlflow.py"
py "$E2E_ROOT/tests/e2e/mlflow.py"
log "mlflow: OK"
