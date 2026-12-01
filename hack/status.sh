#!/usr/bin/env bash
# make status (#213): a read-only summary of the Keelson Applications on the current kube context.
# Works on any cluster with ArgoCD and kubectl, not only Kind. It only reads: one `kubectl get`.
#
# It lists the Applications labelled app.kubernetes.io/part-of=keelson by sync wave, with sync
# status, health and the phase of the last sync operation. For each Application with a known
# problem it prints a KSN code and its docs link (docs/troubleshooting/codes.md).
# hack/app_status.py classifies and formats; this script prints the codes.
#
# Usage: hack/status.sh
# Environment: ARGOCD_NS  namespace of the Applications (default argocd)
# Exit code: 0 all Synced and Healthy; 1 a problem (a code is printed) or kubectl failed;
#            2 nothing wrong yet, but some Applications are still in progress.
# Not yet verified end to end.
set -euo pipefail
HACK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=hack/lib/ksn.sh
source "$HACK/lib/ksn.sh"
ARGOCD_NS="${ARGOCD_NS:-argocd}"
SELECTOR=app.kubernetes.io/part-of=keelson

for bin in kubectl python3; do
  command -v "$bin" >/dev/null || { echo "error: missing '$bin' on PATH" >&2; exit 1; }
done

err="$(mktemp)"; trap 'rm -f "$err"' EXIT
if ! json="$(kubectl --request-timeout=20s -n "$ARGOCD_NS" get applications.argoproj.io -l "$SELECTOR" -o json 2>"$err")"; then
  echo "error: cannot list Applications in namespace $ARGOCD_NS: $(tr '\n' ' ' <"$err")" >&2
  exit 1
fi
report="$(python3 "$HACK/app_status.py" <<<"$json")" || exit 1

context="$(kubectl config current-context 2>/dev/null || echo unknown)"
echo "Keelson Applications in namespace $ARGOCD_NS (context $context)"

# code_for <kind> <name> <detail>: one line per problem. Each kind's code is documented in codes.md.
code_for() {
  case "$1" in
    error)       ksn KSN-006 "$2: ArgoCD reports an error: $3" ;;
    sync-failed) ksn KSN-007 "$2: the sync failed: $3" ;;
    degraded)    ksn KSN-008 "$2: $3" ;;
    out-of-sync) ksn KSN-009 "$2: not in sync: $3" ;;
    *)           printf '%s: unknown problem %s: %s' "$2" "$1" "$3" ;;
  esac
}

ok=0 progress=0 problem=0 printed=0
while IFS=$'\t' read -r tag a b c; do
  case "$tag" in
    T) printf '%s\n' "$a" ;;
    P) (( printed )) || { echo; echo "Problems:"; printed=1; }
       printf '  %s\n' "$(code_for "$a" "$b" "$c")" ;;
    S) ok="$a" progress="$b" problem="$c" ;;
  esac
done <<<"$report"

total=$(( ok + progress + problem ))
if (( total == 0 )); then
  echo "error: $(ksn KSN-005 "no Applications labelled $SELECTOR in namespace $ARGOCD_NS")" >&2
  exit 1
fi
echo
echo "$total Applications: $ok Synced and Healthy, $progress in progress, $problem with a problem."
if (( problem > 0 )); then exit 1; fi
if (( progress > 0 )); then echo "Run 'make status' again in a minute."; exit 2; fi
exit 0
