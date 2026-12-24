# Recover from a failed upgrade

This page is for one failure: ArgoCD has applied a newer CRD, and the new controller does not come up.
A Git revert brings back the old controller. It does not move stored objects back to the old API version.

No Keelson release has had this failure yet. Every release from `v0.1.0` to `v0.5.1` pins upstream `26.10.0`,
so no Keelson upgrade has changed a CRD's versions. The full recovery is **not yet verified end to end**.
The API server's behaviour was checked on a Kubernetes v1.37.0 API server with a test CRD.
Every command here ran there, except those marked *(not run)*.

## What a failed upgrade looks like

The root Application updates the module Applications wave by wave, and each wave waits for the one
before to be Healthy ([sync waves](../argocd.md#sync-waves)). When a controller fails, the upgrade stops at
its wave. Lower waves run the new release. Higher waves still run the old one. The failed Application
retries its sync 10 times over about 30 minutes, then stays `Degraded` or `Progressing`.

ArgoCD's **Rollback** button does not help. It refuses an Application with automated sync
("rollback cannot be initiated when auto-sync is enabled", ArgoCD v3.6.4), and every Keelson Application has it.
A rollback in Keelson is a change of the release tag, in Git or with `kubectl`.

## Before every upgrade

1. Take a [backup](backup-restore.md).
2. Save each CRD's versions to a file:

   ```sh
   kubectl get crd -o custom-columns='NAME:.metadata.name,VERSIONS:.spec.versions[*].name,STORED:.status.storedVersions[*],CONVERSION:.spec.conversion.strategy' > crds-before.txt
   ```

   `VERSIONS` are the versions the CRD defines. `STORED` (`status.storedVersions`) lists every version that
   has ever been the storage version. The API server adds a version there as soon as a CRD makes it the
   storage version, before any object is written.

3. Export the custom resources of the modules you upgrade. This example takes every CRD of KServe:

   ```sh
   kubectl get crd -o name | grep serving.kserve.io | cut -d/ -f2 | xargs -I{} sh -c 'kubectl get {} -A -o yaml > {}.yaml'
   ```

   This is a safety copy, not a tested restore. The [restore order](backup-restore.md#restore-order) does
   not use it.

## Find out where you are

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
  -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,REVISION:.spec.source.targetRevision
kubectl -n argocd get application <module> -o jsonpath='{.status.operationState.message}'
kubectl -n <namespace> get deploy,pods
kubectl -n <namespace> logs deploy/<controller> --previous   # (not run)
```

Then save the CRD versions again, into `crds-after.txt`, with the command above, and compare:

```sh
diff crds-before.txt crds-after.txt
```

## Choose a path

Two rules come first. Never delete a CRD to reset it: that deletes every object of its kind. Never edit
`status.storedVersions` by hand, unless the upstream component's upgrade notes tell you to.

| What you see | Path |
|---|---|
| The CRD is applied. The controller fails for a reason you can fix: image pull, webhook certificate, quota, a missing Secret | [Roll forward](#roll-forward). This is the default. |
| `diff` shows no change in `VERSIONS` and `STORED` for the failed module's CRDs | [Roll back](#roll-back). It is safe for API versions. |
| `STORED` gained a version, and the old release's CRD still defines it | [Roll back](#roll-back), with the two checks in that section. |
| `STORED` lists a version that the old release's CRD does not define | Do not roll back: the API server refuses the old CRD. [Roll forward](#roll-forward). If you cannot, [restore](#restore). |
| Objects are lost or unreadable, or the new release migrated a database | [Restore](#restore). |

## Roll forward

Fix the cause and let ArgoCD finish. The new CRD stays, so stored objects are not touched.

- Read the controller's events and logs from the commands above.
- To change the module's objects by hand while you fix it, [pause ArgoCD](backup-restore.md#pause-argocd) first.
  Self-heal undoes a manual change within seconds.
- If the fix is a value, change it in Git on the same release.
- If the sync failed and its retries ran out, ArgoCD does not sync the same revision again by itself
  ("Automated Sync Semantics", ArgoCD v3.6.4 docs). After the fix, start a sync in the ArgoCD UI, or run
  `argocd app sync <module>` *(not run)*.

## Roll back

Set the root Application back to the old release tag. If Git or a parent Application manages it, change it there:

```sh
kubectl -n argocd patch application keelson --type merge -p '{"spec":{"source":{"targetRevision":"<old tag>"}}}'
```

With plain Helm, run `helm upgrade` with `--version <old version>` and the same values *(not run)*.

ArgoCD then applies the old CRD over the new one. CRDs carry `Prune=false`
([ADR 0011](../adr/0011-argocd-never-prunes-crds-and-pvcs.md)), so no CRD and no object is deleted.

When `STORED` gained a version, check two things:

- **A conversion webhook.** If `CONVERSION` is `Webhook`, a read at any version other than the stored one
  calls the webhook. The controller that serves the webhook must be Running first.
- **Fields of the new schema.** A read at the old version does not show a field that only the new
  version defines. The next write at the old version drops that field for good, for example when the old
  controller updates the object.

When `STORED` lists a version that the old CRD does not define, the API server refuses the old CRD:

```text
The CustomResourceDefinition "widgets.example.com" is invalid: status.storedVersions[1]: Invalid value: "v2": missing from spec.versions; v2 was previously a storage version, and must remain in spec.versions until a storage migration ensures no data remains persisted in v2 and removes v2 from status.storedVersions
```

That message came from `kubectl apply --server-side` on the API server, with a test CRD `widgets`. The
Application then fails its sync and retries. That ArgoCD shows this message in
`status.operationState.message` is not yet verified end to end.

## Restore

Restore on the **old** release, as in [Backup and restore](backup-restore.md#restore-order). The database
schema belongs to the pinned upstream release. If the new release migrated a database, restore the dump
that you took before the upgrade.

## Worked example: KServe `LLMInferenceService`

At upstream `26.10.0`, the `kserve` module ships `llminferenceservices.serving.kserve.io`. It serves
`v1alpha1` and `v1alpha2`, stores `v1alpha2`, and converts through the Service `llmisvc-webhook-server-service`
in namespace `kserve`. The Deployment `llmisvc-controller-manager` serves that webhook.

When that controller is down, a read at `v1alpha2` works and a read at `v1alpha1` fails:

```sh
kubectl get llminferenceservices.v1alpha2.serving.kserve.io -A
kubectl get llminferenceservices.v1alpha1.serving.kserve.io -A
kubectl -n kserve get deploy llmisvc-controller-manager
```

The second command printed `Error from server (StorageReadError)`, with
`conversion webhook for serving.kserve.io/v1alpha2, Kind=LLMInferenceService failed`. That run used upstream's
CRD on the bare API server, with no webhook Service. On a cluster, the end of the message names the reason
the webhook failed. The same check on a Keelson install, with the controller scaled to 0, is not yet verified end to end.

Other CRDs to watch at `26.10.0`: 12 Istio CRDs and `profiles.kubeflow.org` define two or three versions with
no conversion webhook. `telemetries.telemetry.istio.io` stores `v1alpha1` though it also defines `v1`, so a
later Istio can change its storage version. `llminferenceserviceconfigs.serving.kserve.io` uses the same
webhook as the example. `jobsets.jobset.x-k8s.io` (module `trainer`) uses a webhook too, but defines one version only.

## What Keelson does not do

- It does not roll back by itself.
- It does not migrate stored objects to another version. That is the upstream component's job.
- It does not edit upstream CRDs to make a rollback work (rule 1: wrap, don't copy).
