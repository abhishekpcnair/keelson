# ArgoCD setup for Keelson

Keelson renders ArgoCD Applications with sync waves. Two things make those waves actually order
the install: a health check for `Application` resources, and a parent ("root") Application.
Keelson never changes your `argocd-cm`. You apply the health checks yourself, once.

## Prerequisites

- ArgoCD with `resource.customizations.health.<group>_<kind>` keys in `argocd-cm`.
  Keelson tests with **ArgoCD v3.6.7**, the version `make kind-up` installs. Older versions are untested.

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

### Read the Application health message

The `Application` check writes a message that starts with the child's name and its phase.
An instance Application is named `<module>-<profile>`, so its message names the instance.

| When | Message |
|---|---|
| ArgoCD has not reported health yet | `istio: waiting for ArgoCD to report health` |
| Health is known | `istio: Degraded: Deployment istiod has 0 ready replicas` |
| A sync is running or terminating | `keelson-profiles: sync Running (resources Healthy): Retrying attempt #1` |
| The last sync failed | `pipelines: Degraded, last sync Failed: one or more objects failed to apply` |
| The last sync failed before ArgoCD reported health | `istio: waiting for health, last sync Failed: one or more objects failed to apply` |

The child's own message, or the sync operation's message, follows the phase after a colon, when there is one.
Only the message changes; the status follows the table above.
`make health-check` tests each form offline. The messages are not yet seen in the ArgoCD UI.
Each Application's **Troubleshooting** row in the ArgoCD UI links to [An Application is not Healthy](troubleshooting/applications.md), which explains each form.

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
    targetRevision: v0.5.2 # example: a Keelson release tag; never a branch
    helm:
      valuesObject:
        platform: kind             # only on Kind; leave it out on other clusters (default: generic)
  destination:
    server: https://kubernetes.default.svc
    namespace: argocd
  syncPolicy:
    automated: { prune: true, selfHeal: true }
```

> **Warning:** never set `gitops.engine: flux` in these values. ArgoCD would prune every Keelson Application, and Flux
> would take over the same workloads. This move is not supported, and nothing can stop it here: ArgoCD renders the chart
> without looking at the cluster. Choose the engine at install time. To use Flux, start from a new cluster: [Flux setup](flux.md).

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

## What ArgoCD never prunes

Every module Application syncs with `prune: true`: ArgoCD deletes an object that leaves the rendered
source. Keelson stops this for CRDs, PVCs and Namespaces ([ADR 0011](adr/0011-argocd-never-prunes-crds-and-pvcs.md),
#166, #289). Pruning a CRD deletes every resource of its kind. Pruning a PVC deletes its data. Pruning a
Namespace deletes every object in it, PVCs included.

The engine adds `argocd.argoproj.io/sync-options: Prune=false` to every CRD, PVC and Namespace that a
kustomize module ships. The module file's `keep` list names the kinds, for example `keep: [crds, pvcs]` for
Pipelines and `keep: [namespaces]` for `kubeflow-namespace`. `argocd.pruneProtection.crds`,
`argocd.pruneProtection.pvcs` and `argocd.pruneProtection.namespaces` (all `true`) turn it off.
The Model Registry PVC `metadata-postgres` keeps `Prune=false,Delete=false` when `pvcs` is `false` (#170).

**An override can replace the annotation.** The patch order is: translation patches, keep patches,
`afterKeep` patches (#170), then `appSpecOverride` patches. If an override patch
sets `argocd.argoproj.io/sync-options` on a CRD, PVC or Namespace, include `Prune=false` in the value, for example
`Replace=true,Prune=false`.

**A kept PVC or Namespace needs a manual delete.** ArgoCD skips it with the message `ignored (no prune)`. The
Application shows it as requiring a prune, and stays OutOfSync, until you delete it. A manual
`argocd app sync --prune` skips it too. A CRD is different: ArgoCD never puts its tracking annotation on a
CRD, so a CRD that leaves the source just drops out of its Application. It is kept all the same. From
ArgoCD's code it gets no `ignored (no prune)` message and causes no OutOfSync; the e2e test checks only
that it is kept. `Prune=false` guards it if a later ArgoCD version starts tracking CRDs
([ADR 0011, amendment #334](adr/0011-argocd-never-prunes-crds-and-pvcs.md#amendment-2026-12-17-334-how-crds-are-kept-today)). Example: after you switch Pipelines to `database.mode: external`
and load your dump into the new server, delete the old volume:

```bash
kubectl -n kubeflow delete pvc mysql-pv-claim
```

Deleting a kept Namespace deletes everything in it; move or back up its PVCs first.

Limits:

- **The annotation must be live first.** ArgoCD reads it from the live object. After an upgrade from
  v0.4, let every Application sync once before you change `appSpecOverride.source.path`.
- **Self-heal retries.** An Application with a kept PVC or Namespace stays OutOfSync, so self-heal starts a new
  sync after each backoff, for as long as the object is kept (the backoff caps at 300 s by default). In CI
  the gap tripled from 3 s up to that cap, then stayed at one sync every 300 s
  ([run 49905781512](https://github.com/abhishekpcnair/keelson/actions/runs/49905781512) and
  [run 49915341293](https://github.com/abhishekpcnair/keelson/actions/runs/49915341293), ArgoCD v3.6.3).
- **Not for Helm modules.** The `mlflow` chart has no value for PVC annotations (#290).
- **Only Namespaces that upstream ships.** A namespace that ArgoCD creates (`CreateNamespace=true`) is not
  tracked, so ArgoCD never prunes it anyway. `Prune=false` changes only the prune: deleting an Application
  with the resources finalizer still deletes the Namespaces it ships ([Uninstall](uninstall.md)).
- `Delete=false` is not set, except on the Model Registry PVC `metadata-postgres` (#170,
  [Hub](modules/hub.md#changing-or-removing-the-profile)). Deleting an Application with the resources
  finalizer still deletes its other PVCs ([Uninstall](uninstall.md)).

The Namespace limit is not yet verified end to end.

## Single sign-on

To log in to ArgoCD with the same identity provider as Kubeflow, see [ArgoCD single sign-on](guides/argocd-sso.md).
