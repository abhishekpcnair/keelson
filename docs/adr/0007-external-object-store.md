# ADR 0007: External object store for Pipelines

- Status: accepted (2026-11-29, accepted by the Advisor under the owner's delegation; amended; gate result 2026-12-02)
- Date: 2026-11-29
- Issues: #38 (external object store), #67 (Kyverno: object-store secret copy), #42 (AKS guide, part 3)

## Context
`storage.objectStore: external` (#38) should let Pipelines use an S3-compatible store that the user runs,
instead of the bundled SeaweedFS. The #38 spike read the pinned source
(`applications/pipeline/upstream/base/installs/multi-user/pipelines-profile-controller/` at `26.10.0`).
The full table is on #38. In short:

| Fact | Evidence |
|---|---|
| For each profile namespace, the KFP profile controller (a metacontroller `DecoratorController`) creates a Secret `mlpipeline-minio-artifact` with keys it mints through the store's **IAM API**. | `sync.py` (`iam.create_access_key`) |
| A Secret that someone else created is not reused. Only attachments the controller owns count. | `sync.py` (`attachments["Secret.v1"]`) |
| On a store without an IAM API the whole sync fails. The namespace then gets none of its Pipelines objects. | `sync.py` |
| The per-namespace Argo artifact repository is fixed to `<OBJECT_STORE_HOST>.kubeflow<cluster-domain>:9000` with `insecure: true`, and the bucket is fixed to `mlpipeline`. | `sync.py` (`artifact-repositories`, `S3_BUCKET_NAME`) |

So no values or env settings can point upstream's Pipelines at an external HTTPS S3 endpoint
(AWS S3, a cloud store's S3 API, or Azure through a gateway). Azure Blob has no S3 API at all.

## Options
1. **Upstream first.** Propose to `kubeflow/pipelines` that the profile controller take the artifact
   endpoint, TLS and a static credential Secret from its env. Owner-only: no session files upstream issues.
   Nothing ships in Keelson until an upstream release has it.
2. **Replace the controller's object-store outputs with a Keelson component.** For `storage.objectStore: external`:
   - delete upstream's `DecoratorController` and profile-controller Deployment (`$patch: delete`, rule-4 header);
   - render, for each `profiles[]` entry, the three per-namespace ConfigMaps (`kfp-launcher`,
     `artifact-repositories`, `metadata-grpc-configmap`), pointed at the external store. Whether
     `kfp-launcher` can carry a TLS endpoint and static credentials at KFP `2.18.0` is unverified. Render them from a component (ADR 0004);
   - copy the user's credential Secret from `kubeflow` into each profile namespace with Kyverno (#67, ADR 0005).
   The three ConfigMaps are re-stated upstream logic. A drift guard in `make kustomize-check` compares
   them with `sync.py` at the pinned tag (the same pattern as the restated profile labels, #11).
   Profiles that users create outside `profiles[]` get no Pipelines objects. That is a documented limit.
3. **Front the store with an in-cluster S3 proxy** named `seaweedfs` on port 9000 that also answers IAM calls.
   This needs an image that upstream doesn't ship (hard rule 2 risk) and is fragile.
4. **Restrict "external" to S3 + IAM stores reachable as `<name>.kubeflow:9000`.** In practice that's a
   user-run SeaweedFS or MinIO in `kubeflow`: little more than bundled storage with a different volume.
5. **Keep bundled SeaweedFS as the front, and sync it to the external store with SeaweedFS's remote gateway.**
   Upstream documents this in `applications/pipeline/upstream/third-party/seaweedfs/README.md`
   ("Gateway to Remote Object Storage"): `remote.configure` for AWS S3, **Azure Blob** or GCS, then
   `weed filer.remote.gateway -createBucketAt=<remote>`, which uploads local changes to the remote store.
   Pipelines and the KFP profile controller stay exactly as upstream ships them, because SeaweedFS still
   provides the S3 and IAM API on `seaweedfs.kubeflow:9000`. Keelson would add:
   - a Deployment that runs `weed filer.remote.gateway` with upstream's SeaweedFS image at the pinned digest
     (the image the pipelines module already uses; no new image);
   - a one-shot Job (same image) that runs `remote.configure` with credentials from the user's `secretRef`;
   - values for the remote type, bucket and Secret.
   Limits: the bundled SeaweedFS volume stays as a local copy (its size and backup still matter), and the
   remote copy lags by the sync delay. Restoring from the remote store after losing the volume uses
   `remote.mount.buckets` (documented upstream). The gateway is an upstream feature but not an upstream
   Kubeflow default, so Keelson's e2e must cover it (MinIO or a second SeaweedFS as the "remote" on Kind).

## Decision
Accepted on 2026-11-29 by the Advisor, under the owner's delegation, with option 5 and three amendments.

- Do **1**: the owner files the upstream proposal. No session files upstream issues.
- Ship **5**, amended:
  1. **A sidecar patch, not a new Deployment and Job.** Upstream's `seaweedfs` NetworkPolicy lets
     same-namespace pods reach port 8333 only, so a separate pod can't reach the filer or master.
     ADR 0004 also forbids Keelson-authored workloads. One container is added to upstream's `seaweedfs`
     Deployment by patch (rule-4 header). It runs `remote.configure` and then the sync, over localhost.
  2. **A narrow R5 exception.** A patch may carry an `image:` only when the string is byte-identical to
     an image in the unpatched build of the same module. `check_rules.py` and `make kustomize-check`
     enforce it. One other narrow exception exists, for #223: the `R5_PINNED_CONFIG` table in
     `hack/check_rules.py` lets one patch restate an upstream image repository and pin its tag
     ([Advisor decision](https://github.com/abhishekpcnair/keelson/issues/223#issuecomment-7322654857)),
     and any further row needs its own issue and an Advisor approval. Hard rule 2 is unchanged: no
     new image.
  3. **An honest name.** The local SeaweedFS volume stays the primary copy, so this is not an external
     store. The values key is `storage.remoteSync`. `storage.objectStore` keeps one value, `bundled`.
- **Delivery:** deferred, with no target release (#38). The proof gate ran on 2026-12-02 and failed.
  See [Gate result](#gate-result-2026-12-02). Object storage stays bundled SeaweedFS only.
- Reject **2**: it deletes an upstream controller and re-states its logic, the larger bend of
  "wrap, don't copy". It is not kept as a fallback.
- Reject 3 (new image) and 4 (no real value over bundled).
- Azure (design Q4): with option 5, Azure Blob works directly (SeaweedFS `-type=azure`), unproven until
  the gate and the AKS manual checklist pass. The AKS guide (#42, part 3) documents it once #38 is built.

## Consequences
- #38 has a new plan for option 5 (on the issue) and needs an Advisor confirmation after the gate.
- #67 is closed as not planned. Kyverno is not installed through v0.3 (ADR 0006).
- Upgrades: the sidecar uses the SeaweedFS image and `weed` commands at the pinned tag. A bump that
  changes the SeaweedFS image or its README's commands is caught by the e2e (`MODULES=remote-sync`).
- Design §18 Q4 is resolved by this ADR; delivery is deferred (see the gate result).

## Gate result (2026-12-02)
The plan's section 0 gate ran on 2026-12-02 with the pinned `weed` 4.51 binary (checksums as in the
plan), on a laptop, with no cluster. The plan's pass rule: (a) and (b) hold; (c) is recorded, whatever its result.

| Route | (a) existing bucket synced | (b) resume after a restart | (c) local delete |
|---|---|---|---|
| `remote.mount` + `filer.remote.sync` | Pass | **Fail** | Recorded: propagates |
| `filer.remote.gateway` | Pass | **Fail** | Recorded: propagates |

Causes, in one line each:
- Mount route (a): the existing bucket and its objects reached the remote.
- Mount route (b): after a server restart, files written while the sync was stopped never reach the remote (3 of 3 runs).
- Mount route (c): under a mount, the local filer deletes the remote copy itself, at delete time. With a loopback remote, 4.51 rejected that delete with HTTP 500 unless `-filer.allowUntrustedRemoteEndpoints` was set.
- Gateway route (a): the gateway created the remote bucket and copied the objects.
- Gateway route (b): on restart it replays "create bucket", gets 409 from its own bucket and retries forever, even without a server restart (3 of 3).
- Gateway route (c): the delete propagates. The gateway also deletes the remote bucket when the local bucket is deleted.

Outside the pass rule: `remote.copy.local -dir=/buckets/mlpipeline` closes the (b) gap for new files only.
It does not carry a missed update of a file that is already on the remote.

**Decision** (Advisor, 2026-12-02):
- The gate failed. `storage.remoteSync` is not built. #38 leaves v0.5.0 and has no target release.
  `storage.objectStore` keeps `bundled` only. The feature is deferred, not dropped.
- The gateway route is rejected for good. It creates remote buckets and deletes the remote bucket when
  the local one is deleted. That breaks "Keelson never creates the bucket" and "Keelson never deletes user data".
- Option 5 stands with that change: a later build uses `remote.mount` + `filer.remote.sync`, with a
  `remote.copy.local` catch-up at startup.
- Delivery waits for gate 2. It runs on the `weed` version that upstream `27.03` pins, after the v0.6.0
  bump (now v0.7.0; see [ADR 0012](0012-flux-engine.md) point 13), and needs an Advisor confirmation on #38. Gate 2 replaces section 0 for any later build.
- Until then, the bundled volume is the only copy of the artifacts. See
  [Backup and restore](../operations/backup-restore.md#pipelines-artifacts-seaweedfs).

Evidence on #38: [gate part 1, mount route](https://github.com/abhishekpcnair/keelson/issues/38#issuecomment-7345441980),
[gate part 2, gateway route and catch-up](https://github.com/abhishekpcnair/keelson/issues/38#issuecomment-7345746418),
[Advisor ruling](https://github.com/abhishekpcnair/keelson/issues/38#issuecomment-7345808584).
