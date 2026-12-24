#!/usr/bin/env bash
# kubectl for upstream's kserve_test.sh, first on its PATH (#265; tests/e2e/kserve.sh links it as "kubectl").
# Upstream deletes isvc-sklearn right after test 2b, so nothing can ask its host route after the script.
# This runs kserve_host_route_probe just before that one delete, writes the result to a file, and then
# runs the real kubectl. Every other command goes straight to the real kubectl. Upstream's script is unchanged.
set -uo pipefail
if [[ "${*:1:3}" == "delete inferenceservice isvc-sklearn" ]]; then
  # shellcheck source=tests/e2e/lib/kserve_classify.sh
  source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/kserve_classify.sh"
  kubectl() { "$KSERVE_SHIM_KUBECTL" "$@"; }   # not this file again
  kserve_host_route_probe "$KSERVE_SHIM_STDOUT" "$KSERVE_SHIM_NS" "${KSERVE_INGRESS_HOST_PORT:-localhost:8080}" >"$KSERVE_SHIM_ROUTE" 2>&1
fi
exec "$KSERVE_SHIM_KUBECTL" "$@"
