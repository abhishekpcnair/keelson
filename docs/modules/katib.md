# Katib

The `katib` module installs upstream Katib v0.19.0 for hyperparameter tuning. It uses
`applications/katib/upstream/installs/katib-with-kubeflow` from `kubeflow/manifests` at the pinned tag.
It is off by default: add-on modules are opt-in (Advisor decision #73 item 9).

## What it installs

Everything goes into the `kubeflow` namespace, at sync wave `40`:

- `katib-controller`, `katib-db-manager` and `katib-ui` (images `ghcr.io/kubeflow/katib/*:v0.19.0`)
- `katib-mysql`: a bundled MySQL server (`mysql:8.0`) with a 10Gi PVC
- the CRDs `experiments`, `suggestions` and `trials` (`kubeflow.org`)
- the `katib.kubeflow.org` admission webhooks, with a cert-manager certificate
- the UI route `/katib/` on `kubeflow-gateway`
- the ClusterRoles `kubeflow-katib-admin`, `-edit` and `-view`

All images are upstream's. Keelson adds no patch, except for [external MySQL](#external-mysql).

Katib also runs metrics collector, suggestion and early stopping images named in `katib-config`, and trial images named in `trial-templates`. The release image list and SBOMs include them (#222).

## Turn it on

```yaml
modules:
  katib:
    enabled: true
```

Katib needs the `dashboard` module, which makes the profile namespaces. Rendering fails without it:

```
module katib depends on dashboard, which is disabled
```

## Bundled MySQL is not for production

Upstream's install runs one MySQL pod with one PVC. Two things in it are upstream's choice, not Keelson's:

- `Secret/katib-mysql-secrets` holds a literal root password (`test`).
- The image tag `mysql:8.0` moves to each new 8.0 patch release.

`database.mode: external` alone does not move Katib. Katib keeps its bundled MySQL until you turn on
`database.external.katib.enabled` ([below](#external-mysql)).

## External MySQL

Not yet verified end to end.

With `database.external.katib.enabled: true`, `katib-db-manager` uses the server of
`database.external` and reads the user name and password from your Secret (#167). Keelson deletes
bundled Katib MySQL: its Deployment, Service, PVC and `Secret/katib-mysql-secrets`. ArgoCD keeps
an existing PVC ([below](#switching-moves-the-trial-metrics)).

```yaml
database:
  mode: external
  external:
    host: mysql.example.internal
    secretRef: { name: kfp-db }
    katib:
      enabled: true                 # default false
      database: katib               # default katib
      secretRef: { name: katib-db } # optional; default: database.external.secretRef
```

Make the Secret in `kubeflow`, and the database first. Katib does not create the database. Use a
separate user from Pipelines if you can:

```sh
kubectl -n kubeflow create secret generic katib-db --from-literal=username=katib --from-literal=password=...
mysql -h mysql.example.internal -u root -p -e "CREATE DATABASE katib; CREATE USER 'katib'@'%' IDENTIFIED BY '...'; GRANT CREATE, SELECT, INSERT, DELETE ON katib.* TO 'katib'@'%';"
```

A change to the Secret's content needs `kubectl -n kubeflow rollout restart deploy/katib-db-manager`.
`katib-db-manager` has no Istio sidecar, so it needs no ServiceEntry, even with `REGISTRY_ONLY`.

### Switching moves the trial metrics

**Katib on the new server starts without the earlier trial metrics.** Copy them first, and load them
before you turn on `katib.enabled`. The dump drops and recreates the tables,
so a later load wipes newer metrics. Load as the server's admin user: the `katib` user can't drop
or lock tables. This subsection is not yet verified end to end.

Experiments that run between the dump and the switch lose their metrics, including ones already running. Load into
the database you set in `katib.database` (default `katib`).

```sh
kubectl -n kubeflow exec deploy/katib-mysql -- sh -c 'mysqldump -h127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" katib' > katib.sql
mysql -h mysql.example.internal -u root -p <database> < katib.sql
```

ArgoCD prunes the bundled Deployment, Service and Secret, but not the `katib-mysql` PVC: it carries
`Prune=false` ([What ArgoCD never prunes](../argocd.md#what-argocd-never-prunes), #166). The `katib`
Application stays OutOfSync until you delete the PVC. After an upgrade from v0.4, let `katib` sync
once before you switch, so the annotation is live. If you set `argocd.pruneProtection.pvcs` to
`false`, ArgoCD prunes the PVC: dump first. Once the data is on the new server, delete the PVC:

```sh
kubectl -n kubeflow delete pvc katib-mysql
```

Turning `katib.enabled` off again brings back bundled Katib MySQL. It uses the old `katib-mysql` PVC
if you kept it, or a new, empty one. Katib then no longer sees the history on the external server.

### Limits

- No TLS. Katib's connection string is `%s:%s@tcp(%s:%s)/%s?timeout=5s`
  (`pkg/db/v1beta1/mysql/mysql.go`, Katib `v0.19.0`; from the Katib source, not re-checked). A server with
  `require_secure_transport=ON` (the Azure Database for MySQL default) refuses it, as for Pipelines (#146).
- The password goes into that string unescaped (`mysql.go`, `v0.19.0`; from the Katib source, not re-checked). Avoid `@`, `/`, `:`
  and `?` in it.
- Katib uses Pipelines' host and port. It can't be external while Pipelines stays bundled.
  `database.external.secretRef` is still required. With Pipelines off it can name the same Secret as
  `katib.secretRef`.

## The pod webhook

The webhook `mutator.pod.katib.kubeflow.org` adds the metrics collector to trial pods. It matches every
namespace with the label `katib.kubeflow.org/metrics-collector-injection: enabled`. The dashboard module
puts that label on every profile namespace. The webhook sets no `failurePolicy`, so Kubernetes uses
`Fail`.

So while `katib` is on and `katib-controller` is down, Kubernetes rejects every new pod in every profile
namespace, not only Katib's. Check `katib-controller` first when pods in a profile won't start.

## Trial kinds

A trial runs a Kubernetes resource. A batch `Job` works with no other module. `TrainJob` needs the
`trainer` module (planned for v0.2). `TFJob`, `PyTorchJob`, `MPIJob` and `XGBoostJob` need the Training
Operator, which Keelson does not ship.

## UI and access

The UI is at `/katib/`, behind the same login as the dashboard. The dashboard menu links to it.
The UI checks what the user may do in each profile. `kubeflow-katib-edit` and `-view` aggregate into
`kubeflow-edit` and `kubeflow-view`, so profile owners and contributors can use Katib in their profile.

`kubeflow-katib-admin` is an aggregated ClusterRole: Kubernetes fills its `rules`. The module ignores
`/rules` on that one role, so the Application stays `Synced`. The webhook `caBundle` needs no
`ignoreDifferences` entry: upstream leaves the field out, cert-manager fills it, and ArgoCD does not
compare fields the manifest leaves out.

## Turn it off

Set `enabled: false`. ArgoCD deletes the `katib` Application, but Katib keeps running: Keelson
Applications have no deletion finalizer (see [Turning a module off](README.md#turning-a-module-off-leaves-its-resources-running)).

To remove Katib, delete its resources yourself. **Deleting the CRDs deletes every Experiment, Suggestion
and Trial in every profile.** Deleting the `katib-mysql` PVC deletes the history. Delete the
`katib.kubeflow.org` webhook configurations too, or new pods in profile namespaces are rejected.

## Smoke test

`tests/e2e/katib.sh` runs with `make e2e MODULES=katib`. It checks:

1. The four Katib Deployments are Available, and the test profile has the metrics-collector label.
2. Upstream's own `tests/katib_test.sh` passes, unchanged: Experiment `grid` runs two batch `Job` trials
   to `Succeeded`.
3. The profile's `default-editor` ServiceAccount may list Experiments.
4. A ServiceAccount from a namespace that is not a profile gets `Forbidden`. Steps 3 and 4
   impersonate the ServiceAccount (`--as`). A `--token` would not work on Kind: its kubeconfig signs
   in with a client certificate, which the API server uses first.
5. The `katib-ui` VirtualService routes `/katib/` on `kubeflow/kubeflow-gateway`, and the UI answers
   `200` on `/katib/` over a port-forward. Through the gateway, `/katib/` without a login reaches
   oauth2-proxy.
6. After a forced sync, all three `katib.kubeflow.org` webhooks still have a `caBundle`, and the
   Application is `Synced` and `Healthy`.

This passes on Kind in both install modes ([verification ledger](../verification.md)). The commands are in [tests/e2e/README.md](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/README.md#katib-moduleskatib).
