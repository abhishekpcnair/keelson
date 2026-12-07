#!/usr/bin/env bash
# Check the argocd-cm health scripts offline against tests/health/*.yaml.
# Each fixture's first line is `# expected: <Healthy|Progressing|Degraded|Suspended|Missing|Unknown>`.
# An optional second line `# expected-message: <text>` must match the MESSAGE line exactly (#214).
# Expected messages must be single-line; `# expected-message:` on any other line fails the fixture.
# Needs the argocd CLI v3.6.3, the ARGOCD_VERSION pin in hack/kind-up.sh (ARGOCD env var, else `argocd` on PATH,
# else .cache/bin/argocd). See CONTRIBUTING.md.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CM="$ROOT/hack/argocd/argocd-cm-health.yaml"
ARGOCD="${ARGOCD:-$(command -v argocd || echo "$ROOT/.cache/bin/argocd")}"
[[ -x "$ARGOCD" ]] || { echo "argocd CLI v3.6.3 not found; see CONTRIBUTING.md"; exit 1; }

err="$(mktemp)"; out="$(mktemp)"
trap 'rm -f "$err" "$out"' EXIT
show_err() { grep -v '"level":"info"' "$err" | sed 's/^/     /' || true; }

fail=0 n=0
for f in "$ROOT"/tests/health/*.yaml; do
  want="$(sed -n '1s/^# expected: *//p' "$f")"
  if sed -n '1p;3,$p' "$f" | grep -q '^# expected-message:'; then
    echo "FAIL $(basename "$f"): '# expected-message:' must be on line 2"; fail=1; n=$((n + 1)); continue
  fi
  has_msg=0; want_msg=""
  if sed -n '2p' "$f" | grep -q '^# expected-message:'; then
    has_msg=1; want_msg="$(sed -n '2s/^# expected-message: *//p' "$f")"
  fi
  [[ -n "$want" ]] || { echo "FAIL $(basename "$f"): missing '# expected:' first line"; fail=1; continue; }
  : >"$err"
  rc=0
  KUBECONFIG=/dev/null "$ARGOCD" admin settings resource-overrides health "$f" --argocd-cm-path "$CM" >"$out" 2>"$err" || rc=$?
  got="$(sed -n 's/^STATUS: *//p' "$out")"
  got_msg="$(sed -n 's/^MESSAGE: *//p' "$out")"
  n=$((n + 1))
  if (( rc != 0 )); then
    # A non-zero exit fails the fixture even when a STATUS line matches.
    echo "FAIL $(basename "$f"): argocd exited $rc"; fail=1; show_err
  elif [[ "$got" == "$want" ]] && (( has_msg == 1 )) && [[ "$got_msg" != "$want_msg" ]]; then
    echo "FAIL $(basename "$f"): message want '$want_msg', got '${got_msg}'"; fail=1
  elif [[ "$got" == "$want" ]]; then
    if (( has_msg == 1 )); then echo "ok   $(basename "$f"): $got, $got_msg"; else echo "ok   $(basename "$f"): $got"; fi
  else
    echo "FAIL $(basename "$f"): want $want, got ${got:-<nothing>}"; fail=1
    # Show the CLI's own errors (for example a Lua error), without its info-level log lines.
    show_err
  fi
done
echo "health-check: $n fixture(s), $([[ $fail == 0 ]] && echo 'all passed' || echo 'FAILURES')"
exit $fail
