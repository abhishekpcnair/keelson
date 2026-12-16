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
      [[ "${FAKE_REJECT:-0}" == 1 ]] && { echo 'admission webhook denied the request' >&2; return 1; }
      printf '%s' "$FAKE_RTV" ;;
    *) echo "unexpected kubectl $*" >&2; return 1 ;;
  esac
}

# check <name> <want: pass|fail> <image> <runtimeVersion> [reject]
check() {
  local got=fail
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

(( failures == 0 )) || { echo "$failures case(s) failed"; exit 1; }
