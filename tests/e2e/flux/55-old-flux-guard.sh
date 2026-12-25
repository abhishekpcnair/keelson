#!/usr/bin/env bash
# scopes: core:helm@flux
# The old-Flux guard on a real API server (#429, ADR 0012 point 8): on a running install, a real `helm upgrade`
# and a real `helm install` with engine flux fail when the Kustomization CRD has no spec.ignore, as in Flux 2.8,
# and change nothing. The check swaps the CRD for a copy whose v1 schema lacks that property, and puts the
# original back on every exit. The copy keeps unknown fields of `spec`: without that, the API server would drop
# the stored spec.ignore of the running install at its next write, and the restore could not bring it back.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

crd=kustomizations.kustomize.toolkit.fluxcd.io
ns="$(engine_namespace)"
kinds="$crd,helmreleases.helm.toolkit.fluxcd.io,gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io"
want="gitops.engine: flux needs Flux 2.9 or newer: the Kustomization CRD in this cluster has no spec.ignore"
has_ignore='[.spec.versions[] | select(.name == "v1") | .schema.openAPIV3Schema.properties.spec.properties | has("ignore")] == [true]'
tmp="$(mktemp -d)"
swapped=0
restore() {   # three tries: a cluster left with the old CRD would break every later check
  if (( swapped )); then
    for _ in 1 2 3; do
      if kubectl replace -f "$tmp/crd.json" >/dev/null; then swapped=0; break; fi
      sleep 5
    done
    if (( swapped )); then   # keep the only copy of the original CRD
      echo "e2e: FAIL: could not restore CRD $crd: run kubectl replace -f $tmp/crd.json" >&2
      return
    fi
  fi
  rm -rf "$tmp"
}
on_exit restore
# state: what a failed helm call must not change, as two JSON documents: Helm's releases in every status (the
# default of helm list), and the spec of every Keelson Flux object.
state() {
  helm list -n "$ns" -o json | jq -c '[.[] | [.name, .revision, .status]] | sort'
  kubectl -n "$ns" get "$kinds" -l app.kubernetes.io/part-of=keelson -o json \
    | jq -S '[.items[] | {kind, name: .metadata.name, uid: .metadata.uid, generation: .metadata.generation, spec}]'
}
refused() {   # refused <upgrade|install> <release>: a real helm call fails with the guard's message
  local out
  if out="$(helm "$1" "$2" "$E2E_ROOT/charts/keelson" -n "$ns" -f "$tmp/values.yaml" 2>&1)"; then fail "helm $1 $2 passed on a CRD without spec.ignore"; fi
  grep -qF "$want" <<<"$out" || fail "helm $1 $2 failed without the guard's message: $(tail -n 5 <<<"$out")"
  log "helm $1 $2 is refused: $(grep -F "$want" <<<"$out" | tail -n 1)"
}

helm get values keelson -n "$ns" -o yaml >"$tmp/values.yaml"
kubectl get crd "$crd" -o json | jq 'del(.metadata.resourceVersion, .metadata.managedFields, .status)' >"$tmp/crd.json"
jq -e "$has_ignore" "$tmp/crd.json" >/dev/null || fail "CRD $crd has no spec.ignore before the check"
state >"$tmp/before.json"
jq -es '.[1][] | select(.kind == "Kustomization" and .spec.ignore)' "$tmp/before.json" >/dev/null || fail "no Keelson Kustomization has spec.ignore: the check would show nothing"

swapped=1
jq '(.spec.versions[] | select(.name == "v1") | .schema.openAPIV3Schema.properties.spec) |= (del(.properties.ignore) | .["x-kubernetes-preserve-unknown-fields"] = true)' \
  "$tmp/crd.json" | kubectl replace -f -
refused upgrade keelson
refused install keelson-second
state >"$tmp/during.json"
diff "$tmp/before.json" "$tmp/during.json" || fail "a refused helm call changed a release or a Flux object (diff above)"
log "nothing changed: $(head -n 1 "$tmp/during.json")"

kubectl replace -f "$tmp/crd.json"
swapped=0
kubectl get crd "$crd" -o json | jq -e "$has_ignore" >/dev/null || fail "CRD $crd has no spec.ignore after the restore"
engine_sync istio 300 || fail "reconcile of istio, which sets spec.ignore, failed after the restore"
kubectl -n "$ns" wait "$crd" -l app.kubernetes.io/part-of=keelson --for=condition=Ready --timeout=300s >/dev/null
state >"$tmp/after.json"
diff "$tmp/before.json" "$tmp/after.json" || fail "the restore lost a stored field of the install (diff above)"
log "old-Flux guard: OK ($(jq -s '[.[1][] | select(.kind == "Kustomization")] | length' "$tmp/after.json") Kustomizations Ready, every spec as before)"
