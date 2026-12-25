#!/usr/bin/env bash
# scopes: core:helm@flux
# The engine-change guard on a real API server (#397, ADR 0012 point 8): Helm with engine flux must fail when
# Keelson's ArgoCD Applications are in the cluster, for an upgrade and for a new release. Every helm call is
# a server-side dry run: nothing is installed. The check plants a stub Application CRD and one Application
# (no ArgoCD runs here) and removes both. The Application is in a namespace that argocd.namespace does not
# name: the guard looks in every namespace (#429). A root Application is not guarded and not tested here.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

crd=applications.argoproj.io
app_ns=keelson-guard-check   # not argocd.namespace (argocd): ArgoCD may run anywhere
ns="$(engine_namespace)"
want="ArgoCD already manages Keelson in this cluster (Application guard-check in namespace $app_ns)"

# Only ever delete what this script made.
[[ -z "$(kubectl get crd "$crd" --ignore-not-found -o name)" ]] || fail "CRD $crd exists: this check needs a cluster without ArgoCD"
[[ -z "$(kubectl get namespace "$app_ns" --ignore-not-found -o name)" ]] || fail "namespace $app_ns exists: this check makes and deletes it"
values="$(mktemp)"
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -f "$values"; kubectl delete crd "$crd" --ignore-not-found --timeout=60s; kubectl delete namespace "$app_ns" --ignore-not-found --timeout=60s'
helm get values keelson -n "$ns" -o yaml >"$values"

# dry_run <upgrade|install> <release>: the output, both streams, with helm's exit code
dry_run() { helm "$1" "$2" "$E2E_ROOT/charts/keelson" -n "$ns" -f "$values" --dry-run=server 2>&1; }
passes() {   # passes <case>: the upgrade renders
  local out
  out="$(dry_run upgrade keelson)" || fail "$1: helm upgrade must pass, got: $(tail -n 5 <<<"$out")"
  grep -q '^kind: Kustomization$' <<<"$out" || fail "$1: helm upgrade rendered no Kustomization"
  log "$1: helm upgrade passes"
}
refused() {   # refused <upgrade|install> <release>: helm fails with the guard's message
  local out
  if out="$(dry_run "$1" "$2")"; then fail "helm $1 $2 passed although a Keelson Application exists"; fi
  grep -qF "$want" <<<"$out" || fail "helm $1 $2 failed without the guard's message: $(tail -n 5 <<<"$out")"
  log "helm $1 $2 is refused: $(grep -F "$want" <<<"$out" | tail -n 1)"
}

passes "no ArgoCD CRD"
kubectl apply -f - <<YAML
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: $crd
spec:
  group: argoproj.io
  scope: Namespaced
  names: {kind: Application, listKind: ApplicationList, plural: applications, singular: application}
  versions:
    - name: v1alpha1
      served: true
      storage: true
      schema:
        openAPIV3Schema: {type: object, x-kubernetes-preserve-unknown-fields: true}
YAML
kubectl wait --for=condition=Established "crd/$crd" --timeout=60s
kubectl create namespace "$app_ns"
kubectl apply -f - <<YAML
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: guard-check
  namespace: $app_ns
YAML
passes "an Application that is not Keelson's"
kubectl -n "$app_ns" label "$crd/guard-check" app.kubernetes.io/part-of=keelson
refused upgrade keelson
refused install keelson-second
log "engine-change guard: OK"
