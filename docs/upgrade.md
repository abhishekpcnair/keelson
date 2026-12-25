# Upgrade Keelson

An upgrade moves your install to a newer Keelson release. Each release pins one upstream Kubeflow
version, the chart's `appVersion`.

The release matrix runs an automated upgrade test on Kind (`make e2e-upgrade`, #191): it installs the
previous release tag, upgrades to the new chart with the same values, and reruns the smoke tests.
It also checks that a pipeline run and a workspace made before the upgrade are still there after it,
with the same state and volume (#236, not yet verified end to end).
An upgrade through the root Application passes on Kind in CI: `v0.2.0` to a commit of the `0.3.0` chart
([verification ledger](verification.md)). An upgrade with plain `helm upgrade` passes there with MLflow on:
`v0.5.1` to a commit of the `0.5.1` chart ([run 51574310531](https://github.com/abhishekpcnair/keelson/actions/runs/51574310531)).
The `profiles` test with `helm upgrade`, and an upgrade on AKS, are **not yet verified end to end**. The AKS upgrade is on the release checklist ("Upgrade from the previous minor release").

## How to upgrade

1. Read the release notes in [`CHANGELOG.md`](https://github.com/abhishekpcnair/keelson/blob/main/CHANGELOG.md) for every release between yours and
   the new one, and the section for your step [below](#notes-per-release).
   Take a [backup](operations/backup-restore.md) and save the CRD versions
   ([Before every upgrade](operations/failed-upgrade.md#before-every-upgrade)):

   ```sh
   kubectl get crd -o custom-columns='NAME:.metadata.name,VERSIONS:.spec.versions[*].name,STORED:.status.storedVersions[*],CONVERSION:.spec.conversion.strategy' > crds-before.txt
   ```
2. Re-apply the ArgoCD health checks from the new release. The file can change between releases (#163).
   Take it from the new release tag, not from an old checkout:

   ```sh
   curl -fsSLo argocd-cm-health.yaml \
     https://raw.githubusercontent.com/abhishekpcnair/keelson/v0.6.0/hack/argocd/argocd-cm-health.yaml
   kubectl -n argocd patch configmap argocd-cm --type merge --patch-file argocd-cm-health.yaml
   ```

3. Move to the new release.
   - **Root Application** (recommended, [ArgoCD setup](argocd.md#install-with-a-root-application-recommended)):
     change `targetRevision` to the new release tag, in Git or with `kubectl`:

     ```sh
     kubectl -n argocd patch application keelson --type merge \
       -p '{"spec":{"source":{"targetRevision":"v0.6.0"}}}'
     ```

     If Git or a parent Application manages your root Application, change `targetRevision` there; a
     `kubectl` patch is reverted.

   - **Plain Helm:** run `helm upgrade` with the new version and the same values file:

     ```sh
     helm upgrade keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.6.0 -f values.yaml
     ```

4. Wait, then [check the install](#after-an-upgrade).

Never use a branch as `targetRevision`. Use a release tag or a commit SHA.

## What ArgoCD does

The root Application renders the new chart and updates the module Applications.

- **Sync waves order the update.** The root Application updates the Applications wave by wave, from
  cert-manager (wave -100) up ([sync waves](argocd.md#sync-waves)). Each wave waits until the one before is
  Healthy. This needs the health checks from step 2. With plain Helm, every Application changes at once.
- **Each module Application syncs on its own.** Every Application has `automated` sync with `prune: true`
  and `selfHeal: true`, and `ServerSideApply=true`. A failed sync retries 10 times, with a backoff from 10
  seconds up to 5 minutes, so about 30 minutes in all.
- **Removed objects are deleted, except Profiles, CRDs, PVCs and Namespaces.** With `prune: true`, ArgoCD deletes an
  object that the new release no longer renders. Keelson protects `Profile`s and, from v0.5, every CRD,
  PVC and Namespace of a kustomize module (`Prune=false`, [What ArgoCD never prunes](argocd.md#what-argocd-never-prunes)).
  If a new upstream release (for example 27.03 in v0.7) drops or renames a CRD or a PVC, the old one stays.
  A PVC's Application shows it as requiring a prune and stays OutOfSync. A CRD just drops out of its
  Application, because ArgoCD never puts its tracking annotation on a CRD. Delete either by hand with `kubectl delete`
  when you no longer need it. The `mlflow` PVC is not protected. Back up first.
- **Let v0.5 sync once before you change a source path.** ArgoCD reads `Prune=false` from the live object.
  Upgrade from v0.4 first, wait until every Application is Synced, then change `appSpecOverride.source.path`.
- **New modules do not appear by themselves.** Add-on modules are opt-in
  ([ADR 0008](adr/0008-add-on-modules-are-opt-in.md)). A per-profile module, such as MLflow, renders nothing
  until a profile turns it on ([ADR 0009](adr/0009-per-profile-module-instances.md)).
- **A module you turn off keeps running.** ArgoCD deletes its Application, but keeps what it deployed
  ([Modules](modules/README.md#turning-a-module-off-leaves-its-resources-running)).
- **Keelson components follow the chart.** `keelson-profiles`, `keelson-tls` and `keelson-mlflow` pull this
  chart from `keelson.selfSource`. When `keelson.selfSource.targetRevision` is empty (the default), they use
  the new chart version. If you set it, change it too.

Overrides in `advanced.modules.<name>.appSpecOverride` are not supported and can break on an upgrade.
Check them against the new release.

## What Flux does

This section is for `gitops.engine: flux` (experimental). The first upgrade under Flux is from v0.6.0.

**What was run** (#448, on Kind with Flux 2.10.2): v0.6.0 from the registry, then `helm upgrade` to the chart under test
with the same values, then the [way back](operations/failed-upgrade.md#under-flux) to v0.6.0. One scope kept the upstream tag. One
also moved it, from `26.10.0-rc1` to `26.10.0`. Every object was Ready each time, and no workload or data object was lost or replaced.
The chart under test had a new version and the templates of v0.6.0: no chart file had changed since that tag. It came from a
test registry, so the upgrade also set `keelson.selfSource.*`. **Not run:** an upgrade that removes an object
from the source or moves one between modules. A field that cannot change was run as a rehearsal only. The points below marked
*(read in source)* rest on the Flux 2.10 and Helm source code only ([ADR 0012](adr/0012-flux-engine.md)).

Skip step 2 above: the health checks are for ArgoCD. In step 3, use Helm, with the namespace you installed into:

```sh
helm -n flux-system upgrade keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version <new version> -f values.yaml
```

If a HelmRelease installs Keelson, change `ref.tag` of your `OCIRepository` in Git instead ([Upgrade Keelson](flux.md#upgrade-keelson)).
A run has moved the tag between two versions with the same content. No upgrade between two releases has been run this way.

- **A new chart version is a new chart source.** `keelson-chart-0-6-0` goes and the source of the new version appears.
  The two profile releases are upgraded in place.
- **A new upstream tag is a new source object.** Its name holds the tag, for example `keelson-upstream-26-10-0`.
  Each Kustomization moves to the new source, path and patches in one step. New patches never meet the old tag *(read in source)*.
  Helm creates the new source before it changes a Kustomization, and deletes the old one last *(read in source)*.
- **A new upstream tag rolls out like a first install.** Each Kustomization waits until its dependencies have applied the new tag
  *(read in source)*. On Kind this took 3 to 5 minutes.
- **Objects are not Ready for some minutes, and that is normal.** In the runs they showed `ArtifactFailed` for less than 30 seconds,
  then `DependencyNotReady`. In one of the two runs with a new upstream tag, `pipelines` also showed `BuildFailed` for about a minute and then became Ready by
  itself; the run did not record its message. So wait a few minutes. If an object is still not Ready then, read its message
  ([how to read it](troubleshooting/applications.md#under-flux)).
- **Objects that stay in the source are changed in place.** In the run, six Deployments got a new image and kept their UID.
- **Objects that leave the source are deleted**, except CRDs, PVCs and Namespaces *(read in source)*.
- **A field that cannot change holds its module at not Ready.** For example a new `spec.selector` of a Deployment. Flux retries
  and never deletes the object to make it fit. The modules that depend on it wait, and the others finish. This was run as a
  rehearsal with one Deployment changed by hand. See
  [what you see and how to clear it](operations/failed-upgrade.md#a-field-that-cannot-change).
- **Kustomizations wait for each other.** `dependsOn` orders them, and Ready means healthy.
- **There is no enforced order between Kustomizations and HelmReleases.** `keelson-profiles`, `keelson-profiles-access` and
  `keelson-tls` can change before the modules they need. If that fails, they retry every 30 seconds.
  This is weaker than ArgoCD with a root Application, which orders all modules by wave.
- **An unhealthy dependency holds back later changes to its dependents.** For example, while `istio` is not Ready,
  a change to `dashboard` waits.
- **Platform health does not hold back access changes.** The two profile releases wait for no other Flux object.
- **A profile without a namespace does hold them back.** `keelson-profiles-access` then cannot finish an upgrade. A
  contributor you removed from **any** profile keeps access until you fix it
  ([how to see and clear it](operations/failed-upgrade.md#a-profile-namespace-is-missing)).
- **There is no automatic Helm rollback.** A failed release stays failed and retries.
- **Removed objects are deleted, except `Profile`s, TLS objects, CRDs, PVCs and Namespaces.** You cannot turn this protection off under Flux.

After the upgrade, every row must show `True` under `READY`:

```sh
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson
```

## Notes per release

### v0.1.0-alpha.1 to v0.1.0

- Remove the top-level `policy:` key from your values. The schema rejects it (#114).
- Rename your Secrets if they use upstream's names. The schema rejects `dex-passwords` in
  `auth.oidcClient.secretRef.name` and `auth.cookie.secretRef.name` (#120). It rejects `dex-oidc-client` and
  `dex-passwords` in a Dex connector's `secretRef.name` and `enterprise.rootCASecretRef.name` (#148).
- Re-apply the health checks (step 2). The `Application` check changed (#163).
- Tools that read the release `images.json` need the new format `{"modules", "digests"}` (#141).

### v0.1 to v0.2

- No new Applications. The six add-on modules (knative-serving, cluster-local-gateway, kserve, kserve-ui,
  katib, trainer) are off until you turn them on.
- Both releases pin upstream `26.10.0`. For every golden scenario of v0.1.0, the only change in v0.2.0 is
  the chart version that Keelson components pull (`targetRevision: 0.1.0` becomes `0.2.0`).
- New, optional value: `tls.acme.dns01.azureDNS.workloadIdentity` (#150).

### v0.2 to v0.3

- No new Applications. MLflow is opt-in per profile (`profiles[].mlflow.enabled`), and the Hub modules
  (`model-catalog`, `model-registry`) are off until you turn them on.
- Both releases pin upstream `26.10.0`. For every golden scenario of v0.2.0, the only change in v0.3.0 is
  the chart version that Keelson components pull (`0.2.0` becomes `0.3.0`).
- The AppProject allows one more source, MLflow's chart (`ghcr.io/mlflow/charts`), only when a profile
  turns MLflow on.

### v0.3 to v0.4

- No new Applications and no values changes. Both releases pin upstream `26.10.0`. For every golden
  scenario of v0.3.0, the only change in v0.4.0 is the chart version that Keelson components pull
  (`0.3.0` becomes `0.4.0`).
- `make verify` now checks values compatibility with the last release (#186).

### v0.4 to v0.4.1

- No new Applications and no values changes. Both releases pin upstream `26.10.0`. For every golden
  scenario of v0.4.0, the only change in v0.4.1 is the chart version that Keelson components pull
  (`0.4.0` becomes `0.4.1`).

### v0.4.1 to v0.4.2

- No new Applications and no values changes. Both releases pin upstream `26.10.0`. For every golden
  scenario of v0.4.1, the only change in v0.4.2 is the chart version that Keelson components pull
  (`0.4.1` becomes `0.4.2`).

### v0.4.2 to v0.5.0

- Behaviour change: ArgoCD no longer prunes the CRDs and PVCs that Keelson modules deploy
  (`argocd.pruneProtection`, #166).
- Re-apply `hack/argocd/argocd-cm-health.yaml` from `v0.5.0` (step 2 above): the `Application` health check now
  names the child Application and its sync phase in its message (#214).
- Behaviour change: ArgoCD no longer prunes the Namespaces that upstream ships, such as `kubeflow` and
  `istio-system` (`argocd.pruneProtection.namespaces`, #289).
- Model Registry: the REST API `/api/model_registry/` now admits only the profile's owner, contributors,
  viewers, groups and ServiceAccounts. Other users get `403` ([Hub access](modules/hub.md#access), #173).

### v0.5.0 to v0.5.1

- No values change is needed. The new settings are opt-in: `auth.clusterLocalGateway.requireJwt` (#172) and the
  `dashboard` block (#216).
- Every Keelson Application gains `spec.info` rows (Docs, Troubleshooting, Stability) that link to the
  installed release (#214). ArgoCD shows them in the Application's details; sync and health don't change.
- `hack/argocd/argocd-cm-health.yaml` changed only in a comment (it names ArgoCD v3.6.4), so re-applying it
  (step 2 above) changes nothing.

### v0.5.1 to v0.5.2

- **If a profile has MLflow on, back up its MLflow database before you change the Keelson version**
  ([below](#mlflow-3190-back-up-first), #367). The migration to MLflow `3.19.0` is one-way.
- No values change is needed, and no new Application appears by itself. Both releases pin upstream `26.10.0`.
  The new `spark-operator` module is opt-in and experimental ([Spark Operator](modules/spark.md), #206).
- With MLflow off, the only change in the rendered Applications is the chart version: in the links in
  `spec.info` and in the version that Keelson components pull (`0.5.1` becomes `0.5.2`).
- `hack/argocd/argocd-cm-health.yaml` changed only in comments, so re-applying it (step 2 above) changes nothing.
- If a tool of yours verifies the image list, change its `--type`
  ([below](#image-list-attestation-type), #229).
- If the upgrade fails, read [Recover from a failed upgrade](operations/failed-upgrade.md) (#368).

#### MLflow 3.19.0: back up first

`v0.5.2` pins MLflow's chart `3.19.0` (#367); `v0.5.1` had `3.18.1`. Each `mlflow-<profile>` moves to MLflow `3.19.0` on
its next sync. On start, MLflow `3.19.0` migrates the tracking database in place: it adds the table
`scorer_tags` and the column `endpoints.exclude_content`. After that, MLflow `3.18.1` refuses to start on the
database (`Detected out-of-date database schema`). A Git revert does not undo the migration.

- **Back up first, while v0.5.1 (MLflow `3.18.1`) is still running.** The migration starts as soon as the
  root Application syncs the new release. Each profile has its own MLflow, so back up each one. For SQLite on
  the `mlflow` PVC, copy the file out of each profile's pod:

  ```sh
  kubectl -n team-a exec deploy/mlflow -c mlflow -- python -c \
    "import sqlite3; sqlite3.connect('/mlflow/mlflow.db').backup(sqlite3.connect('/tmp/backup.db'))"
  pod=$(kubectl -n team-a get pod -l app.kubernetes.io/name=mlflow -o jsonpath='{.items[0].metadata.name}')
  kubectl -n team-a cp -c mlflow "$pod:/tmp/backup.db" ./mlflow-team-a.db
  ```

  Then check the copy on your machine:

  ```sh
  python3 -c "import sqlite3; c = sqlite3.connect('file:mlflow-team-a.db?mode=ro', uri=True); print(c.execute('pragma integrity_check').fetchone()[0], c.execute('select version_num from alembic_version').fetchone()[0])"
  ```

  It must print `ok` and a schema revision. **If it prints anything else or fails, stop: do not upgrade.** Copy
  the file again and repeat the check. The check was tested on a good, a truncated and an empty SQLite file.
  The backup commands above it have not been run on a cluster.

- **External database:** back it up with `pg_dump`, `mysqldump` or a snapshot. On MySQL, DDL is not
  transactional, so a failed migration can leave the schema half changed.
  - With both the backend and the artifacts external, there is no PVC and the chart uses a `RollingUpdate`
    Deployment. The `3.18.1` pod keeps serving while the `3.19.0` pod migrates. That is low risk: the changes
    are additive, and MLflow checks the schema only at start. But a `3.18.1` pod that restarts during the
    rollout fails. With external backend and artifacts on the PVC, the chart uses `Recreate`.
  - Use one database per profile. Two pods that migrate one database at once can fail once.
- **Go back to `3.18.1`** *(not run)*. The order matters: a `3.18.1` pod crash-loops on the migrated
  database, and ArgoCD `selfHeal` undoes a manual scale-down. For profile `team-a`:
  1. Turn off auto-sync for `mlflow-team-a`. With a root Application, turn it off there first, or its
     `selfHeal` puts the child's sync policy back:
     `kubectl -n argocd patch application mlflow-team-a --type merge -p '{"spec":{"syncPolicy":{"automated":null}}}'`
  2. Stop MLflow: `kubectl -n team-a scale deploy/mlflow --replicas=0`.
  3. Start a helper pod that mounts PVC `mlflow` (it is `ReadWriteOnce`, so MLflow must be stopped).
  4. Copy the backup to `/mlflow/mlflow.db` in the helper pod, and remove `/mlflow/mlflow.db-wal` and
     `/mlflow/mlflow.db-shm` if they exist. Delete the helper pod. For an external database, restore it instead.
  5. Roll Keelson back to v0.5.1, then turn sync back on.
- Verified in CI from `v0.5.1` to `main`, in both install modes, on SQLite only: the `upgrade-mlflow` scope (#373,
  [verification ledger](verification.md)). An external database is not yet tested. The rollback steps above are not yet run.

#### Image-list attestation type

- Releases from `v0.5.2` on attest the image list with Keelson's own predicate type,
  `https://abhishekpcnair.github.io/keelson/attestation/image-list/v1` (#229). A tool that verifies the image
  list passes that `--type` and reads `.predicate` directly. `--type custom` finds nothing on these releases.
  Older releases keep their `custom` attestation; the README has the command for each.

### v0.5.2 to v0.6.0

- **With ArgoCD, nothing changes.** No values change is needed, and no new Application appears. Both releases pin
  upstream `26.10.0`. The rendered Applications and the install notes are the same, byte for byte, apart from the
  chart version: in the links in `spec.info` and in the version that Keelson components pull (`0.5.2` becomes
  `0.6.0`). `make argo-freeze` checked this for all 52 golden scenarios of v0.5.2 (#382).
- `hack/argocd/argocd-cm-health.yaml` did not change, so re-applying it (step 2 above) changes nothing.
- **Never change `gitops.engine` on a running install.** v0.6.0 adds this value, and its default is `argocd`.
  `flux` is experimental and for new installs only. There is no supported move from ArgoCD to Flux, or back
  ([Flux setup](flux.md)). With a root Application nothing stops the change, and ArgoCD would then prune every
  Keelson Application.
- The values schema only gains keys: `gitops.engine`, `gitops.flux.namespace` and `keelson.selfSource.insecure`.
- Under Flux there is no upgrade to v0.6.0: v0.5.2 has no Flux engine ([What Flux does](#what-flux-does)).

### Switch to the renamed upstream repo

Upstream renamed `kubeflow/manifests` to `kubeflow/community-distribution` (#201). The default is still the old
URL, which works through GitHub's redirect. To use the new URL now, set it in your values:

```yaml
upstream:
  manifestsRepo: https://github.com/kubeflow/community-distribution
  manifestsRef: "26.10.0"
```

- Both URLs are the same repository, so the tag gives the same files.
- ArgoCD fetches from the new URL once; nothing is redeployed.
- A later Keelson release makes the new URL the default.
- Not yet verified end to end.

## After an upgrade

1. Every Keelson Application is `Synced` and `Healthy`:

   ```sh
   kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
   ```

   `keelson-profiles` may show `OutOfSync` when you removed a profile from your values. That is the
   `Prune=false` on `Profile`s ([Remove a profile](configuration/profiles.md#remove-a-profile)).

   `make status` lists the same Applications with an [error code](troubleshooting/codes.md) for each known
   problem. After you removed a profile, it exits `1` with `KSN-009` for `keelson-profiles`. That is expected.

2. Keelson components use the new chart version:

   ```sh
   kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
     -o custom-columns=NAME:.metadata.name,REVISION:.spec.source.targetRevision
   ```

   Upstream modules show the upstream tag (`26.10.0`). MLflow shows its chart version (`3.19.0`).
   Keelson components show the new chart version.

3. Log in to the dashboard and open a workspace and a pipeline run in a profile.

If an Application stays `Progressing` or `Degraded`, read its sync result:

```sh
kubectl -n argocd get application <name> -o jsonpath='{.status.operationState.message}'
```

## If the upgrade fails

If a controller does not come up after ArgoCD applied a newer CRD, a Git revert alone may not be safe.
Compare the CRD versions with `crds-before.txt` before you roll back.
[Recover from a failed upgrade](operations/failed-upgrade.md) says which path to take.
