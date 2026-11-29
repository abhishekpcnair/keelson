# ADR 0007: External object store for Pipelines

- Status: proposed (decision for the maintainer)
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

## Proposed decision
- Do **1** now (owner files the upstream proposal).
- Ship **5** for v0.1.0, behind `storage.objectStore: external`. It reaches AWS S3, Azure Blob and GCS
  with upstream's own SeaweedFS feature and image, and it changes nothing in Pipelines, so it is the closest
  to "wrap, don't copy". It also needs no per-namespace Secret copy, so #67's secret-copy part is not needed for it.
- Keep **2** as the fallback if the gateway proves unreliable in e2e. It is a bounded deviation from
  "wrap, don't copy" (three ConfigMaps, drift-guarded) and needs #67 for the Secret copy.
- Reject 3 (new image) and 4 (no real value over bundled).
- Azure (design Q4): with option 5, Azure Blob works directly (SeaweedFS `-type=azure`). The AKS guide
  (#42, part 3) documents it and links this ADR.

## Consequences
- #38 gets a new plan for option 5: values, the gateway Deployment and the configure Job (as a component,
  ADR 0004, or as patches on the pipelines module), an e2e with a second in-cluster store as the remote,
  and docs on the local volume and the restore. It needs `plan-approved` again.
- #67: the optional Kyverno install stays useful for #114. Its object-store secret copy is not needed with option 5.
- Upgrades: the gateway uses the SeaweedFS image and `weed` commands at the pinned tag. A bump that changes
  the SeaweedFS image or its README's commands is caught by the e2e.
- Design §18 Q4 is resolved by this ADR once accepted.
