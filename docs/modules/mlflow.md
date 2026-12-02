# MLflow

Each profile can have its own MLflow tracking server. Keelson installs it from the MLflow project's own Helm chart, `oci://ghcr.io/mlflow/charts/mlflow` version `3.18.0`, with its default image `ghcr.io/mlflow/mlflow:v3.18.0-full` (ADR 0005). Each server is one ArgoCD Application, `mlflow-<profile>`, in the profile's namespace (ADR 0009).

The e2e test (`make e2e MODULES=mlflow`) passes on Kind in both install modes ([verification ledger](../verification.md)). The chart was checked against a package built from MLflow's `v3.18.0` source tag. `make chart-cache helm-check` checks the published chart archive; it passed on the owner's machine ([#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7314357406)).

## Turn it on for a profile

```yaml
profiles:
  - name: team-a
    owner: alice@example.com
    mlflow:
      enabled: true
```

This gives `team-a` an MLflow server at `https://<domain>/mlflow/team-a/`. Profiles without `mlflow.enabled: true` get nothing. The module `mlflow` is on by default, but it renders nothing until a profile opts in. `modules.mlflow.enabled: false` turns it off for everyone; then an opt-in fails the render.

## Defaults are not for production

By default, MLflow keeps its runs in SQLite and its artifacts in `/mlflow/artifacts`, both on a 10Gi PVC named `mlflow`. That is fine for a trial. It is **not for production**: one pod, one disk, no backups. With `environment: production`, the render fails unless the profile sets both a backend store and an artifact store.

The chart runs 4 server workers by default. With SQLite they share one file, so many writes at once can fail with `database is locked`. Use a database (below) for real work.

Change the size or the storage class:

```yaml
    mlflow:
      enabled: true
      storage: { size: 50Gi, storageClassName: managed-csi }
```

## Production: a database and S3

Make the Secrets yourself, in the profile namespace. Keelson only names them.

The backend store URI goes in a Secret, under the key `uri`:

```bash
kubectl -n team-a create secret generic mlflow-db --from-literal=uri='postgresql://mlflow:<password>@db.example.com:5432/mlflow'
```

The S3 keys go in another Secret, under `accesskey` and `secretkey`:

```bash
kubectl -n team-a create secret generic mlflow-s3 --from-literal=accesskey=<id> --from-literal=secretkey=<key>
```

Then point MLflow at both:

```yaml
    mlflow:
      enabled: true
      backendStore:
        secretRef: { name: mlflow-db }            # key defaults to uri
      artifacts:
        destination: s3://team-a-mlflow/artifacts
        s3:
          endpointURL: https://s3.example.com     # only for S3-compatible stores
          secretRef: { name: mlflow-s3 }          # leave out for workload identity
```

With both set, Keelson makes no PVC. The values never hold a URI with a password or a key: the schema rejects an `@` in `destination` and `endpointURL`.

MLflow uploads artifacts through the server. Large uploads go through one pod, so use an S3 destination for large artifacts.

## Use it

In a browser, open `https://<domain>/mlflow/<profile>/` and log in as usual.

From a client outside the cluster, set the tracking URI:

```bash
export MLFLOW_TRACKING_URI=https://kubeflow.example.com/mlflow/team-a
```

A client outside the cluster also needs the login cookie, like any other Kubeflow API call.

From a pod in the profile namespace, use the Service:

```bash
export MLFLOW_TRACKING_URI=http://mlflow.team-a.svc.cluster.local:5000/mlflow/team-a
```

In-cluster access is **not yet verified end to end**.

## Who can do what

- Every member of the profile (owner, contributors, viewers and groups) can read, write and delete runs and artifacts. MLflow has no per-user roles here, so a viewer can write too.
- Any pod in the profile namespace can call the Service. This is **not yet verified end to end**.
- Other users get a 403 from the Istio sidecar of the MLflow pod. The profile's AuthorizationPolicies decide this. Keelson adds no second login.

The sidecar matters: without it, the AuthorizationPolicies do nothing. `make helm-check` fails if the chart renders `sidecar.istio.io/inject: "false"`.

## With an empty `domain`

MLflow checks the `Host` header. Keelson allows `<domain>` (when set), `localhost`, and the Service names (`mlflow`, `mlflow.<profile>`, `mlflow.<profile>.svc`, `mlflow.<profile>.svc.cluster.local`), each with any port.

With `domain: ""`, a request through the gateway with any other `Host` is refused by MLflow. Use a port-forward to the gateway, so the host is `localhost`:

```bash
kubectl -n istio-system port-forward svc/istio-ingressgateway 8080:80
# then open http://localhost:8080/mlflow/team-a/
```

## How it is wired

- Application `mlflow-<profile>` (wave 50): MLflow's chart, served under `/mlflow/<profile>` (`--static-prefix`). The Deployment, Service (port 5000), PVC and ServiceAccount are all named `mlflow`.
- Application `keelson-mlflow` (wave 55): one Istio `VirtualService` named `mlflow` per opted-in profile, on `kubeflow/kubeflow-gateway`. `/mlflow/<profile>` redirects to `/mlflow/<profile>/`.
- No `CreateNamespace`: the profile controller makes the namespace. The first sync retries until it exists.
- There is no menu link in the dashboard yet.

## Turning it off keeps the data

Remove `mlflow.enabled` (or set it to `false`), and ArgoCD deletes the Application `mlflow-<profile>`. The Deployment, the Service and the PVC stay, with the data (ADR 0009 point 7).

The route depends on the other profiles:

- If another profile still has MLflow on, `keelson-mlflow` stays and deletes this profile's VirtualService `mlflow`. The old server is no longer reachable from outside.
- If this was the **last** profile with MLflow, the Application `keelson-mlflow` is deleted too. Its VirtualService `mlflow` stays, so the old server is **still reachable** at `/mlflow/<profile>/`.

To remove everything:

```bash
kubectl -n team-a delete deployment,service,serviceaccount,pvc -l app.kubernetes.io/name=mlflow
kubectl -n team-a delete virtualservice mlflow
```

If you keep the PVC and turn MLflow on again, the new server uses the same PVC name, so it should find the old data. This is **not yet verified end to end**.
