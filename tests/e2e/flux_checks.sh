#!/usr/bin/env bash
# The Flux follow-on checks of one e2e scope (#394, ADR 0012 point 12). hack/e2e_matrix.py adds this
# script to the follow-on checks of every "@flux" scope; it runs after `make e2e`, on the same cluster.
# It runs every tests/e2e/flux/*.sh in name order. A check says which scopes it is for in a header
# line: "# scopes: <scope> [<scope>...]" (tests/e2e/flux/README.md). For each check it prints
# "RUN <check>" or "SKIP <check>: <reason>". Every check for the scope runs, also after a failure.
# With no check file it prints "no Flux checks yet" and passes.
#
# Usage: E2E_SCOPE=core:helm@flux tests/e2e/flux_checks.sh
# Environment:
#   E2E_SCOPE        the scope that ran, as the release matrix names it (required)
#   FLUX_CHECKS_DIR  where the checks are (default tests/e2e/flux; for the offline test)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

scope="${E2E_SCOPE:-}"
[[ "$scope" == *@flux ]] || fail "E2E_SCOPE must be a Flux scope like core:helm@flux, got '$scope'"
dir="${FLUX_CHECKS_DIR:-$E2E_ROOT/tests/e2e/flux}"
[[ -d "$dir" ]] || fail "$dir is not a directory"

shopt -s nullglob
checks=("$dir"/*.sh)
if (( ${#checks[@]} == 0 )); then
  log "no Flux checks yet"
  exit 0
fi
ran=0 failed=()
for check in "${checks[@]}"; do
  name="${check##*/}"
  # Fail closed: a check that cannot run, or that names no scope, would pass without a word.
  [[ -x "$check" ]] || fail "$name is not executable (chmod +x)"
  scopes="$(sed -nE 's/^# scopes:[[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1/p' "$check" | head -n 1)"
  [[ -n "$scopes" ]] || fail "$name has no '# scopes: <scope>...' header line"
  if [[ " $scopes " != *" $scope "* ]]; then
    echo "SKIP $name: it is for $scopes, not $scope"
    continue
  fi
  echo "RUN $name"
  ran=$(( ran + 1 ))
  "$check" || failed+=("$name")
done
if (( ${#failed[@]} )); then
  fail "Flux checks failed for $scope: ${failed[*]}"
fi
# #395 makes ran == 0 a failure, once every Flux scope has a check.
log "Flux checks for $scope: $ran ran, $(( ${#checks[@]} - ran )) skipped"
