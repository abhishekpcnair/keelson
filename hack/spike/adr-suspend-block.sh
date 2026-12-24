kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson -o name \
  | xargs -r -n1 kubectl -n flux-system patch --type merge -p '{"spec":{"suspend":true}}'
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson \
  -o custom-columns=NAME:.metadata.name,SUSPEND:.spec.suspend
