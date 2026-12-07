# Pipelines

The `pipelines` module installs multi-user Kubeflow Pipelines from
`applications/pipeline/overlays` at the pinned `kubeflow/manifests` tag. Wave 20.

To use the KFP SDK or Kale from a Workspace, see [Client tools in a Workspace](../guides/client-tools.md).

## What it installs
- The KFP API server, UI, persistence agent, scheduled workflow and cache server, in `kubeflow`.
- Argo Workflows (the workflow controller).
- Metacontroller and the KFP profile controller. It gives each profile namespace its own pipeline resources and object-store credentials.
- **SeaweedFS** for artifacts, and **MySQL** for pipeline metadata. Each has a PVC.

All images are upstream images. Keelson sets none.

Pipelines also runs `kfp-driver` and `kfp-launcher` (named in the API server's env), `argoexec` (named in the Argo controller's args) and the cache image (in `pipeline-install-config`). The release image list and SBOMs include them (#222).

To turn Pipelines off, set `modules.pipelines.enabled: false`. On a small Kind machine, see
[the lite profile](../quickstart-kind.md#smaller-machines-the-lite-profile).

## Bundled storage is not for production
- SeaweedFS and MySQL run as single pods with one PVC each. Nothing backs them up, and there is no high availability. See [Backup and restore](../operations/backup-restore.md).
- Upstream ships fixed credentials in `Secret/mysql-secret` and `Secret/mlpipeline-minio-artifact`. Anyone who reads the upstream manifests knows them.
- Use bundled storage for evaluation and CI only. An external MySQL database ([below](#external-mysql)) replaces bundled MySQL. Object storage is bundled only. A copy to a remote store is planned (#38, [ADR 0007](../adr/0007-external-object-store.md)). PostgreSQL is not in v0.1 (#40).

## External MySQL
Set `database.mode: external` to use your own MySQL server. Keelson then deletes bundled MySQL
(Deployment, Service, ServiceAccount and PVC `mysql`/`mysql-pv-claim`, Secret `mysql-secret`,
AuthorizationPolicy `mysql` and DestinationRule `ml-pipeline-mysql`) and points the KFP API server,
the cache server and ML Metadata at your server.

```yaml
database:
  mode: external
  external:
    host: mysql.example.internal   # reachable from namespace kubeflow
    port: 3306                     # default
    secretRef: { name: kfp-db }    # keys username and password (change with usernameKey, passwordKey)
    # databases: { pipeline: mlpipeline, cache: cachedb, metadata: metadb }   # upstream names by default
```

Make the Secret in namespace `kubeflow` before you sync. Keelson never creates it:

```sh
kubectl -n kubeflow create secret generic kfp-db --from-literal=username=kfp --from-literal=password='<password>'
```

- KFP uses three databases (`mlpipeline`, `cachedb`, `metadb` unless you rename them). It creates
  them on first start. Either grant the user `CREATE` at global level, or create the three yourself
  and grant `ALL` on each, for example `GRANT ALL ON mlpipeline.* TO 'kfp'@'%';`.
- The name `mysql-secret` is rejected: it is upstream's Secret, which this mode deletes.
- **TLS to the database is not supported** ([TLS limit](#tls-limit), #146).
- KFP pods have Istio sidecars. With the default mesh setting (`ALLOW_ANY`) they reach the server.
  If your mesh uses `REGISTRY_ONLY`, or the server listens on a port other than 3306, add a
  `ServiceEntry` for its host and port with `protocol: TCP`.
- A change to `database.external` restarts the three consumers (the patches carry a hash of it).
- **Switching an existing install from bundled to external stops the bundled MySQL.** ArgoCD
  prunes the bundled MySQL objects (Deployment, Service, Secret, AuthorizationPolicy). Nothing is moved. Dump the three databases
  first (for example with `mysqldump` from the `mysql` pod) and load them into your server, then switch.
- **Behaviour change from v0.4: the PVC `mysql-pv-claim` is kept.** In v0.4, the switch deleted it with
  its data. From v0.5, ArgoCD keeps it (`Prune=false`, [What ArgoCD never prunes](../argocd.md#what-argocd-never-prunes)),
  and the `pipelines` Application shows it as requiring a prune. After you load the dump, delete it:
  `kubectl -n kubeflow delete pvc mysql-pv-claim`. Not yet verified end to end.

### TLS limit
Keelson does not offer TLS between Pipelines and MySQL. A server that requires TLS (for example
Azure Database for MySQL with `require_secure_transport=ON`) can't be used with `database.mode: external`.
Do not turn TLS off on a production server to work around it.

Two of the three consumers could use TLS. ML Metadata can't:

- The API server and the cache server could use TLS. Their Go MySQL driver checks the certificate and the host name.
- ML Metadata `1.14.0` (image `gcr.io/tfx-oss-public/ml_metadata_store_server:1.14.0` at `26.10.0`)
  can't. Its MySQL client is MariaDB Connector/C `v3.0.8`, built on BoringSSL. That client passes a
  host-name length of 0 to `X509_check_host`, so the host-name check fails for every server certificate.
- With `verify_server_cert` off, the same client falls back to plain text, without a word, when the
  server does not offer TLS. That is not a secure connection.

This comes from reading the source at the pinned versions. It has not been run.
Keelson will add TLS when ML Metadata ships a MySQL client that checks the host name, or when upstream
ships MySQL TLS for `applications/pipeline` (#146).

## Resources
Upstream lists Pipelines at about 970m CPU, 3.5 GiB of RAM and 35 GB of storage.
These come on top of core and the dashboard. Use a Docker or VM size that fits all of them.

## MLflow link

A profile with its own MLflow server can record each pipeline run there, with `profiles[].mlflow.trackPipelines: true` (experimental, #220). See [MLflow: Link Pipelines runs](mlflow.md#link-pipelines-runs-experimental). This is **not yet verified end to end**.

When any profile opts in, runs in every other profile show a failed MLflow plugin output. The runs still run.

While a profile is linked, Keelson also adds an Istio `Sidecar` for `ml-pipeline` in `kubeflow`, so the API server can reach that profile's MLflow ([MLflow: How it works](mlflow.md#link-pipelines-runs-experimental)).

## Needs
`dashboard`, `cert-manager-kubeflow`, `istio`, `kubeflow-istio-resources`, `kubeflow-namespace` and `kubeflow-roles`. Rendering fails if one of them is off.

## Turn it off
```yaml
modules:
  pipelines:
    enabled: false
```
ArgoCD then deletes the Application but keeps its resources, including the PVCs. Delete them yourself if you want the data gone.

## Domain and TLS
The Pipelines UI is served through `kubeflow-gateway` at `/pipeline`. `domain` and `tls` apply with no extra setting.

## Istio sidecar
The Pipelines pods in `kubeflow` need the `istio-proxy` sidecar. Upstream's DestinationRules require mesh mTLS,
so the gateway cannot reach a pod without one. `/pipeline` then returns `503`.
Upstream turns the sidecar off on purpose for a few pods (`sidecar.istio.io/inject: "false"`):
`kubeflow-pipelines-profile-controller`, `metadata-envoy-deployment` and, from the dashboard module,
`poddefaults-webhook-deployment`. `metacontroller` has none either. Those are expected.

The sidecar is added when the pod starts. A pod that starts before `istiod` is ready never gets one.
This can happen when you install the chart with plain `helm install`: Helm creates all Applications at once,
and sync waves do not order them. Installing through a root Application orders the waves (see [argocd.md](../argocd.md)).

If `/pipeline` returns `503` after a plain `helm` install, list the pods with their containers:

```sh
kubectl -n kubeflow get pods -o custom-columns='NAME:.metadata.name,CONTAINERS:.spec.containers[*].name,INIT:.spec.initContainers[*].name'
```

Upstream runs `istio-proxy` as a native sidecar, so it shows under `INIT`, not `CONTAINERS`.
Restart only the Deployments whose pods have no `istio-proxy` in `CONTAINERS` or `INIT` and are not in the list above, for example:

```sh
kubectl -n kubeflow rollout restart deployment/ml-pipeline-ui deployment/ml-pipeline
```

The Kind quickstart installs through a root Application to avoid this race (#143).

## Smoke test
`tests/e2e/pipelines.sh` runs upstream's own tests at the pinned tag: a v2 pipeline run, a rejected unauthorized token, and SeaweedFS namespace isolation.

- It needs the profile `kubeflow-user-example-com`. When the namespace is missing, it makes the profile from upstream's `common/user-namespace/base`, as upstream's CI does. It keeps the profile, because later smoke tests use it.
- It forwards the Istio ingress gateway to `localhost:8080`, and upstream's SeaweedFS test forwards SeaweedFS to `localhost:8333`. Both ports must be free.
- Upstream's SeaweedFS test creates the profiles `test-profile-1` and `test-profile-2`, and deletes them at the end.
- In a `helm` install it restarts Deployments that have no sidecar (see above). In a root-Application install it fails instead, because the waves should prevent it.
