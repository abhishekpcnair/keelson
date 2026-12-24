# Keelson

**GitOps-first Kubeflow.** One Helm chart and one `values.yaml` render ArgoCD Applications. The Applications deploy the official Kubeflow manifests at a pinned tag. Keelson ships no forked templates and no forked images.

The pinned upstream release is listed in the [support matrix](support-matrix.md).

## Where to start

- New here? Follow the [Quickstart on Kind](quickstart-kind.md).
- Running in production? Read [ArgoCD setup](argocd.md) and the [AKS guide](guides/aks.md).
- Running Flux, not ArgoCD? Flux support is experimental. Read [Flux setup](flux.md).
- Choosing what to install? See [Modules](modules/README.md).
- Looking for a setting? See the [values reference](reference/values.md).
- Want to know why it works this way? Read the [architecture](design/0001-architecture.md).

## Example

Install through a root Application. It is one ArgoCD Application that renders the Keelson chart:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: keelson
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/abhishekpcnair/keelson
    path: charts/keelson
    targetRevision: v0.1.0 # a Keelson release tag or commit SHA; never a branch
  destination:
    server: https://kubernetes.default.svc
    namespace: argocd
  syncPolicy:
    automated: { prune: true, selfHeal: true }
```

ArgoCD then creates the module Applications in sync-wave order. See [ArgoCD setup](argocd.md#install-with-a-root-application-recommended).
A plain `helm install` also works, but it needs the [Istio sidecar](modules/pipelines.md#istio-sidecar) workaround.

The [README](https://github.com/abhishekpcnair/keelson#install) shows how to check the chart's signature.
