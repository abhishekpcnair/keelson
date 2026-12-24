# An Application is not Healthy

With `gitops.engine: flux`, go to [Under Flux](#under-flux).

Every Keelson Application links here from its **Troubleshooting** row in the ArgoCD UI.
Its **Docs** row links the module's page, and **Stability** is [its level](../modules/README.md#stability).

## Read the health message

With the Keelson health checks applied ([ArgoCD setup](../argocd.md#apply-the-health-checks)),
a parent Application, such as the root Application of a root-app install, shows a message for each child.
A child installed without a parent (plain `helm install`) shows ArgoCD's own health instead. It starts with the child's name and its phase.
An instance Application is named `<module>-<profile>`.

| When | Message |
|---|---|
| ArgoCD has not reported health yet | `istio: waiting for ArgoCD to report health` |
| Health is known | `istio: Degraded: Deployment istiod has 0 ready replicas` |
| A sync is running or terminating | `keelson-profiles: sync Running (resources Healthy): Retrying attempt #1` |
| The last sync failed | `pipelines: Degraded, last sync Failed: one or more objects failed to apply` |
| The last sync failed before ArgoCD reported health | `istio: waiting for health, last sync Failed: one or more objects failed to apply` |

The text after the phase comes from ArgoCD: the child's own message, or the sync operation's message.

`waiting for ...` and `sync Running` are normal during an install. `Degraded` names the resource that is not ready.
`last sync Failed` means ArgoCD could not apply the manifests; the text says why.

## Look deeper

List every Keelson Application with its sync and health status, then show one Application's details:

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
kubectl -n argocd describe applications.argoproj.io pipelines
```

`make status` shows the same list by sync wave, with an [error code](codes.md) for each known problem, for example
[KSN-007](codes.md#ksn-007-the-last-sync-of-an-application-failed) (the last sync failed) and
[KSN-008](codes.md#ksn-008-an-application-is-degraded) (an Application is Degraded).

## When it is an error code

- `make e2e` stops with [KSN-004](codes.md#ksn-004-applications-did-not-become-synced-and-healthy-in-time)
  when Applications are not Synced and Healthy in time. Its message lists each one that is not ready.
- On Kind, low inotify limits ([KSN-001](codes.md#ksn-001-inotify-limits-are-too-low)) make many
  Applications stay Progressing or Degraded. Check them first.

## Under Flux

With `gitops.engine: flux` (experimental) there are no Applications. A kustomize module is a Kustomization. `keelson-profiles`,
`keelson-profiles-access` and `keelson-tls` are HelmReleases. `make status` does not read them. List them all:

```sh
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson
```

Use your `gitops.flux.namespace` if it is not `flux-system`. Then read the conditions of one object:

```sh
kubectl -n flux-system describe kustomizations.kustomize.toolkit.fluxcd.io dashboard
kubectl -n flux-system describe helmreleases.helm.toolkit.fluxcd.io keelson-profiles-access
```

### Read the `Ready` condition

| Object | `Ready` | Meaning |
|---|---|---|
| Kustomization | `True` | Everything was applied and is healthy |
| Kustomization | `Unknown` | Flux is working on it. During a health check, read the `Reconciling` and `Healthy` conditions |
| Kustomization | `False`, `DependencyNotReady` | It waits for another Kustomization. Nothing new was applied |
| Kustomization | `False`, `HealthCheckFailed` | A resource is not healthy. The message names it |
| HelmRelease | `True` | The Helm install or upgrade succeeded |
| HelmRelease | `False`, `InstallFailed` or `UpgradeFailed` | Helm could not apply an object. The message says which one and why |

### "dependency is not ready"

The message looks like `dependency 'flux-system/istio' is not ready`. The object you look at is fine. Go to the one the
message names, and repeat until you find one with another reason. Fix that one. By default, Flux checks again every 30 seconds.
This is normal during an install.

### A HelmRelease keeps retrying

A failed HelmRelease tries again every 30 seconds, without a limit. During an install this is normal: the release needs a
CRD or a namespace that a module has not made yet. If it still fails when every Kustomization is Ready, read its message:

- `keelson-profiles-access` with `namespaces "<profile>" not found`:
  [a profile namespace is missing](../operations/failed-upgrade.md#a-profile-namespace-is-missing).
  Until you fix it, a contributor you removed from another profile keeps access.
- Any other message: fix the object it names. The next try picks up the fix.

### Force a reconcile

After a fix, you can wait for the next try, or ask for one now. For a Kustomization:

```sh
request="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
kubectl -n flux-system annotate kustomizations.kustomize.toolkit.fluxcd.io dashboard \
  "reconcile.fluxcd.io/requestedAt=$request" --overwrite --field-manager=keelson-e2e
```

A HelmRelease that has nothing to change needs a second annotation with the same value. It forces one Helm upgrade:

```sh
request="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
kubectl -n flux-system annotate helmreleases.helm.toolkit.fluxcd.io keelson-profiles-access \
  "reconcile.fluxcd.io/requestedAt=$request" "reconcile.fluxcd.io/forceAt=$request" --overwrite --field-manager=keelson-e2e
```

Keep `--field-manager`. The name can be anything that does not start with `kubectl`: a parent Kustomization removes what `kubectl` wrote.
The e2e tests run the same command (`engine_sync` in
[`engine_flux.sh`](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/lib/engine_flux.sh)).
A handled request does not prove that something was applied: if a dependency is not ready, Flux applies nothing.
