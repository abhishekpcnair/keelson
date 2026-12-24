# MLflow

Each profile can have its own MLflow tracking server. Keelson installs it from the MLflow project's own Helm chart, `oci://ghcr.io/mlflow/charts/mlflow` version `3.19.0`, with its default image `ghcr.io/mlflow/mlflow:v3.19.0-full` (ADR 0005). Each server is one ArgoCD Application, `mlflow-<profile>`, in the profile's namespace (ADR 0009).

The e2e test (`make e2e MODULES=mlflow`) passes on Kind in both install modes ([verification ledger](../verification.md)). Chart 3.18.0 was checked against a package built from MLflow's `v3.18.0` source tag, and `make chart-cache helm-check` passed on the owner's machine ([#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7314357406)). Chart 3.18.1 has the same templates and values as 3.18.0; only `version` and `appVersion` change (#327). Chart 3.19.0 adds no values; it changes only the garbage-collection job and its NetworkPolicy, which Keelson leaves off (#367). The e2e test passed on chart 3.19.0 in both install modes ([run 51563990247](https://github.com/abhishekpcnair/keelson/actions/runs/51563990247), on the #367 branch). It migrates the database on start ([upgrade note](../upgrade.md#v051-to-v052)). `make chart-cache helm-check` checks the published chart archive.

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

From 3.19, MLflow's own default list also allows `*.svc.cluster.local`. Keelson's list replaces that default, so only the hosts above are allowed.

With `domain: ""`, a request through the gateway with any other `Host` is refused by MLflow. Use a port-forward to the gateway, so the host is `localhost`:

```bash
kubectl -n istio-system port-forward svc/istio-ingressgateway 8080:80
# then open http://localhost:8080/mlflow/team-a/
```

## Link Pipelines runs (experimental)

A profile can record each Kubeflow Pipelines run as a run in its own MLflow server. Keelson turns on upstream's KFP MLflow plugin for that profile. This is **experimental**. The release e2e matrix checks it in both install modes.

```yaml
profiles:
  - name: team-a
    owner: alice@example.com
    mlflow:
      enabled: true
      trackPipelines: true   # default false; needs mlflow.enabled and the pipelines module
```

What you get:

- One MLflow run per pipeline run, in the experiment `KFP-Default`. It has the tag `kfp.pipeline_run_id`.
- To use another experiment for one run, set upstream's `plugins_input` field on the run: `{"mlflow": {"experiment_name": "my-experiment"}}`.
- With `domain` set, the MLflow run links back to the run in the Pipelines UI, and the Pipelines run links to MLflow. The links use the scheme the gateway serves: `https`, or `http` when `tls.issuer` is `none`. Without `domain`, the MLflow link in the Pipelines UI points at the in-cluster Service (`http://mlflow.<profile>.svc.cluster.local:5000/...`), so it does not open in a browser. MLflow has no link back to the run.

What you do not get:

- **Task-level runs are not supported.** Pipeline step pods have no Istio sidecar, so they have no identity, and the profile's policies deny them ([#220 proof gate](https://github.com/abhishekpcnair/keelson/issues/220#issuecomment-7337914777)). So Keelson does not put `MLFLOW_TRACKING_URI` into your steps either. The run's driver pod logs `failed to create task-level MLflow run: MLflow API error (HTTP 403, )` and then `runID is required to update nested MLflow run`. That is expected: no nested runs appear in MLflow, and the steps still succeed.
- No MLflow auth. The plugin uses `authType: none`. Istio decides access, as for the rest of MLflow. `bearer`, `basic-auth` and `kubernetes` auth are not supported.

How it works:

- The KFP API server reads its MLflow settings only from its `config.json`. Keelson writes upstream's file plus a `plugins` block into a new key of the ConfigMap `pipeline-install-config`, and mounts it over `/config/config.json`. `make verify` fails when upstream's file changes.
- Each linked profile gets one endpoint, `http://mlflow.<profile>.svc.cluster.local:5000/mlflow/<profile>`. There is no shared endpoint.
- Keelson adds one AuthorizationPolicy, `mlflow-kfp-api-server`, in each linked profile. It lets the KFP API server (`cluster.local/ns/kubeflow/sa/ml-pipeline`) call `/mlflow/<profile>/api/2.0/mlflow/*` on the MLflow pod, and nothing else.
- Keelson adds one Istio `Sidecar`, `keelson-ml-pipeline-mlflow`, in `kubeflow`, for the pods with `app: ml-pipeline`. Upstream's root `Sidecar` (`istio-system/default`) limits where every sidecar may send traffic, and profile namespaces are not on its list. Without a route to the MLflow Service, the API server's call leaves without mTLS, so it has no identity and the policy above denies it. The Keelson `Sidecar` has upstream's six hosts plus `<profile>/mlflow.<profile>.svc.cluster.local` for each linked profile, and nothing more. `make verify` fails when upstream's root `Sidecar` changes ([#220 ruling](https://github.com/abhishekpcnair/keelson/issues/220#issuecomment-7351259163)).
- The API server restarts when the list of linked profiles changes.

**Other profiles see a warning.** When any profile opts in, runs in every other profile show a failed MLflow plugin output. At creation the API server logs "endpoint must be set"; once the run ends, the message shown reads "MLflow terminal sync skipped". The runs themselves are not affected.

## How it is wired

- Application `mlflow-<profile>` (wave 50): MLflow's chart, served under `/mlflow/<profile>` (`--static-prefix`). The Deployment, Service (port 5000), PVC and ServiceAccount are all named `mlflow`.
- Application `keelson-mlflow` (wave 55): one Istio `VirtualService` named `mlflow` per opted-in profile, on `kubeflow/kubeflow-gateway`. `/mlflow/<profile>` redirects to `/mlflow/<profile>/`.
- The same Application holds the AuthorizationPolicy `mlflow-kfp-api-server` in each profile with `mlflow.trackPipelines: true`, and, while at least one profile has it, the `Sidecar` `keelson-ml-pipeline-mlflow` in `kubeflow` (see [Link Pipelines runs](#link-pipelines-runs-experimental)).
- No `CreateNamespace`: the profile controller makes the namespace. The first sync retries until it exists.
- There is no menu link in the dashboard yet.

## Turning it off keeps the data

Remove `mlflow.enabled` (or set it to `false`), and ArgoCD deletes the Application `mlflow-<profile>`. The Deployment, the Service and the PVC stay, with the data (ADR 0009 point 7).

The route depends on the other profiles:

- If another profile still has MLflow on, `keelson-mlflow` stays and deletes this profile's VirtualService `mlflow` and its AuthorizationPolicy `mlflow-kfp-api-server`. The old server is no longer reachable from outside.
- If this was the **last** profile with MLflow, the Application `keelson-mlflow` is deleted too. Its VirtualService `mlflow` stays, so the old server is **still reachable** at `/mlflow/<profile>/`. The AuthorizationPolicy `mlflow-kfp-api-server` stays too, if the profile had `trackPipelines` on.

Setting only `trackPipelines` to `false` deletes the profile's AuthorizationPolicy `mlflow-kfp-api-server`. The MLflow server and its route stay.

The `Sidecar` `keelson-ml-pipeline-mlflow` in `kubeflow` follows the linked profiles:

- One of several linked profiles turns `trackPipelines` off: the `Sidecar` stays and loses that profile's host.
- The last linked profile turns `trackPipelines` off and MLflow stays on: ArgoCD deletes the `Sidecar`. `ml-pipeline` is back on upstream's default.
- The last profile with MLflow turns it off: `keelson-mlflow` is deleted and the `Sidecar` **stays**, as the VirtualService does. This matters: the left-over `Sidecar` keeps an old copy of upstream's host list for `ml-pipeline`. After an upstream bump that changes the list, `ml-pipeline` does not get the change. Delete it with the commands below.

To remove everything:

```bash
kubectl -n team-a delete deployment,service,serviceaccount,pvc -l app.kubernetes.io/name=mlflow
kubectl -n team-a delete virtualservice mlflow
kubectl -n team-a delete authorizationpolicy mlflow-kfp-api-server --ignore-not-found
kubectl -n kubeflow delete sidecars.networking.istio.io keelson-ml-pipeline-mlflow --ignore-not-found
```

If you keep the PVC and turn MLflow on again, the new server uses the same PVC name, so it should find the old data. This is **not yet verified end to end**.
