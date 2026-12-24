#!/usr/bin/env bash
# scopes: core:helm@flux
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
source tests/e2e/docs_lib.sh
doc_flux_cli
snap() {
  kubectl get deployments,statefulsets,persistentvolumeclaims,namespaces,profiles.kubeflow.org,customresourcedefinitions -A \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.namespace}/{.metadata.name} {.metadata.uid}{"\n"}{end}' | sort
}
access() { kubectl -n kubeflow-user-example-com get rolebindings.rbac.authorization.k8s.io,authorizationpolicies.security.istio.io -o name | sort; }
( bash -c "$(doc_block Install sh 3)" & pid=$!; sleep 8; curl -s -o /dev/null -w 'gateway answers HTTP %{http_code}\n' http://localhost:8080/ || true; pkill -P $pid || true; kill $pid || true ) 2>&1
kubectl delete profiles.kubeflow.org kubeflow-user-example-com --ignore-not-found --timeout=300s   # a smoke test made it
kubectl wait --for=delete namespace/kubeflow-user-example-com --timeout=300s || true
doc_block "Add a user" yaml 1 > values.yaml
start=$SECONDS; doc_run "Add a user" 1; echo "both profile releases Ready after $((SECONDS - start))s"
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io -o jsonpath='{range .items[*]}{.metadata.name}: installFailures={.status.installFailures} failures={.status.failures}{"\n"}{end}'
kubectl -n flux-system get ocirepositories.source.toolkit.fluxcd.io,gitrepositories.source.toolkit.fluxcd.io
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io,gitrepositories.source.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson -o name
doc_run "If you wrap the chart yourself" 1
doc_run "If something is not Ready" 1
echo "ACCESS before"; access | tee /tmp/a1
snap > /tmp/s1
doc_run "Remove Keelson" 1
kubectl -n flux-system wait --for=delete helmreleases.helm.toolkit.fluxcd.io,kustomizations.kustomize.toolkit.fluxcd.io --all --timeout=180s || true
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io
sleep 60
snap > /tmp/s2
echo "UNINSTALL: $(wc -l </tmp/s1) objects before (deployments, statefulsets, PVCs, namespaces, profiles, CRDs), missing or replaced after: $(comm -23 /tmp/s1 /tmp/s2 | wc -l)"
cut -d/ -f1 /tmp/s1 | sort | uniq -c
comm -23 /tmp/s1 /tmp/s2
echo "ACCESS after"; access
[ -z "$(comm -23 /tmp/s1 /tmp/s2)" ]
! access | grep -q bob
echo "DOCS PROOF OK"
