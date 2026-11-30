# Keelson

**GitOps-first Kubeflow.** One Helm chart and one `values.yaml` render ArgoCD Applications. The Applications deploy the official Kubeflow manifests at a pinned tag. Keelson ships no forked templates and no forked images.

Target upstream: Kubeflow Community Distribution **26.10.0**.

## Where to start

- New here? Follow the [Quickstart on Kind](quickstart-kind.md).
- Running in production? Read [ArgoCD setup](argocd.md) and the [AKS guide](guides/aks.md).
- Choosing what to install? See [Modules](modules/README.md).
- Looking for a setting? See the [values reference](reference/values.md).
- Want to know why it works this way? Read the [architecture](design/0001-architecture.md).

## Example

Install the chart into a cluster that already runs ArgoCD:

```sh
helm install keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.1.0
```

The [README](https://github.com/abhishekpcnair/keelson#install) shows how to check the signature first.
