# ArgoCD setup for Keelson

Keelson renders ArgoCD Applications with sync waves. Two things make those waves actually order
the install: a health check for `Application` resources, and a parent ("root") Application.
Keelson never changes your `argocd-cm`. You apply the health checks yourself, once.

## Prerequisites

- ArgoCD with `resource.customizations.health.<group>_<kind>` keys in `argocd-cm`.
  Keelson tests with **ArgoCD v3.6.2**, the version `make kind-up` installs. Older versions are untested.

## Apply the health checks

```sh
kubectl -n argocd patch configmap argocd-cm --type merge \
  --patch-file hack/argocd/argocd-cm-health.yaml
```

This adds two checks:

| Resource | Healthy | Progressing | Suspended | Degraded |
|---|---|---|---|---|
| `argoproj.io/Application` | child app is Healthy and its sync operation has ended | no health yet, or a sync operation is running or terminating, including retries (#163) | child app is Suspended, and no sync operation is running | child app is Degraded, and no sync operation is running |
| `kubeflow.org/Workspace` | `state: Running` | `Pending`, `Terminating`, `Unknown`, or no state yet | `Paused` | `Error` (shows `stateMessage`) |

> **Warning:** the `Application` check applies to **every** app-of-apps on this ArgoCD, not only Keelson.
> Parent apps will wait for their child Applications to become Healthy. This is the behaviour ArgoCD
> had before v1.8 ([argo-cd#3781](https://github.com/argoproj/argo-cd/issues/3781)).
> A parent also waits while a child's sync operation is running, including retries. A child whose sync
> never ends holds its parent's wave until you run `argocd app terminate-op <child>`. ArgoCD has no sync
> timeout by default. Keelson's own children retry for about 30 minutes, then fail.

On Kind, `make kind-up` applies the file for you.

Other Kubeflow resources get no check. ArgoCD's default is used: Healthy once applied.

| Resource | Why there is no check |
|---|---|
| `kubeflow.org/Profile` | Upstream never stores a usable condition. The profile controller (`kubeflow/dashboard` `v2.0.1`) writes its condition with a plain update, but the CRD has a status subresource, so the API server drops it. It also never sets `ProfileSucceed`. A check would never turn Healthy. See [#33](https://github.com/abhishekpcnair/keelson/issues/33). |
| `PodDefault`, `WorkspaceKind`, `Viewer`, `ScheduledWorkflow` | Their status has no reliable health signal. |

## Install with a root Application (recommended)

Sync waves on Applications only take effect when a parent Application syncs them.
Point one Application at the Keelson chart, at a pinned release:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: keelson
  namespace: argocd
spec:
  project: default                 # the keelson AppProject only allows upstream sources
  source:
    repoURL: https://github.com/abhishekpcnair/keelson
    path: charts/keelson
    targetRevision: v0.4.0 # example: a Keelson release tag; never a branch
    helm:
      valuesObject:
        platform: kind             # only on Kind; leave it out on other clusters (default: generic)
  destination:
    server: https://kubernetes.default.svc
    namespace: argocd
  syncPolicy:
    automated: { prune: true, selfHeal: true }
```

The first Keelson release is `v0.1.0`. Use a release tag or a commit SHA for `targetRevision`.
To upgrade, change `targetRevision` ([Upgrade](upgrade.md)). To remove Keelson, see [Uninstall](uninstall.md).

With a plain `helm install`, ArgoCD creates every Application at once. They still converge,
because each Application retries with backoff, but nothing waits for the waves.

## Sync waves

The AppProject is at wave `-1000`. Modules follow these bands (design §6):

| Wave | Modules |
|---|---|
| -100 | cert-manager |
| -90 | cert-manager-kubeflow |
| -80 | istio-crds, istio-namespace, kubeflow-namespace |
| -70 | istio |
| -60 | oauth2-proxy, dex |
| -55 | keelson-tls (only with `tls.issuer: selfsigned` or `letsencrypt`) |
| -50 | kubeflow-roles, kubeflow-istio-resources |
| 0 | dashboard (planned) |
| 10 | profiles (planned) |
| 20 | pipelines, workspaces (planned) |
| 29 | cluster-local-gateway (opt-in, ADR 0008) |
| 30+ | other v0.2 modules |
| 40 | katib (opt-in) |
| 50 | mlflow: one Application `mlflow-<profile>` per profile with `mlflow.enabled` (ADR 0009) |
| 55 | keelson-mlflow (the MLflow routes; only when a profile has `mlflow.enabled`) |

A per-profile module (ADR 0009) renders one Application per instance, all at the module's wave. Each has the label `keelson.io/instance: <profile>` next to `keelson.io/module`. List one module's instances with:

```bash
kubectl -n argocd get applications -l keelson.io/module=mlflow
```

A module's wave must be higher than the wave of every module in its `dependsOn`. Rendering fails otherwise:

```
module dex (wave -70) depends on istio (wave -70): its wave must be higher
```

## Single sign-on

To log in to ArgoCD with the same identity provider as Kubeflow, see [ArgoCD single sign-on](guides/argocd-sso.md).
