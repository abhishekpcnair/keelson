#!/usr/bin/env bash
# SPIKE (#369), never merged: hack/kind-up.sh with Flux instead of Argo CD.
# Not a copy: it cuts kind-up.sh's section 4 (Argo CD) and section 5 (argocd-cm health) and runs the rest, so the
# cluster config, inotify checks, pre-pull, metrics-server and Workspace images stay the same.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
GEN="$ROOT/hack/.flux-up.gen.sh"
trap 'rm -f "$GEN"' EXIT
awk -v inst="$ROOT/hack/spike/flux-install.sh" '
  /^# 4\. ArgoCD, pinned/          { skip=1; cut++; print "source \"" inst "\"" }
  /^# 4b\. metrics-server/         { skip=0 }
  /^# 5\. Health customisations/   { skip=1; cut++ }
  /^# 6\. Next steps/              { exit }
  !skip                            { print }
  END { if (cut != 2) exit 3 }' "$ROOT/hack/kind-up.sh" >"$GEN" || { echo "flux-up: kind-up.sh changed shape" >&2; exit 1; }
! grep -nE '\$\{ARGOCD_VERSION|create namespace argocd|-n argocd ' "$GEN" || { echo "flux-up: Argo CD install left in the generated script" >&2; exit 1; }
bash "$GEN"
! kubectl get crd applications.argoproj.io >/dev/null 2>&1 || { echo "flux-up: this cluster has Argo CD" >&2; exit 1; }
echo "Kind cluster ready with Flux and no Argo CD"
