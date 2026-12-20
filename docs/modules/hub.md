# Hub: Model Catalog and Model Registry

Kubeflow Hub has two parts: a Model Catalog and a Model Registry. Keelson wraps each one as a module, from `applications/hub` at the
pinned `kubeflow/manifests` tag. Both modules are **off by default**. Wave 40.

The smoke tests of both modules pass on Kind in both install modes ([verification ledger](../verification.md)).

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
- a PostgreSQL StatefulSet on an `emptyDir`, unless you use your own server (below). Its data is lost on restart; the server reads the lists again.

It has no gateway route. Other Kubeflow components call it inside the cluster.

### The demo performance data is dropped

Upstream's demo overlay adds an init container, `perf-data-init`. It unpacks demo performance
data, and its `busybox` image has no tag. Keelson pins everything (hard rule 3) and never sets an
image, so it can't pin that one. A headed patch removes the init container and the
`--performance-metrics` argument that reads its output. The demo model lists stay.
`make kustomize-check` fails if upstream changes that init container. It also fails if any
image in any built Application has no tag.

### Catalog: bundled database (not for production)

The bundled PostgreSQL uses upstream's literal Secret `model-catalog-postgres`
(`postgres`/`postgres`). Anyone who reads the upstream manifests knows it. Use it for evaluation only.
The build also ships the Secret `model-catalog-hf-api-key`, with a placeholder value. You can't set a
real Hugging Face key yet: ArgoCD reverts edits to upstream Secrets. See #169.
For production, see "Model Catalog: production database" below.

### Model Catalog: production database

Use your own PostgreSQL server. The keys are the same as for the registry (below), but the Secret
goes in namespace `kubeflow`:

```yaml
hub:
  modelCatalog:
    database:
      mode: external
      external:
        host: pg.example.internal
        database: model_catalog          # must exist; the server creates its own tables
        secretRef: { name: catalog-db }  # in namespace kubeflow; keys username, password
```

Create the Secret before you switch. Namespace `kubeflow` exists before the catalog is installed.
Until the Secret exists, the catalog pod waits with `CreateContainerConfigError`.

The server reads the connection from `PGHOST`, `PGPORT`, `PGDATABASE`, `PGSSLMODE`, `PGUSER` and
`PGPASSWORD` (and `PGSSLROOTCERT=system` with `verify-full`). Keelson sets them, and deletes the
bundled StatefulSet, Service and Secret `model-catalog-postgres`. There is no data to move: the
bundled database is on an `emptyDir`, and the server reads its lists again. After you change the
password, restart the server: `kubectl -n kubeflow rollout restart deploy/model-catalog-server`.

Catalog database traffic goes through the Istio sidecar. Istio proxies it as opaque TCP; with
`require` or `verify-full` the PostgreSQL TLS session is kept end to end (see "TLS to the
database"). With `outboundTrafficPolicy: REGISTRY_ONLY`, add a ServiceEntry for the database host.
This is not yet verified end to end.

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
no host needs a patch. With the bundled database, one more patch keeps the database PVC (see below).
`make kustomize-check` fails if any `kubeflow-user-example-com` is left after the move.

The Application has `CreateNamespace=false`: the profile controller owns the namespace. On a first
install without a root Application, the registry may retry until the profile namespace exists.

### Only one registry

The overlay has three ClusterRoleBindings with fixed names, and fixed routes on the shared gateway.
A second instance would fight over them. Per-namespace registries need an upstream change.

### Access

The UI and API routes are on the shared gateway.

The REST API at `/api/model_registry/` admits only users with access to the registry's profile (#173):

- the profile owner, its `contributors` and `viewers` (from `profiles[]`, or added with **Manage
  contributors** in the dashboard) and its `groups`, `view` groups included. The profile's own
  AuthorizationPolicies admit them.
- ServiceAccount tokens from the profile namespace, such as `default-editor`. Keelson patches upstream's
  gateway rule to admit only `system:serviceaccount:<profile>:*`.

Everyone else gets `403 RBAC: access denied`. The API has no read-only role: anyone it admits, viewers
included, can read and write models. Workloads in the profile namespace still call
`model-registry-service` in-cluster, and the KServe controller keeps upstream's rule.

On Kind, with the gateway port-forwarded to `localhost:8080`:

```bash
TOKEN="$(kubectl -n ml-team create token default-editor)"
curl -H "Authorization: Bearer $TOKEN" http://localhost:8080/api/model_registry/v1alpha3/registered_models
```

The gateway checks ServiceAccount tokens only on platform `kind`. Elsewhere, use a Dex login.
The UI route (`/model-registry/`) still admits every signed-in user at the gateway. The UI checks the
user's access to the namespace itself.

The e2e test proves the owner path and the ServiceAccount path. Contributors, viewers and groups are
not yet verified end to end.

**Upgrade note.** Before v0.5.0, any signed-in user could read and write the models. Users of other
profiles, and ServiceAccount tokens from other namespaces, now get `403`. Add them as contributors, or
to one of the profile's `groups`, if they need access.

### Changing or removing the profile

Changing `profile` moves the registry. ArgoCD deletes the old Deployments, Services and routes.
It **keeps PVC `metadata-postgres`** and its data in the old namespace (#170). With the bundled
database, Keelson adds the annotation `argocd.argoproj.io/sync-options: Prune=false,Delete=false` to
that PVC. `Prune=false` is also what every kustomize module PVC gets from
[What ArgoCD never prunes](../argocd.md#what-argocd-never-prunes) (#166); `Delete=false` is only on
this PVC.

- The registry in the new namespace starts **empty**. Keelson does not copy data. To move the data,
  back it up and restore it yourself.
- ArgoCD then shows `model-registry` as `OutOfSync`, because the old PVC "requires pruning". This is
  on purpose: it reminds you that old data is still there.
- Moving the profile back re-uses the old PVC and its data. The PVC in the namespace you leave is
  kept in the same way; delete it as shown below once you no longer need it.
- Deleting the Application with cascade (`argocd app delete model-registry`) also keeps the PVC.
- Deleting the old profile's namespace (for example, by deleting its `Profile` by hand) deletes the
  PVC with it.
- With `database.mode: external` there is no `metadata-postgres` in the build, so a move leaves no
  registry data behind, except a PVC kept from an earlier bundled database (see below).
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

The Application has `selfHeal: true` and stays `OutOfSync` after a move. Measured on Kind (#170
laptop run on `50acdd5`): over 90 seconds, helm mode had no new sync (0 of 18 samples `Running`);
with a root Application, a few self-heal retries in the first 30 seconds, then none, and the root
stayed `Synced` and `Healthy` from 60 seconds. The PVC kept its UID, and moving back reused it
within 75 seconds.

Status: the kept PVC, the cascade delete and the move back passed with `E2E_PROOF=1` on `379376d`
([#166 comment](https://github.com/abhishekpcnair/keelson/issues/166#issuecomment-7874437547)).
`tests/e2e/hub-profile-move.sh` checks them in the `hub:helm` release-matrix row. The upgrade-first
rule is not yet verified end to end, and that check does not cover it.

### Registry: bundled database (not for production)

- The bundled PostgreSQL uses upstream's literal Secret `model-registry-db-secrets` (`root`/`test`).
  Anyone who reads the upstream manifests knows it. Use it for evaluation only.
- The UI requests 500m CPU and 2Gi of memory. On Kind, run it without other add-on modules.

For production, see "Model Registry: production database" below.

### Model Registry: production database

**Switching an existing registry to `mode: external` deletes the bundled PostgreSQL Deployment,
Service, Secret and ConfigMap. ArgoCD keeps PVC `metadata-postgres` and its data
(`Prune=false`, #166, see [What ArgoCD never prunes](../argocd.md#what-argocd-never-prunes)). The
`model-registry` Application stays OutOfSync until you delete that PVC by hand. Move the data first
(below).**

```yaml
hub:
  modelRegistry:
    profile: ml-team
    database:
      mode: external
      external:
        host: pg.example.internal
        port: 5432                       # default 5432
        database: model_registry         # must exist
        sslMode: require                 # disable | require (default) | verify-full
        secretRef: { name: registry-db } # in the profile namespace; keys username, password
```

Create the database first, and make the user its owner. The server creates its own tables:

```sql
CREATE DATABASE model_registry OWNER registry;
```

Create the Secret in the profile namespace once the profile controller has made it, for example
with your secrets tool. Until then the registry pod waits with `CreateContainerConfigError`.

```sh
kubectl -n ml-team create secret generic registry-db \
  --from-literal=username=registry --from-literal=password='<password>'
```

The server's connection string holds no user name or password. The server reads them from
`PGUSER` and `PGPASSWORD`, which come from your Secret (`usernameKey` and `passwordKey` change the
key names). Keelson deletes the bundled PostgreSQL Deployment, Service, Secret and ConfigMap.
ArgoCD keeps PVC `metadata-postgres` (`Prune=false`, #166), so the Application stays OutOfSync until
you delete the PVC by hand. Rendering fails if `host`, `database` or `secretRef.name` is missing. After you change
the password, restart the server: `kubectl -n ml-team rollout restart deploy/model-registry-deployment`.
Database traffic skips the Istio sidecar, as upstream sets it up, so
`outboundTrafficPolicy: REGISTRY_ONLY` doesn't apply to it and no ServiceEntry is needed.

Move the data from the bundled database before you switch. Stop writes to the registry, then dump
the bundled database and load it into your server:

```sh
kubectl -n ml-team exec deploy/model-registry-db -- \
  sh -c 'pg_dump --no-owner -U "$POSTGRES_USER" "$POSTGRES_DB"' > registry.sql
psql "host=pg.example.internal dbname=model_registry user=registry sslmode=require" -f registry.sql
```

The dump comes from upstream's `postgres:16-alpine`. Load it into PostgreSQL 16 or newer, or use a
`pg_dump` that matches your server's version.

Once the registry works on your server, delete the old volume. The Application is then in sync:

```sh
kubectl -n ml-team delete pvc metadata-postgres
```

This is not yet verified end to end.

### TLS to the database

- `disable`: no TLS. Use it only inside a trusted network.
- `require` (the default): the connection is encrypted, but the server certificate is not checked.
- `verify-full`: the certificate and host name are checked against the public CAs in the server
  image. A private CA is not supported yet.

Neither TLS mode is verified end to end. `verify-full` was checked by reading the pgx source only.
