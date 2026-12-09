# An Application is not Healthy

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
