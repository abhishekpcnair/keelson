#!/usr/bin/env bash
# Offline test for hack/lib/rollout_diagnostics.sh (#145) with a stub kubectl.
# Run: hack/test_kind_up_diagnostics.sh
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
# stub: rollout status fails for any name with "bad" in it; get -o go-template prints the selector
# (empty for "noselector"); describe echoes its selector; get events prints 60 numbered lines.
args="$*"
case "$args" in
  *"rollout status"*bad*) echo "error: deployment \"bad\" exceeded its progress deadline" >&2; exit 1 ;;
  *"rollout status"*) echo "rolled out"; exit 0 ;;
  *noselector*go-template*) exit 0 ;;
  *go-template*) printf 'app.kubernetes.io/name=bad,tier=cache,' ;;
  *"describe pod -l "*) echo "Name: bad-pod selector=${args##*-l }" ;;
  *"get events"*) for i in $(seq 1 60); do echo "event-$i"; done ;;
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

# A failed rollout returns non-zero, prints and writes describe pod (with the workload's selector)
# and the last 50 events.
rc=0; err=$(rollout_or_diagnose argocd deployment.apps/bad 1s 2>&1 >/dev/null) || rc=$?
(( rc == 1 )) || fail "a failed rollout should return the rollout's exit code 1, got $rc"
d="$tmp/diag/describe-pod-bad.txt"; e="$tmp/diag/events.txt"
[ -s "$d" ] || fail "missing describe-pod-bad.txt"
grep -q 'describe pod -l app.kubernetes.io/name=bad,tier=cache$' "$d" || fail "describe uses the wrong selector: $(head -n1 "$d")"
grep -q 'selector=app.kubernetes.io/name=bad,tier=cache' "$d" || fail "describe output missing"
[ "$(grep -c '^event-' "$e")" = 50 ] || fail "events.txt should hold the last 50 events"
grep -qx 'event-60' "$e" && ! grep -qx 'event-10' "$e" || fail "events.txt should hold the newest events"
echo "$err" | grep -q 'rollout of deployment.apps/bad in namespace argocd failed' || fail "no error line on stderr"
echo "$err" | grep -q 'selector=app.kubernetes.io/name=bad' || fail "describe not printed on stderr"
echo "$err" | grep -qx 'event-60' || fail "events not printed on stderr"

# No readable selector: fall back to the name label.
rc=0; rollout_or_diagnose kube-system deployment/bad-noselector 1s >/dev/null 2>&1 || rc=$?
(( rc != 0 )) || fail "a failed rollout should fail"
grep -q 'describe pod -l app.kubernetes.io/name=bad-noselector$' "$tmp/diag/describe-pod-bad-noselector.txt" \
  || fail "fallback selector not used"
echo "test_kind_up_diagnostics: ok"
