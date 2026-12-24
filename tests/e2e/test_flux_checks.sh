#!/usr/bin/env bash
# Offline tests for tests/e2e/flux_checks.sh (#394, #395). Needs no cluster. Run: tests/e2e/test_flux_checks.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
export FLUX_CHECKS_DIR="$tmp/flux"
mkdir "$FLUX_CHECKS_DIR"

fails=0
# expect <name> <got> <want>
expect() {
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; fails=$((fails + 1)); fi
}
# checks <scope>: the runner's output and exit code
checks() { local r=0; E2E_SCOPE="$1" tests/e2e/flux_checks.sh 2>&1 || r=$?; echo "rc=$r"; }
# check <file> <scopes line or -> <exit code>
check() {
  { echo '#!/usr/bin/env bash'; [[ "$2" == - ]] || echo "$2"; echo "echo \"ran $1\"; exit $3"; } >"$FLUX_CHECKS_DIR/$1"
  chmod +x "$FLUX_CHECKS_DIR/$1"
}

# #395: a scope with no check fails. A green job must mean that a check ran.
expect "no check file fails" "$(checks core:helm@flux)" "e2e: FAIL: no Flux check ran for core:helm@flux: add a '# scopes:' line that names it to a check in tests/e2e/flux/ (0 skipped)
rc=1"
# Every Flux scope that CI runs (PR_FLUX and PUSH_FLUX in hack/e2e_matrix.py) has a real check. Read, not run: a check needs a cluster.
for scope in $(python3 -c 'import sys; sys.path.insert(0, "hack"); import e2e_matrix as m; print(*m.PR_FLUX, *m.PUSH_FLUX)'); do
  expect "a real check names $scope" "$(grep -lE "^# scopes:.* $scope( |\$)" tests/e2e/flux/*.sh | wc -l | awk '{print ($1 > 0) ? "yes" : "no"}')" yes
done
# A scope with no check runs none of the real files, but the runner still reads each one's mode and header.
expect "every real check is executable and names its scopes" \
  "$(unset FLUX_CHECKS_DIR; checks none@flux | grep -E 'not executable|header line')" ""
expect "a scope that is not a Flux scope" "$(checks core:helm)" \
  "e2e: FAIL: E2E_SCOPE must be a Flux scope like core:helm@flux, got 'core:helm'
rc=1"
expect "no scope" "$(checks "")" "e2e: FAIL: E2E_SCOPE must be a Flux scope like core:helm@flux, got ''
rc=1"

check 20-profiles.sh "# scopes: profiles:helm@flux" 0
check 10-all.sh "# scopes:  core:helm@flux profiles:helm@flux  " 0
echo "not a check" >"$FLUX_CHECKS_DIR/README.md"
expect "runs in name order, skips another scope's check" "$(checks core:helm@flux)" "RUN 10-all.sh
ran 10-all.sh
SKIP 20-profiles.sh: it is for profiles:helm@flux, not core:helm@flux
==> Flux checks for core:helm@flux: 1 ran, 1 skipped
rc=0"
expect "both run for their scope" "$(checks profiles:helm@flux | grep -c '^RUN ')" 2
# A scope must match a whole word: tls:helm@flux is not in "mtls:helm@flux".
check 30-word.sh "# scopes: mtls:helm@flux" 0
expect "a scope matches a whole word" "$(checks tls:helm@flux | grep 30-word)" "SKIP 30-word.sh: it is for mtls:helm@flux, not tls:helm@flux"
expect "no check for the scope fails, with checks for other scopes there (#395)" "$(checks tls:helm@flux | tail -n 2)" \
  "e2e: FAIL: no Flux check ran for tls:helm@flux: add a '# scopes:' line that names it to a check in tests/e2e/flux/ (3 skipped)
rc=1"

check 15-bad.sh "# scopes: core:helm@flux" 3
check 40-later.sh "# scopes: core:helm@flux" 0
expect "a failed check fails the run, after the later checks ran" "$(checks core:helm@flux | grep -v '^SKIP')" "RUN 10-all.sh
ran 10-all.sh
RUN 15-bad.sh
ran 15-bad.sh
RUN 40-later.sh
ran 40-later.sh
e2e: FAIL: Flux checks failed for core:helm@flux: 15-bad.sh
rc=1"
rm "$FLUX_CHECKS_DIR/15-bad.sh"

check 50-no-scopes.sh - 0
expect "a check without a scopes line fails the run" "$(checks core:helm@flux | tail -n 2)" \
  "e2e: FAIL: 50-no-scopes.sh has no '# scopes: <scope>...' header line
rc=1"
rm "$FLUX_CHECKS_DIR/50-no-scopes.sh"
check 05-not-executable.sh "# scopes: core:helm@flux" 0
chmod -x "$FLUX_CHECKS_DIR/05-not-executable.sh"
expect "a check that is not executable fails the run" "$(checks core:helm@flux)" \
  "e2e: FAIL: 05-not-executable.sh is not executable (chmod +x)
rc=1"

if (( fails )); then echo "$fails test(s) failed" >&2; exit 1; fi
echo "all Flux check runner tests passed"
