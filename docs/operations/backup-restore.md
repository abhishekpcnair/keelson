# Back up and restore Keelson

This guide says what holds data in a Keelson install, how to back it up and in what order to restore it.

Every procedure here is **not yet verified end to end**. No test covers backup or restore yet.
Try a restore on a test cluster before you rely on it.

## What holds data

| Data | Where it lives (upstream `26.10.0`) | How to back it up |
|---|---|---|
| Pipelines runs, experiments and metadata | Bundled: Deployment `mysql`, PVC `mysql-pv-claim` (20Gi), namespace `kubeflow`. External: your MySQL server. | [`mysqldump`](#pipelines-database), or your provider's backups |
| Pipelines artifacts | Deployment `seaweedfs`, PVC `seaweedfs-pvc` (20Gi), namespace `kubeflow`, bucket `mlpipeline` | [Volume snapshot or S3 copy](#pipelines-artifacts-seaweedfs) |
| Values and declared profiles | Git | [Nothing to do](#values-and-profiles) |
| Workspace files | PVCs that users name, in each profile namespace | [Volume snapshot](#workspaces) |
| Objects users make (Workspaces, PodDefaults, profiles made outside Git) | The cluster only | [Export with `kubectl`](#objects-that-are-not-in-git) |

The names come from `kustomize build` of the pinned upstream paths. They can change in a new upstream release.

Not covered in detail: MLflow per profile keeps its data on a PVC named `mlflow` in the profile namespace by
default ([MLflow](../modules/mlflow.md)). ArgoCD manages that PVC through the Application `mlflow-<profile>`, so
follow [Option A](#option-a-volume-snapshot) with these names: pause `mlflow-<profile>` (not `pipelines`), scale
`deploy/mlflow` in the profile namespace to 0, and snapshot PVC `mlflow`. To restore, leave
`profiles[].mlflow.enabled` off during the install, create the PVC `mlflow` from the snapshot, then turn it on.

## Before you start

- **Snapshots need a CSI driver that supports them**, and a `VolumeSnapshotClass`. List yours with
  `kubectl get volumesnapshotclass`. Kind's default storage has none, so on Kind use `mysqldump` and the S3 copy.
- **Restore into the same Keelson release.** The database schema belongs to the pinned upstream release.
  Upgrade after the restore, not during it.
- **Back up the database and the artifacts together.** Run records in MySQL point at object paths in SeaweedFS.
  A database from Monday with artifacts from Friday gives runs with missing artifacts. Use this order: stop
  starting new runs, scale SeaweedFS to 0 ([Option A](#option-a-volume-snapshot), step 2), take the
  [`mysqldump`](#bundled-mysql), then take the snapshot. Runs in progress fail while SeaweedFS is down.
- **Before an upgrade, also export the custom resources of each module you upgrade**
  ([Recover from a failed upgrade](failed-upgrade.md#before-every-upgrade)). It is a safety copy, not a tested restore.
- **Backups hold secrets.** A database dump, a volume snapshot and an object export all carry credentials
  and user data. Store them like secrets.

## Pause ArgoCD

Every Keelson Application has `selfHeal: true`. ArgoCD undoes a manual `kubectl scale` within seconds.
To stop a Deployment, pause the root Application first, then the module's Application.
Replace `argocd` with your `argocd.namespace` if you changed it:

```sh
kubectl -n argocd patch application keelson --type json -p '[{"op":"remove","path":"/spec/syncPolicy/automated"}]'
kubectl -n argocd patch application pipelines --type json -p '[{"op":"remove","path":"/spec/syncPolicy/automated"}]'
```

To resume, turn automated sync back on for the root Application. Its next sync restores the module Application:

```sh
kubectl -n argocd patch application keelson --type merge -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
```

With plain Helm and no root Application, patch only `pipelines`, and resume it with `helm upgrade` and the same values.
If another tool manages your root Application, pause it there.

## Pause Flux

With `gitops.engine: flux`, use this section where this page says to pause or resume ArgoCD. Where it says `Synced` and
`Healthy`, check that every Flux object shows `READY` `True`. Not yet verified end to end.

Flux undoes a manual `kubectl scale` the next time it reconciles, every 10 minutes or sooner. To pause it:

1. Suspend the HelmReleases with the [two commands on the uninstall page](../uninstall.md#keep-access-suspend-first).
2. Suspend the Kustomizations the same way:

   ```sh
   kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io \
     -l app.kubernetes.io/part-of=keelson -o name \
     | xargs -r -n1 kubectl -n flux-system patch --type merge -p '{"spec":{"suspend":true}}'
   kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io \
     -l app.kubernetes.io/part-of=keelson \
     -o custom-columns=NAME:.metadata.name,SUSPEND:.spec.suspend
   ```

Continue only when every row of both lists shows `true`. A GitOps parent may undo the patch, so pause the parent first.
While Flux is paused, no change in your values reaches the cluster. That includes a contributor you remove.

To resume, run the same commands with `"suspend":false`, and check that every row shows `false`. `helm upgrade` does not
resume them: the chart does not set `spec.suspend`. Flux then sets SeaweedFS back to 1 replica. Start MySQL yourself, as with ArgoCD.

## Pipelines database

KFP uses three databases: `mlpipeline`, `cachedb` and `metadb` (or the names in `database.external.databases`).

### Bundled MySQL

Back up. The dump is consistent without stopping KFP (`--single-transaction`):

```sh
kubectl -n kubeflow exec deploy/mysql -c mysql -- \
  mysqldump -u root --single-transaction --databases mlpipeline cachedb metadb > kfp-db.sql
```

Upstream's MySQL has user `root` with an empty password (Secret `mysql-secret`). That is why bundled MySQL is
[not for production](../modules/pipelines.md#bundled-storage-is-not-for-production).

Restore into a running `pipelines` module of the same release, before anyone starts a run.
The dump drops and re-creates each table:

```sh
kubectl -n kubeflow exec -i deploy/mysql -c mysql -- mysql -u root < kfp-db.sql
kubectl -n kubeflow rollout restart deploy/ml-pipeline deploy/cache-server deploy/metadata-grpc-deployment
```

Not yet verified end to end.

#### Snapshot of `mysql-pv-claim`

You can snapshot the MySQL PVC instead of a dump. The steps differ from SeaweedFS in one place: upstream's
`mysql` Deployment sets no `replicas`, and Keelson syncs with server-side apply, so ArgoCD never scales MySQL
back up. You must do it yourself.

1. [Pause ArgoCD](#pause-argocd).
2. Stop MySQL: `kubectl -n kubeflow scale deploy/mysql --replicas=0`.
3. Take a `VolumeSnapshot` named `mysql-backup` of PVC `mysql-pv-claim`, as in
   [Option A](#option-a-volume-snapshot), step 3. Wait until it shows `READYTOUSE` `true`.
4. [Resume ArgoCD](#pause-argocd).
5. Start MySQL again. ArgoCD does not do this step:

   ```sh
   kubectl -n kubeflow scale deploy/mysql --replicas=1
   ```

Restore it like [`seaweedfs-pvc`](#option-a-volume-snapshot), with name `mysql-pv-claim` and snapshot
`mysql-backup`.

Not yet verified end to end.

### External MySQL

Use your provider's backups, for example point-in-time restore on a managed server.
Include all three databases. Restore them, then restart the same three Deployments:

```sh
kubectl -n kubeflow rollout restart deploy/ml-pipeline deploy/cache-server deploy/metadata-grpc-deployment
```

Keep a copy of the credential Secret (`database.external.secretRef`) in your secret store. It is not in Git.

Not yet verified end to end.

### Recurring runs

A recurring run is a row in MySQL and a `ScheduledWorkflow` in the profile namespace. A database restore brings
back the row, not the `ScheduledWorkflow`. The [objects export](#objects-that-are-not-in-git) keeps the
`ScheduledWorkflow`s; apply them after the database. Check that recurring runs fire after a restore. If one does
not, disable it and enable it again in the Pipelines UI. If the UI cannot do that, create the recurring run again.
This is a guess from how KFP stores them; it has not been run.

## Pipelines artifacts (SeaweedFS)

SeaweedFS keeps everything in PVC `seaweedfs-pvc`, mounted at `/data`:

- the objects in bucket `mlpipeline`;
- one S3 user per profile. The KFP profile controller makes it, and puts its keys in Secret
  `mlpipeline-minio-artifact` in the profile namespace.

### Option A: volume snapshot

This copies the objects and the S3 users. Back up:

1. [Pause ArgoCD](#pause-argocd).
2. Stop SeaweedFS, so the snapshot is consistent:

   ```sh
   kubectl -n kubeflow scale deploy/seaweedfs --replicas=0
   ```

3. Take the snapshot. Set `volumeSnapshotClassName` to one of yours:

   ```yaml
   apiVersion: snapshot.storage.k8s.io/v1
   kind: VolumeSnapshot
   metadata:
     name: seaweedfs-backup
     namespace: kubeflow
   spec:
     volumeSnapshotClassName: <your-class>
     source:
       persistentVolumeClaimName: seaweedfs-pvc
   ```

4. Wait until `kubectl -n kubeflow get volumesnapshot seaweedfs-backup` shows `READYTOUSE` `true`.
5. [Resume ArgoCD](#pause-argocd). It scales SeaweedFS back to 1, because upstream's Deployment sets
   `replicas: 1`.

Restore: make the PVC from the snapshot **before** the `pipelines` module creates it.
See [Restore order](#restore-order), step 4. The PVC must have the same name, size and access mode as upstream's:

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: seaweedfs-pvc
  namespace: kubeflow
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests:
      storage: 20Gi
  dataSource:
    apiGroup: snapshot.storage.k8s.io
    kind: VolumeSnapshot
    name: seaweedfs-backup
```

Create it with `kubectl create -f`, not `kubectl apply`, so no `last-applied-configuration` annotation with
`dataSource` is left behind. ArgoCD then adopts the PVC. Keelson syncs with server-side apply and upstream's
manifest does not set `dataSource`, so ArgoCD leaves that field alone.

On a new cluster, the snapshot is not there yet. Import it first, as a `VolumeSnapshotContent` with your
provider's snapshot handle; your CSI driver's documentation has the steps. A backup tool such as Velero can do
this for you. Keelson does not install or test one.

Not yet verified end to end.

### Option B: S3 copy

This copies the objects only, through the S3 API. It works without snapshots, for example on Kind.
It needs the AWS CLI on your machine.

Back up:

```sh
kubectl -n kubeflow port-forward svc/seaweedfs 8333:8333 &
sleep 2
export AWS_DEFAULT_REGION=us-east-1
export AWS_ACCESS_KEY_ID=$(kubectl -n kubeflow get secret mlpipeline-minio-artifact -o jsonpath='{.data.accesskey}' | base64 -d)
export AWS_SECRET_ACCESS_KEY=$(kubectl -n kubeflow get secret mlpipeline-minio-artifact -o jsonpath='{.data.secretkey}' | base64 -d)
aws s3 sync s3://mlpipeline ./mlpipeline --endpoint-url http://localhost:8333
kill %1
```

These are the keys of SeaweedFS's admin user `kubeflow-admin`. That this user can list the whole bucket, past the
per-profile bucket policy, is not yet verified end to end.

Restore with the same commands and the arguments of `aws s3 sync` swapped (`./mlpipeline s3://mlpipeline`).

The copy does not carry the per-profile S3 users. Each profile's `mlpipeline-minio-artifact` Secret holds keys
for one of them. On a new cluster that follows the [Restore order](#restore-order), the Secrets are made fresh
against the new SeaweedFS, and they work. Only when the Secrets are older than the SeaweedFS data, for example
on the same cluster after `seaweedfs-pvc` was lost, do their keys stop working. Then, in each profile
namespace, delete the Secret and restart the artifact server, which reads the keys at start. The KFP profile
controller makes a new user and Secret:

```sh
kubectl -n team-vision delete secret mlpipeline-minio-artifact
kubectl -n team-vision rollout restart deploy/ml-pipeline-ui-artifact
```

Run the restart after the new Secret exists. Skip it if the namespace has no `ml-pipeline-ui-artifact`.

Not yet verified end to end.

Why not `weed export`: SeaweedFS's documentation says it reads one raw volume file and does not keep the bucket
paths that KFP uses. This has not been run.

## Values and profiles

Your values and the profiles in `profiles[]` live in Git. Keelson renders them again on a new cluster.
Keep the root Application's manifest in Git too ([ArgoCD setup](../argocd.md#install-with-a-root-application-recommended)).

Keelson never creates the Secrets that your values name in a `secretRef` (OIDC client, cookie, Dex
connectors, external MySQL and others). Keep them in your secret store. They must exist before ArgoCD syncs.

## Objects that are not in Git

Some objects exist only in the cluster:

- profiles that users made in the dashboard, not in `profiles[]`;
- contributors added in the dashboard ([Profiles](../configuration/profiles.md#git-is-the-source-of-truth));
- Workspaces, PodDefaults, recurring runs (`ScheduledWorkflow`), and Secrets and ConfigMaps that users made in
  profile namespaces.

The simplest fix for contributors is to move them into `profiles[]` in Git before the backup. Otherwise export them.

Export the objects without the fields that the cluster sets. This needs `jq`. The label selector skips the objects
that Keelson renders from Git:

```sh
CLEAN='.items[] |= del(.metadata.uid, .metadata.resourceVersion, .metadata.creationTimestamp, .metadata.managedFields, .metadata.annotations["kubectl.kubernetes.io/last-applied-configuration"], .status)'
kubectl get profiles.kubeflow.org -l 'app.kubernetes.io/part-of!=keelson' -o json | jq "$CLEAN" > profiles.json
kubectl -n team-vision get workspaces.kubeflow.org,poddefaults.kubeflow.org,scheduledworkflows.kubeflow.org -o json \
  | jq "$CLEAN" > team-vision.json
kubectl -n team-vision get rolebindings.rbac.authorization.k8s.io,authorizationpolicies.security.istio.io \
  -l 'app.kubernetes.io/part-of!=keelson' -o json \
  | jq '.items |= map(select(.metadata.annotations.role == "edit" or .metadata.annotations.role == "view"))' \
  | jq "$CLEAN" > team-vision-contributors.json
```

Run the last two commands for each profile namespace. The contributors export keeps only the objects that the
dashboard's **Manage contributors** made (annotations `user` and `role`). Add `secrets` and `configmaps` to the
second command only for the ones users made.
Do not restore `mlpipeline-minio-artifact` or service-account tokens: controllers make those.

Not yet verified end to end.

## Workspaces

A Workspace mounts PVCs that must already exist in its namespace. Users choose their names. List them:

```sh
kubectl get workspaces.kubeflow.org -A \
  -o custom-columns=NAMESPACE:.metadata.namespace,NAME:.metadata.name,HOME:.spec.podTemplate.volumes.home,DATA:.spec.podTemplate.volumes.data[*].pvcName
```

Back up each PVC with a `VolumeSnapshot`, as for [`seaweedfs-pvc`](#option-a-volume-snapshot). For a consistent
copy, pause the Workspace first (`spec.paused: true`, or **Stop** in the UI). Keelson does not manage Workspaces,
so ArgoCD does not undo the pause.

Restore each PVC from its snapshot with the same name and labels, in the same namespace, before you re-apply the
Workspace that mounts it.

Not yet verified end to end.

## Restore order

1. Put the Secrets that your values name in a `secretRef` into the new cluster.
2. Install Keelson at the **same release**, from the same values in Git. If you restore volumes from snapshots, add
   this for now, so that upstream's empty PVCs are not made first:

   ```yaml
   modules:
     pipelines:
       enabled: false
   ```

3. Wait until every Application is `Synced` and `Healthy`. Your `profiles[]` come back. Apply `profiles.json`
   (it holds only the profiles that were not in Git), wait for their namespaces, then apply each
   `team-vision-contributors.json`.
4. Pipelines:
   - With snapshots of both PVCs: make `seaweedfs-pvc` and `mysql-pv-claim` in `kubeflow` from the snapshots,
     then turn `pipelines` back on in values.
   - With a SeaweedFS snapshot and a MySQL dump (the common case): make `seaweedfs-pvc` from its snapshot, turn
     `pipelines` on, wait until it is `Healthy`, then load the dump.
   - With `mysqldump` and the S3 copy: turn `pipelines` on, wait until it is `Healthy`, then load the dump and
     sync the objects.
5. Workspaces: restore the PVCs, then apply each namespace's export (`team-vision.json`). This also brings back
   the `ScheduledWorkflow`s, so do it after the database.
6. Check: log in, open an old pipeline run and one of its artifacts, and start a restored Workspace.

Not yet verified end to end.
