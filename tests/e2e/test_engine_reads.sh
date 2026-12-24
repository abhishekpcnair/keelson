#!/usr/bin/env bash
# Engine state is read only through tests/e2e/lib/engine.sh (#383). This test fails when a file under
# tests/e2e/ reads ArgoCD Applications or the ArgoCD namespace variable directly, unless it is the
# adapter (lib/engine_argocd.sh), the adapter's test, or a file listed in lib/argocd_only.txt. It
# also fails when a listed file no longer has such a read: then remove its line. Markdown is not checked.
# Usage: tests/e2e/test_engine_reads.sh [repository root]   (default: this repository)
set -euo pipefail
cd "${1:-$(dirname "$0")/../..}"
list=tests/e2e/lib/argocd_only.txt
pattern='applications\.argoproj''\.io|ARGOCD''_NS'   # split, so this file has no read itself
allowed="tests/e2e/lib/engine_argocd.sh tests/e2e/test_engine_argocd.sh $list"
found="$(grep -rlE --exclude='*.md' --exclude-dir=__pycache__ "$pattern" tests/e2e | LC_ALL=C sort || true)"
listed="$(grep -v '^#' "$list" | LC_ALL=C sort)"
fails=0
for f in $found; do
  [[ " $allowed " == *" $f "* ]] || grep -qxF "$f" <<<"$listed" \
    || { echo "FAIL $f reads engine objects directly: use lib/engine.sh (tests/e2e/README.md, Engine interface)"; grep -nE "$pattern" "$f" | sed 's/^/     /'; fails=$((fails + 1)); }
done
for f in $listed; do
  grep -qxF "$f" <<<"$found" || { echo "FAIL $f is in $list but has no direct read (or is gone): remove its line"; fails=$((fails + 1)); }
done
if (( fails )); then echo "$fails problem(s)" >&2; exit 1; fi
echo "ok   no direct engine read outside the adapter and the $(wc -l <<<"$listed" | tr -d ' ') files in $list"
