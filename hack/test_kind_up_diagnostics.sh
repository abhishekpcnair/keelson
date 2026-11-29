#!/usr/bin/env bash
# Offline test for hack/lib/rollout_diagnostics.sh (#145) with a stub kubectl.
# Run: hack/test_kind_up_diagnostics.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
# stub: every call must go through k() (--context kind-test). rollout status fails for any name
# with "bad" in it; get -o go-template prints the selector (empty for "noselector", exit 1 for
# "selfail"); describe echoes what it describes; get events -A prints 60 numbered lines.
[ "${1:-} ${2:-}" = "--context kind-test" ] || { echo "stub kubectl: called without --context kind-test: $*" >&2; exit 2; }
args="$*"
case "$args" in
  *"rollout status"*bad*) echo "error: deployment \"bad\" exceeded its progress deadline" >&2; exit 1 ;;
  *"rollout status"*) echo "rolled out"; exit 0 ;;
  *noselector*go-template*) exit 0 ;;
  *selfail*go-template*) echo "error: the server could not find the requested resource" >&2; exit 1 ;;
  *go-template*) printf 'app.kubernetes.io/name=bad,tier=cache,' ;;
  *"describe pod -l "*) echo "Name: bad-pod selector=${args##*-l }" ;;
  *describe*) echo "Workload: ${args##* } Conditions: ProgressDeadlineExceeded" ;;
  *"get events -A"*) for i in $(seq 1 60); do echo "event-$i"; done ;;
  *"get events --sort-by=.metadata.creationTimestamp"*) echo "ns-event FailedScheduling" ;;
  *) echo "stub kubectl: unexpected args: $args" >&2; exit 2 ;;
esac
STUB
chmod +x "$tmp/bin/kubectl"
export PATH="$tmp/bin:$PATH"
k() { kubectl --context kind-test "$@"; }
export KIND_UP_DIAG="$tmp/diag"
# shellcheck source=hack/lib/rollout_diagnostics.sh
source hack/lib/rollout_diagnostics.sh
fail() { echo "FAIL: $*"; exit 1; }

# A good rollout returns 0 and writes nothing.
rollout_or_diagnose argocd deployment.apps/good 1s >/dev/null 2>&1 || fail "a good rollout should pass"
[ ! -e "$tmp/diag" ] || fail "a good rollout should write no diagnostics"

# A failed rollout returns non-zero, prints and writes describe (workload and pods, with the
# workload's selector), the last 50 events and the namespace's events.
rc=0; err=$(rollout_or_diagnose argocd deployment.apps/bad 1s 2>&1 >/dev/null) || rc=$?
(( rc == 1 )) || fail "a failed rollout should return the rollout's exit code 1, got $rc"
d="$tmp/diag/describe-pod-bad.txt"; e="$tmp/diag/events.txt"; n="$tmp/diag/events-argocd.txt"
[ -s "$d" ] || fail "missing describe-pod-bad.txt"
grep -q 'describe pod -l app.kubernetes.io/name=bad,tier=cache$' "$d" || fail "describe uses the wrong selector: $(cat "$d")"
grep -q 'selector=app.kubernetes.io/name=bad,tier=cache' "$d" || fail "describe pod output missing"
grep -q 'Workload: deployment.apps/bad Conditions' "$d" || fail "describe of the workload missing"
[ "$(grep -c '^event-' "$e")" = 50 ] || fail "events.txt should hold the last 50 events"
grep -qx 'event-60' "$e" && ! grep -qx 'event-10' "$e" || fail "events.txt should hold the newest events"
grep -q 'ns-event FailedScheduling' "$n" || fail "events-argocd.txt missing the namespace's events"
echo "$err" | grep -q 'rollout of deployment.apps/bad in namespace argocd failed (exit 1)' || fail "no error line on stderr"
echo "$err" | grep -q "are in $tmp/diag" || fail "error line should name the diagnostics directory"
echo "$err" | grep -q 'selector=app.kubernetes.io/name=bad' || fail "describe not printed on stderr"
echo "$err" | grep -qx 'event-60' || fail "events not printed on stderr"
echo "$err" | grep -q 'ns-event FailedScheduling' || fail "namespace events not printed on stderr"

# No readable selector (empty output, or the get fails): fall back to the name label.
for wl in bad-noselector bad-selfail; do
  rc=0; rollout_or_diagnose kube-system "deployment/$wl" 1s >/dev/null 2>&1 || rc=$?
  (( rc == 1 )) || fail "$wl: a failed rollout should return 1, got $rc"
  grep -q "describe pod -l app.kubernetes.io/name=$wl\$" "$tmp/diag/describe-pod-$wl.txt" \
    || fail "$wl: fallback selector not used"
done

# KIND_UP_DIAG can't be created (a regular file is in the way, even for root): use a temp dir.
touch "$tmp/blocker"
mkdir "$tmp/tmpdir"
rc=0; err=$(KIND_UP_DIAG="$tmp/blocker/diag" TMPDIR="$tmp/tmpdir" \
  rollout_or_diagnose argocd deployment.apps/bad 1s 2>&1 >/dev/null) || rc=$?
(( rc == 1 )) || fail "unwritable dir: should return the rollout's exit code 1, got $rc"
echo "$err" | grep -q "are in $tmp/tmpdir/" || fail "unwritable dir: should name the temp dir: $(head -n1 <<<"$err")"
ls "$tmp"/tmpdir/*/describe-pod-bad.txt >/dev/null 2>&1 || fail "unwritable dir: nothing written to the temp dir"

# Neither KIND_UP_DIAG nor a temp dir can be written: still print everything and return 1.
rc=0; err=$(KIND_UP_DIAG="$tmp/blocker/diag" TMPDIR="$tmp/blocker" \
  rollout_or_diagnose argocd deployment.apps/bad 1s 2>&1 >/dev/null) || rc=$?
(( rc == 1 )) || fail "nowhere to write: should return the rollout's exit code 1, got $rc"
echo "$err" | grep -q "could not be written to $tmp/blocker/diag" || fail "nowhere to write: no notice on stderr"
echo "$err" | grep -q 'selector=app.kubernetes.io/name=bad' || fail "nowhere to write: describe not printed"
echo "$err" | grep -qx 'event-60' || fail "nowhere to write: events not printed"

# Same under set -euo pipefail in a new shell, as kind-up.sh runs it: no early exit, rc is kept.
rc=0; err=$(KIND_UP_DIAG="$tmp/blocker/diag" TMPDIR="$tmp/blocker" bash -c '
  set -euo pipefail
  k() { kubectl --context kind-test "$@"; }
  source hack/lib/rollout_diagnostics.sh
  rollout_or_diagnose argocd deployment.apps/bad 1s >/dev/null
  echo unreachable >&2' 2>&1) || rc=$?
(( rc == 1 )) || fail "set -e: should exit with the rollout's code 1, got $rc"
echo "$err" | grep -q 'rollout of deployment.apps/bad' || fail "set -e: error line lost"
echo "$err" | grep -qx 'event-60' || fail "set -e: events lost"
! echo "$err" | grep -q unreachable || fail "set -e: a failed rollout should stop the script"
echo "test_kind_up_diagnostics: ok"
