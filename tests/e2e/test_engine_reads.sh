#!/usr/bin/env bash
# Engine state is read only through tests/e2e/lib/engine.sh (#383). This test fails when a file under
# tests/e2e/ reads ArgoCD Applications or the ArgoCD namespace variable directly, unless it is the
# adapter (lib/engine_argocd.sh), the adapter's test, a guard check (flux/50-engine-guard.sh, flux/60-helmrelease.sh), or a file listed in lib/argocd_only.txt. It
# also fails when a listed file no longer has such a read: then remove its line. Markdown is not checked.
# It knows the full resource name anywhere, and the short names (applications, application, apps, app)
# after a verb that starts the line or is quoted, or on a line with a kubectl call. A command split over several lines with only
# a short name in it is not found. Then it checks itself on a scratch tree.
# Usage: tests/e2e/test_engine_reads.sh [repository root]   (default: this repository, plus the self-check)
set -euo pipefail
self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
cd "${1:-$(dirname "$0")/../..}"
list=tests/e2e/lib/argocd_only.txt
sep="[]\"', ]"   # between words, in shell and in a Python argument list
short="$sep+(applications?|apps?)([]\"',/);|&> ]|\$)"   # also "get apps; then" and "get apps|wc -l" (#391)
pattern="applications?\.([a-z0-9]+\.)?argoproj\.io|ARGOCD_NS"
pattern+="|(^|[^\`a-z])(kubectl|kd)[(\"', ][^|;&\`]*$short"   # after a backtick it is prose, not a call
pattern+="|(^ *|[\"'])(get|patch|annotate|label|delete|describe|edit|wait|watch)[\"']?,?$short"
allowed="tests/e2e/lib/engine_argocd.sh tests/e2e/test_engine_argocd.sh tests/e2e/test_engine_reads.sh $list"
# The engine-change guard check (#397) reads no engine state: it plants a fake Application on a Flux cluster.
allowed+=" tests/e2e/flux/50-engine-guard.sh tests/e2e/flux/60-helmrelease.sh"   # step 4 of the second does the same (#441)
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
(( $# == 0 )) || exit 0

# Self-check: each line alone in a file that is not listed. "read" lines must fail, "fine" lines pass.
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "$self")/lib.sh"
tmp="$(mktemp -d)"
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
mkdir -p "$tmp/tests/e2e/lib"
echo 'kubectl get applications.argoproj.io' >"$tmp/tests/e2e/listed.sh"
echo tests/e2e/listed.sh >"$tmp/$list"
while IFS='|' read -r want line; do
  printf '%s\n' "$line" >"$tmp/tests/e2e/case.sh"
  got=fine
  "$self" "$tmp" >/dev/null 2>&1 || got="read"
  if [[ "$got" == "$want" ]]; then echo "ok   $want: $line"; else echo "FAIL $line: taken as '$got', want '$want'"; fails=$((fails + 1)); fi
done <<'CASES'
read|kubectl get applications dex
read|kubectl -n argocd get application/dex -o yaml
read|kubectl get application.argoproj.io dex
read|kubectl get applications.v1alpha1.argoproj.io
read|kd -n "$ns" get apps
read|kubectl -n argocd patch --type merge app dex -p "$p"
read|x = kubectl("-n", NS, "get", "applications", "dex")
read|subprocess.run(["kubectl", "annotate", "app", name])
read|    "get", "application",
read|  get applications dex -o json
read|ns="$ARGOCD_NS"
read|if kubectl get apps; then
read|kubectl -n argocd get applications|wc -l
read|kubectl get app&
read|kd get apps>"$tmp/apps.txt"
read|  get apps; then
fine|engine_status dex
fine|kubectl -n auth get pods -l app=dex
fine|kubectl -n "$NS" get sparkapplications.sparkoperator.k8s.io
fine|kubectl kustomize "$UP/applications/kserve/kserve"
fine|# `kubectl get applications -o json` returns them
fine|kubectl get deployments.apps
fine|kubectl get deployments.apps; then
fine|kubectl -n auth get pods -l app=dex|wc -l
fine|kubectl get pods; echo apps
CASES
if (( fails )); then echo "$fails problem(s)" >&2; exit 1; fi
