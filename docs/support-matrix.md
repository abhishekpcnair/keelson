# Support matrix

What Keelson is tested with. Anything not listed here is untested.
What each e2e run has proven, module by module, is in the [verification ledger](verification.md).

| Item | Supported | Where it comes from |
|---|---|---|
| Kubeflow | `26.10.0` (`appVersion` in `Chart.yaml`) | `upstream.manifestsRef` in `values.yaml` |
| Kubernetes | The version that upstream CI tests at that tag: Kind node image `v1.37.0` | `tests/install_KinD_create_KinD_cluster_install_kustomize.sh` in kubeflow/manifests, read by `hack/kind-up.sh` |
| ArgoCD | `v3.6.2` or newer. CI tests `v3.6.7`; use the newest v3.6 patch release. | `ARGOCD_VERSION` in `hack/kind-up.sh` ([ADR 0003](adr/0003-kind-bootstrap-installs-argocd.md)) |
| Flux, instead of ArgoCD (**experimental**, from Keelson v0.6.0) | `v2.10` only. CI tests `v2.10.2` on Kubernetes `v1.37.0` | `FLUX_VERSION` in `hack/kind-up.sh` ([ADR 0012](adr/0012-flux-engine.md), [Flux setup](flux.md)) |
| Helm | `v4.x` (CI uses `v4.3.2`) | `.github/workflows/` |
| MLflow (per-profile, optional) | chart `3.19.0`, image `ghcr.io/mlflow/mlflow:v3.19.0-full` | `charts/keelson/modules/mlflow.yaml` ([ADR 0005](adr/0005-helm-sources-for-non-kubeflow-charts.md)) |
| kind (for local runs) | `v0.33.0` or newer | `KIND_VERSION` in upstream's Kind script |

## Platforms

| Platform | Status |
|---|---|
| Kind | Tested in CI (`e2e` workflow). |
| AKS | Manual checklist in [`release-checklist.md`](release-checklist.md). **Not yet validated.** It is a check after a release, not a gate for a tag. |

## Policy

Keelson supports the current and the previous upstream Kubeflow release ([design §13](design/0001-architecture.md)).
For the alpha releases, only the current release (`26.10.0`) is supported.
