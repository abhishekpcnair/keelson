#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/kserve_art.sh (#223). Run by `make rules`; needs no cluster.
# A kubectl function stands in for the cluster: FAKE_IMAGE is the controller image, FAKE_RTV the
# defaulted runtimeVersion, FAKE_REJECT=1 makes the dry run fail.
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh   # fail
# shellcheck source=tests/e2e/lib/kserve_art.sh
source tests/e2e/lib/kserve_art.sh
failures=0

kubectl() {
  case "$*" in
    *"get deployment kserve-controller-manager"*) printf '%s' "$FAKE_IMAGE" ;;
    "create --dry-run=server"*)
      cat >/dev/null
      echo x >> "$CALLS"
      if (( $(wc -l < "$CALLS") <= ${FAKE_UNREACHABLE:-0} )); then
        echo "Error from server (InternalError): Internal error occurred: failed calling webhook \"inferenceservice.kserve-webhook-server.validator\": ${FAKE_CAUSE:-context deadline exceeded}" >&2
        return 1
      fi
      [[ "${FAKE_REJECT:-0}" == 1 ]] && { echo 'admission webhook denied the request' >&2; return 1; }
      printf '%s' "$FAKE_RTV" ;;
    *) echo "unexpected kubectl $*" >&2; return 1 ;;
  esac
}

CALLS="$(mktemp)"; trap 'rm -f "$CALLS"' EXIT
export KSERVE_ART_TRIES=4 KSERVE_ART_DELAY=0

# check <name> <want: pass|fail> <image> <runtimeVersion> [reject]
check() {
  local got=fail
  : > "$CALLS"
  (FAKE_IMAGE="$3" FAKE_RTV="$4" FAKE_REJECT="${5:-0}" kserve_art_default_check ns >/dev/null 2>&1) && got=pass
  if [[ "$got" == "$2" ]]; then echo "ok   $1"; else echo "FAIL $1: got $got, want $2"; failures=$((failures + 1)); fi
}

check "matching tag passes" pass kserve/kserve-controller:v0.21.0 v0.21.0
check "latest fails" fail kserve/kserve-controller:v0.21.0 latest
check "other tag fails" fail kserve/kserve-controller:v0.21.0 v0.20.0
check "missing runtimeVersion fails" fail kserve/kserve-controller:v0.21.0 ""
check "rejected dry run fails" fail kserve/kserve-controller:v0.21.0 v0.21.0 1
check "missing controller image fails" fail "" ""
check "controller latest fails" fail kserve/kserve-controller:latest latest
check "controller from another repository fails" fail ghcr.io/x/kserve-controller:v0.21.0 v0.21.0

# #351: retry only a webhook that could not be called, at most KSERVE_ART_TRIES times.
calls() { wc -l < "$CALLS" | tr -d ' '; }
FAKE_UNREACHABLE=2 check "webhook timeout twice, then an answer, passes" pass kserve/kserve-controller:v0.21.0 v0.21.0
[[ "$(calls)" == 3 ]] || { echo "FAIL two timeouts: $(calls) calls, want 3"; failures=$((failures + 1)); }
FAKE_UNREACHABLE=9 check "webhook timeout on every try fails" fail kserve/kserve-controller:v0.21.0 v0.21.0
[[ "$(calls)" == 4 ]] || { echo "FAIL every try: $(calls) calls, want 4 (KSERVE_ART_TRIES)"; failures=$((failures + 1)); }
FAKE_UNREACHABLE=1 FAKE_CAUSE='dial tcp 10.96.0.1:443: connect: connection refused' \
  check "connection refused is retried" pass kserve/kserve-controller:v0.21.0 v0.21.0
FAKE_UNREACHABLE=1 FAKE_CAUSE='read tcp 10.0.0.1:443: read: connection reset by peer' \
  check "connection reset is retried" pass kserve/kserve-controller:v0.21.0 v0.21.0
msg="$(: > "$CALLS"; FAKE_UNREACHABLE=9 FAKE_IMAGE=kserve/kserve-controller:v0.21.0 FAKE_RTV=v0.21.0 kserve_art_default_check ns 2>&1)" || true
[[ "$msg" == *"after 4 tries"* ]] || { echo "FAIL give-up message: $msg"; failures=$((failures + 1)); }
FAKE_UNREACHABLE=1 FAKE_CAUSE='no endpoints available for service "kserve-webhook-server-service"' \
  check "no endpoints is retried" pass kserve/kserve-controller:v0.21.0 v0.21.0
check "a denied dry run is not retried" fail kserve/kserve-controller:v0.21.0 v0.21.0 1
[[ "$(calls)" == 1 ]] || { echo "FAIL denial: $(calls) calls, want 1"; failures=$((failures + 1)); }
FAKE_UNREACHABLE=1 FAKE_CAUSE='x509: certificate signed by unknown authority' \
  check "another webhook error is not retried" fail kserve/kserve-controller:v0.21.0 v0.21.0
[[ "$(calls)" == 1 ]] || { echo "FAIL other error: $(calls) calls, want 1"; failures=$((failures + 1)); }
note="$(: > "$CALLS"; FAKE_UNREACHABLE=1 FAKE_IMAGE=kserve/kserve-controller:v0.21.0 FAKE_RTV=v0.21.0 kserve_art_default_check ns 2>/dev/null)" || true
[[ "$note" == *"note KServe's webhook answered the ART dry run on try 2"* ]] \
  || { echo "FAIL no retry note: $note"; failures=$((failures + 1)); }

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
