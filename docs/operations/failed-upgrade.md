# Recover from a failed upgrade

This page is mainly for one failure: ArgoCD has applied a newer CRD, and the new controller does not come up.
[Under Flux](#under-flux) also covers an upgrade that stops at a field that cannot change.
A Git revert brings back the old controller. It does not move stored objects back to the old API version.

No Keelson release has had this failure yet. Every release from `v0.1.0` to `v0.6.0` pins upstream `26.10.0`,
so no Keelson upgrade has changed a CRD's versions. The full recovery is **not yet verified end to end**.
The API server's behaviour was checked on a bare Kubernetes v1.37.0 API server with a test CRD.
Every command here ran there, except those marked *(not run)*. There was no ArgoCD and no kubelet, so the
ArgoCD commands proved their syntax only, and `get deploy` could only return objects made by hand or NotFound.

## What a failed upgrade looks like

The root Application updates the module Applications wave by wave, and each wave waits for the one
before to be Healthy ([sync waves](../argocd.md#sync-waves)). When a controller fails, the upgrade stops at
its wave. Lower waves run the new release. Higher waves still run the old one. The failed Application
retries its sync 10 times over about 30 minutes, then stays `Degraded` or `Progressing`.

Don't use ArgoCD's **Rollback** button. It refuses an Application with automated sync
("rollback cannot be initiated when auto-sync is enabled", ArgoCD v3.6.4), and every Keelson Application has it.
A rollback in Keelson is a change of the release tag, in Git or with `kubectl`.

## Under Flux

This section is for `gitops.engine: flux` (experimental). The roll-back command below was run on Kind, from a **finished** upgrade
(#448). It was also run once from an upgrade that was stuck in a [rehearsal](#a-field-that-cannot-change), and not from an interrupted
one. The other points are **not yet verified end to end**, unless they say what was run.
The [table of paths](#choose-a-path) is the same for both engines: the API server's rules do not change. These points differ:

- **Order.** There are no waves. Kustomizations that depend on the failed one wait for it. The HelmReleases
  (`keelson-profiles`, `keelson-profiles-access`, `keelson-tls`) do not wait, so they can already run the new release.
- **Retries.** Flux does not run out of retries. A failed Kustomization retries every minute, a failed HelmRelease every 30 seconds.
- **No automatic rollback.** Flux does not go back to the old Helm release by itself.
- **Find out where you are.** List the objects, then read the message of the one that is not Ready
  ([how to read it](../troubleshooting/applications.md#under-flux)):

  ```sh
  kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson
  ```

- **Roll forward.** Fix the cause. Flux tries again by itself. To change objects by hand first, [pause Flux](backup-restore.md#pause-flux).
- **Roll back.** First use the [table of paths](#choose-a-path). Roll back only if it says so: the command does not undo a CRD
  storage change or a database migration. If you paused Flux, resume it first. Then run `helm upgrade` with the old version and the
  values file you used with the old version. It must be a release that supports Flux (v0.6.0 or later). If Git manages the release,
  change the version there *(not run)*:

  ```sh
  helm -n flux-system upgrade keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version <old version> -f <old values file>
  ```

  If a HelmRelease installs Keelson, change `ref.tag` of your `OCIRepository` in Git to the old version instead
  ([Upgrade Keelson](../flux.md#upgrade-keelson)) *(not run)*.

  Flux then walks back the same way it came. In the run, every object was Ready on v0.6.0 again after about 1 minute, or after 3 to
  4 minutes when the upstream tag went back too. The six Deployments whose image had changed had their old image again, with the same
  UID. A Workspace, its volume claim and a finished pipeline run kept their identity. The run did not check that the Workspace was
  Running again, and did not read a file from its volume.
- **If `helm upgrade` itself was interrupted** *(not run)*. Look at the release first:

  ```sh
  helm -n flux-system status keelson
  helm -n flux-system history keelson
  ```

  First make sure that no other `helm` command or CI job is still running on this release.

  With status `deployed` or `failed`, run `helm upgrade` again to the new version. To go to the old version instead, use the
  [table of paths](#choose-a-path) first, as for any roll back.

  With `pending-upgrade`, Helm refuses a new upgrade. `helm rollback` clears that, but it is a real roll back: Flux starts to go back
  to the old release at once. So use the [table of paths](#choose-a-path) first. If it says not to roll back, stop and ask in an
  issue. *(not run)*

  If a HelmRelease installs Keelson, don't run `helm` on the release. Read its message, and change `ref.tag` of your `OCIRepository`
  in Git if you go back ([Upgrade Keelson](../flux.md#upgrade-keelson)) *(not run)*.

### A field that cannot change

Some fields cannot change on a live object, for example `spec.selector` of a Deployment. When a new upstream tag changes one, Flux
cannot apply the object. It does not delete and recreate it.

**What was run** (#448, [51794161864](https://github.com/abhishekpcnair/keelson/actions/runs/51794161864), on Kind): a rehearsal, not a real upstream change. On a v0.6.0 install, the Deployment
`workspaces-backend` was replaced by hand with a copy that has another `spec.selector`. Then the release was upgraded to a chart with a
new version and a new upstream tag. So the object in the cluster differed from **both** tags. No Keelson upgrade has met a real change
of this kind yet.

What you see:

- The Kustomization of the module stays not Ready, with reason `ReconciliationFailed`, and retries. In the run, `workspaces` was still
  failing after 8 minutes.
- Kustomizations that depend on it wait, with `dependency 'flux-system/workspaces' is not ready`. In the run that was `workspace-kinds`.
- Everything else finishes. In the run, the 12 other Kustomizations and both profile releases were Ready on the new version.
- The module keeps its old revision. The run did not record whether Flux applied the module's other objects.

Read the message of the Kustomization. The command shows it between retries too:

```sh
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io <module> \
  -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}'
```

It names the object and the field. In the run:

```text
Deployment/kubeflow-workspaces/workspaces-backend dry-run failed (Invalid): Deployment.apps "workspaces-backend" is invalid: spec.selector: Invalid value: {"matchLabels":{"app":"workspaces-backend","app.kubernetes.io/component":"api","app.kubernetes.io/name":"workspaces-backend","app.kubernetes.io/part-of":"kubeflow-workspaces"}}: field is immutable
```

Then use the [table of paths](#choose-a-path) first. Roll back only if it says so. You have two ways out:

- **Delete the named object, so that Flux creates it again.** Do this only for a **Deployment, a DaemonSet or a Job**. Its pods stop
  until the new ones run.

  ```sh
  kubectl -n <namespace of the object> delete deployment <name of the object>
  ```

  In the run, Flux created the Deployment again with the selector and image of the new tag, and every object was Ready 81 seconds
  after the delete. The Workspace and its volume claim kept their UID.
- **Roll back**, as above. In the run, a roll back from this state did not clear it: the other modules went back to the old
  version and were Ready after about 3 minutes, but `workspaces` showed the same message and stayed on the new tag. That is because
  the changed object differed from both tags. With a real upstream change, the old tag still fits the object, as long as you have
  not deleted it *(not run)*.

If you deleted the object and roll back later, the roll back meets the same wall in the other direction: the object now has the new
value. Delete the object again *(not run)*.

For any other kind, do not delete. Roll back, or ask in an issue first. A StatefulSet owns volume claims, and a Service or a custom
resource can hold state that other objects use. **If the message names a PersistentVolumeClaim, never delete it:** that deletes the
data. Roll back, and restore from a [backup](backup-restore.md) if the roll back does not fit. Never delete a CRD or a Namespace this way.

### A profile namespace is missing

`keelson-profiles-access` holds the bindings of every profile. A Helm upgrade stops at the first object it cannot
create, and deletes nothing in that try. So when the namespace of one profile does not exist, access changes in
**all** profiles wait. A contributor you removed from another profile **keeps access** until then.

This is normal for one or two retries after you add a profile. If it lasts, read the message. It names the object:

```sh
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io keelson-profiles-access \
  -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}'
```

It starts with `Helm upgrade failed for release kubeflow/keelson-profiles-access` and ends with the cause, for example
`namespaces "team-b" not found`. To clear it, do one of these:

- **Fix the profile.** Read why the profile controller made no namespace: `kubectl describe profile team-b`. When the
  namespace appears, the next retry finishes the upgrade.
- **Remove the profile** from `profiles[]` and run `helm upgrade`. The `Profile` object stays
  ([Remove a profile](../configuration/profiles.md#remove-a-profile)).

Then check that the release is Ready and that the removed contributor's RoleBinding is gone.

## Before every upgrade

1. Take a [backup](backup-restore.md).
2. Save each CRD's versions to a file:

   ```sh
   kubectl get crd -o custom-columns='NAME:.metadata.name,VERSIONS:.spec.versions[*].name,STORED:.status.storedVersions[*],CONVERSION:.spec.conversion.strategy' > crds-before.txt
   ```

   `VERSIONS` are the versions the CRD defines. `STORED` (`status.storedVersions`) lists every version that
   has ever been the storage version, until a storage migration removes it. The API server adds a version
   there as soon as a CRD makes it the storage version, before any object is written.

3. Export the custom resources of the modules you upgrade. This example takes all 20 CRDs of the `kserve` module:

   ```sh
   kubectl get crd -o name | grep -E 'serving.kserve.io|llm-d.ai|inference.networking' | cut -d/ -f2 | xargs -I{} sh -c 'kubectl get {} -A -o yaml > {}.yaml'
   ```

   This is a safety copy, not a tested restore. The [restore order](backup-restore.md#restore-order) does
   not use it. The modules that ship CRDs have `crds` in their `keep:` list in
   [`charts/keelson/modules/*.yaml`](https://github.com/abhishekpcnair/keelson/tree/main/charts/keelson/modules);
   their `path` is the upstream directory the CRDs come from.

## Find out where you are

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
  -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status
kubectl -n argocd get application keelson -o jsonpath='{.spec.source.targetRevision} {.status.sync.revision}'
kubectl -n argocd get application <module> -o jsonpath='{.status.operationState.message}'
kubectl -n <namespace> get deploy,pods
kubectl -n <namespace> logs deploy/<controller> --previous   # (not run)
```

Module Applications show the upstream tag as their revision, the same in every release. The root
Application's `.status.sync.revision` is the Keelson release it last synced.

Then save the CRD versions again, into `crds-after.txt`, with the command above, and compare:

```sh
diff crds-before.txt crds-after.txt
```

## Choose a path

Two rules come first. Never delete a CRD to reset it: that deletes every object of its kind. Never edit
`status.storedVersions` by hand, unless the upstream component's upgrade notes tell you to.

Use the first row that matches.

| What you see | Path |
|---|---|
| Objects are lost or unreadable, or the new release migrated a database. To find out, read the release notes of KFP, Katib, Model Registry and MLflow for the versions in the new release | [Restore](#restore). |
| `STORED` lists a version that the old release's CRD does not define | Do not roll back: the API server refuses the old CRD. [Roll forward](#roll-forward). If you cannot, [restore](#restore). |
| The CRD is applied. The controller fails for a reason you can fix: image pull, webhook certificate, quota, a missing Secret | [Roll forward](#roll-forward). This is the default. |
| `diff` shows no change in `VERSIONS` or `STORED` for **any** CRD | [Roll back](#roll-back). It is safe for API versions. Fields that the new release added to an existing version are dropped the same way ([see below](#roll-back)). (API server checks only; not yet on Kind.) |
| `STORED` gained a version, and the old release's CRD still defines it | [Roll back](#roll-back), with the two checks in that section. If objects use fields only the new version has, or the old controller can't serve the conversion webhook, roll forward instead. (API server checks only; not yet on Kind.) |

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

A rollback reverts every module, not only the failed one. Apply the two `STORED` rows of the table
to every CRD in the diff.

If you paused ArgoCD, resume the root Application first. If a sync operation is still running on the new
revision, stop it with `argocd app terminate-op keelson` *(not run)*.
Then set the root Application back to the old release tag. If Git or a parent Application manages it, change it there:

```sh
kubectl -n argocd patch application keelson --type merge -p '{"spec":{"source":{"targetRevision":"<old tag>"}}}'
```

With plain Helm, run `helm upgrade` with `--version <old version>` and the same values *(not run)*.

ArgoCD doesn't track CRDs, so a revert never deletes one or its objects
([ADR 0011](../adr/0011-argocd-never-prunes-crds-and-pvcs.md), amendment #334). It does apply the old CRD over the new one.

When `STORED` gained a version, check two things:

- **A conversion webhook.** If `CONVERSION` is `Webhook`, a read or write at a version other than the one
  the object is stored at calls the webhook. The controller that serves the webhook must be Running first.
- **Fields of the new schema.** A read at the old version does not show a field that only the new
  version defines. The next write at the old version drops that field for good, for example when the old
  controller updates the object. Fields that the new release added to a version that both releases define
  are dropped the same way.

When `STORED` lists a version that the old CRD does not define, the API server refuses the old CRD:

```text
The CustomResourceDefinition "widgets.example.com" is invalid: status.storedVersions[1]: Invalid value: "v2": missing from spec.versions; v2 was previously a storage version, and must remain in spec.versions until a storage migration ensures no data remains persisted in v2 and removes v2 from status.storedVersions
```

That message came from `kubectl apply --server-side` on the API server, with a test CRD `widgets`. That ArgoCD then fails the sync and retries, and shows this message in
`status.operationState.message`, is not yet verified end to end.

## Restore

Restore on the **old** release, as in [Backup and restore](backup-restore.md#restore-order). The database
schema belongs to the pinned upstream release. If the new release migrated a database, restore the dump
that you took before the upgrade.

## Worked example: KServe `LLMInferenceService`

At upstream `26.10.0`, the `kserve` module ships `llminferenceservices.serving.kserve.io`. It serves
`v1alpha1` and `v1alpha2`, stores `v1alpha2`, and converts through the Service `llmisvc-webhook-server-service`
in namespace `kserve`. The Deployment `llmisvc-controller-manager` serves that webhook.

When that controller is down, for objects stored at `v1alpha2`, a read at `v1alpha2` works and a read at `v1alpha1` fails:

```sh
kubectl get llminferenceservices.v1alpha2.serving.kserve.io -A
kubectl get llminferenceservices.v1alpha1.serving.kserve.io -A
kubectl -n kserve get deploy llmisvc-controller-manager
```

The second command printed `Error from server (StorageReadError)`, with
`conversion webhook for serving.kserve.io/v1alpha2, Kind=LLMInferenceService failed`. That run used upstream's
CRD on the bare API server, with no webhook Service. On a cluster, the end of the message names the reason
the webhook failed. The same check on a Keelson install, with the controller scaled to 0, is not yet verified end to end.

Other CRDs to watch at `26.10.0`:

- 11 Istio CRDs and `profiles.kubeflow.org` define two or three versions, with no conversion webhook.
- `telemetries.telemetry.istio.io`, one of the 11, stores `v1alpha1` though it also defines `v1`. A later
  Istio can change its storage version.
- `llminferenceserviceconfigs.serving.kserve.io` uses the same webhook as the example.
- `jobsets.jobset.x-k8s.io` (module `trainer`) uses a webhook too, but defines one version only.

## What Keelson does not do

- It does not roll back by itself.
- It does not migrate stored objects to another version. That is the upstream component's job.
- It does not edit upstream CRDs to make a rollback work (rule 1: wrap, don't copy).
