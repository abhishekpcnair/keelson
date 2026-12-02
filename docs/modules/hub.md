# Hub: Model Catalog and Model Registry

Kubeflow Hub has two parts: a Model Catalog and a Model Registry. Keelson wraps each one as a module, from `applications/hub` at the
pinned `kubeflow/manifests` tag. Both modules are **off by default**. Wave 40.

This page is not yet verified end to end.

## Model Catalog (`model-catalog`)

Turn it on:

```yaml
modules:
  model-catalog:
    enabled: true
```

It installs upstream's `applications/hub/overlays/model-catalog` into `kubeflow`:
- the catalog server (`Deployment/model-catalog-server`) and its Service;
- the demo model, MCP and skill lists, as ConfigMaps;
- a PostgreSQL StatefulSet on an `emptyDir`. Its data is lost on restart; the server reads the lists again.

It has no gateway route. Other Kubeflow components call it inside the cluster.

### The demo performance data is dropped

Upstream's demo overlay adds an init container, `perf-data-init`. It unpacks demo performance
data, and its `busybox` image has no tag. Keelson pins everything (hard rule 3) and never sets an
image, so it can't pin that one. A headed patch removes the init container and the
`--performance-metrics` argument that reads its output. The demo model lists stay.
`make kustomize-check` fails if upstream changes that init container. It also fails if any
image in any built Application has no tag.

### Catalog: not for production

The bundled PostgreSQL uses upstream's literal Secret `model-catalog-postgres`
(`postgres`/`postgres`). Anyone who reads the upstream manifests knows it. Use it for evaluation only.
The build also ships the Secret `model-catalog-hf-api-key`, with a placeholder value. You can't set a
real Hugging Face key or database password yet: ArgoCD reverts edits to upstream Secrets. See #169.

## Model Registry (`model-registry`)

Keelson installs **one** Model Registry, in the profile namespace you name:

```yaml
profiles:
  - name: ml-team
    owner: alice@example.com
hub:
  modelRegistry:
    profile: ml-team   # must be a profiles[].name
modules:
  model-registry:
    enabled: true
```

It installs upstream's `applications/hub/overlays/model-registry` into that namespace:
- the registry API server and its PostgreSQL database, with PVC `metadata-postgres` (10Gi);
- the registry UI;
- Istio routes on the shared gateway: `/api/model_registry/` (API) and `/model-registry/` (UI).
  The dashboard menu already links `/model-registry/`.

Rendering fails if `profile` is empty, or if it is not in `profiles[]`:

```
hub.modelRegistry.profile "ml-team" is not in profiles[] (known: team-a)
```

### How Keelson moves it

Upstream writes everything into `kubeflow-user-example-com`. Keelson sets
`source.kustomize.namespace` on the Application, so ArgoCD moves every object, and the
ClusterRoleBinding subjects, to your profile. Upstream also writes four service hosts as literal
text. Four headed patches point them at your profile. With `profile: kubeflow-user-example-com`
no host needs a patch, so Keelson adds none. One more patch keeps the database PVC (see below).
`make kustomize-check` fails if any `kubeflow-user-example-com` is left after the move.

The Application has `CreateNamespace=false`: the profile controller owns the namespace. On a first
install without a root Application, the registry may retry until the profile namespace exists.

### Only one registry

The overlay has three ClusterRoleBindings with fixed names, and fixed routes on the shared gateway.
A second instance would fight over them. Per-namespace registries need an upstream change.

### Access

The UI and API routes are on the shared gateway, so every signed-in user can reach them.

Any signed-in user can call the registry REST API at `/api/model_registry/` and read or write its
models. This includes users of other profiles. Upstream's AuthorizationPolicy admits all gateway
traffic. Only the UI (`/model-registry/`) checks the user's access to the namespace. Keelson adds
no policy yet (#173). This is not yet verified end to end.

### Changing or removing the profile

Changing `profile` moves the registry. ArgoCD deletes the old Deployments, Services and routes.
It **keeps PVC `metadata-postgres`** and its data in the old namespace (#170). Keelson adds the
annotation `argocd.argoproj.io/sync-options: Prune=false,Delete=false` to that PVC.

- The registry in the new namespace starts **empty**. Keelson does not copy data. To move the data,
  back it up and restore it yourself.
- ArgoCD then shows `model-registry` as `OutOfSync`, because the old PVC "requires pruning". This is
  on purpose: it reminds you that old data is still there.
- Moving the profile back re-uses the old PVC and its data. The PVC in the namespace you leave is
  kept in the same way; delete it as shown below once you no longer need it.
- Deleting the Application with cascade (`argocd app delete model-registry`) also keeps the PVC.
- Deleting the old profile's namespace (for example, by deleting its `Profile` by hand) deletes the
  PVC with it.
- You can't remove a profile from `profiles[]` while `hub.modelRegistry.profile` names it. Rendering fails.

To delete the old data, back it up first. Then delete the PVC:

```sh
kubectl -n ml-team delete pvc metadata-postgres
```

The volume may be deleted with it, because most storage classes use `reclaimPolicy: Delete`.
After that, `model-registry` returns to `Synced`.

**Upgrade first.** The protection starts once the PVC has the annotation, after the first sync on
this version. ArgoCD reads the annotation from the live PVC. So don't upgrade and change `profile`
in the same commit:

1. Upgrade Keelson and wait until `model-registry` is `Synced`.
2. Then change `hub.modelRegistry.profile` in a second commit.

The Application has `selfHeal: true` and stays `OutOfSync` after a move. The e2e check waits
90 seconds after the move and logs how often ArgoCD synced again in that time. That result is not
recorded yet. The check runs in helm install mode only. With a root Application, a repeated sync
may show `model-registry`, and so the root, as `Progressing` for a moment. That effect is not
measured.

Status: the kept PVC, the move back and the cascade delete are not yet verified end to end.
`tests/e2e/hub-profile-move.sh` checks them in the `hub:helm` release-matrix row. The upgrade-first
rule is not yet verified end to end, and that check does not cover it.

### Registry: not for production

- The bundled PostgreSQL uses upstream's literal Secret `model-registry-db-secrets` (`root`/`test`).
  Anyone who reads the upstream manifests knows it. Use it for evaluation only.
- The UI requests 500m CPU and 2Gi of memory. On Kind, run it without other add-on modules.
