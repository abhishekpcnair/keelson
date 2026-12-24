# ADR 0011: ArgoCD never prunes CRDs and PVCs

- Status: accepted
- Date: 2026-12-01
- Decided by the Advisor under the owner's delegation (plan approval on issue #166, amendment 1).
- Amended 2026-12-07 (#170): one exception to point 4, and a patch slot after the keep patches. See Amendments.
- Amended 2026-12-07 (#289): Namespaces are covered too. See Amendments.
- Amended 2026-12-17 (#334): why CRDs are kept today. See Amendments.

## Context
Every module Application syncs with `prune: true`. When an object leaves the rendered source, ArgoCD deletes it. For most objects that is what we want. For two kinds it loses data:

- A CustomResourceDefinition. Deleting it deletes every resource of its kind, in every namespace. Pruning `profiles.kubeflow.org` deletes every Profile, and with them every profile namespace.
- A PersistentVolumeClaim. Deleting it deletes its volume: the Pipelines MySQL and SeaweedFS data, the Katib MySQL data, the Model Registry PostgreSQL data.

An object leaves the source when an upstream bump drops or renames it, when a translation removes it (`database.mode: external` removes `mysql-pv-claim`), or when an override changes `source.path`. Keelson already sets `Prune=false` on the `Profile`s it renders.

## Decision
1. The engine adds `argocd.argoproj.io/sync-options: Prune=false` to every CRD and PVC that a `kustomize` module ships. It adds one inline patch per kind, with a `target` and no name, after the translation patches. No upstream file is copied.
2. A new registry field, `keep: [crds, pvcs]`, says which of the two kinds a module ships. `make kustomize-check` fails when the list does not match the build, when a later patch drops the annotation, and when upstream already sets `argocd.argoproj.io/sync-options` on one of these objects.
3. Two values switch it: `argocd.pruneProtection.crds` and `argocd.pruneProtection.pvcs`, both `true` by default. With both `false`, the render is the v0.4 render. Under Flux this differs; see [ADR 0012](0012-flux-engine.md) point 15.
4. Keelson does not set `Delete=false`. ArgoCD never deletes a CRD on a cascade delete, and the uninstall procedure needs to delete PVCs (`docs/uninstall.md`).
5. Keelson does not set `IgnoreExtraneous`. A kept object stays visible: its Application shows it as requiring a prune (OutOfSync) until someone deletes it.
6. `helm` modules (ADR 0005) are not covered. The `mlflow` chart has no value for PVC annotations, and Keelson uses no post-renderer. Under Flux this differs; see [ADR 0012](0012-flux-engine.md) point 15.

## Consequences (including the effect on upstream bumps)
- Defaults now differ from upstream's render (principle 6): every CRD and PVC of a kustomize module carries one extra annotation.
- A module file has one more field. A bump that adds the first CRD or PVC to a module fails `make kustomize-check` until the bumper adds the kind to `keep`.
- A kept orphan adds a manual step after a bump (principle 7). When a bump drops or renames a CRD or PVC, the old one stays, and its Application stays OutOfSync until you delete the object by hand. `docs/upgrade.md` says how.
- Protection works only for objects that were synced with the annotation before they left the source. Let v0.5 sync once before you change `appSpecOverride.source.path`.
- Self-heal retries the sync of an Application with a kept orphan for as long as the orphan is kept: one sync every 300 s at steady state (`docs/argocd.md`).
- An `appSpecOverride` patch that sets `argocd.argoproj.io/sync-options` on a CRD or PVC replaces `Prune=false`, because override patches come last. The kustomize check sees only the golden scenarios, so `docs/argocd.md` tells users to include `Prune=false` in such a value.

## Amendments
### Amendment 2026-12-07 (#170): `Delete=false` on one PVC
- Point 4 has one exception. The Model Registry PVC `metadata-postgres` gets `Prune=false,Delete=false`, because a cascade delete of `model-registry` would delete every registered model. `docs/uninstall.md` says how to delete it by hand.
- Point 1: a translation may return `afterKeep` patches. The engine adds them after the keep patches and before any `appSpecOverride` patch. They must keep `Prune=false`.
- Point 3: with `argocd.pruneProtection.pvcs: false`, this one patch is still rendered. With both switches `false`, the render is the v0.4 render plus this patch.
- With an external registry database (#169) there is no PVC and no patch.

### Amendment 2026-12-07 (#289): Namespaces
- Points 1 to 3 cover a third kind, `Namespace`. Pruning a Namespace deletes every object in it, so every PVC in it goes too, annotated or not.
- `keep` accepts `namespaces`, and `argocd.pruneProtection.namespaces` (default `true`) switches it. At 26.10.0, 8 modules ship 9 Namespaces: `cert-manager`, `dex` (`auth`), `istio-namespace` (`istio-system`), `knative-serving`, `kserve`, `kubeflow-namespace` (`kubeflow`, `kubeflow-system`), `oauth2-proxy` and `workspaces` (`kubeflow-workspaces`).
- A namespace that ArgoCD creates with `CreateNamespace=true` is not tracked, so ArgoCD never prunes or deletes it; nothing changes there. Points 4 and 5 stand: no `Delete=false` and no `IgnoreExtraneous`, so a cascade delete still deletes an upstream Namespace and the uninstall works as before.
- Point 3 now has three values. With all three `false`, the render is the v0.4 render plus the #170 patch.
- The consequence about an `appSpecOverride` patch that sets `argocd.argoproj.io/sync-options` on a CRD or PVC covers a Namespace too: include `Prune=false` in such a value.
- In the #170 amendment, "both switches" now means all three.
- The Namespace case is not yet verified end to end.

### Amendment 2026-12-17 (#334): how CRDs are kept today
- The decision stands, but the reason it gives for CRDs is wrong. ArgoCD never adds its tracking annotation to a CRD: the repo server skips CRDs (`!kube.IsCRD` in `reposerver/repository/repository.go`, ArgoCD v3.6.3). So a CRD is not tracked by its Application, as with a namespace made by `CreateNamespace=true`.
- A CRD that leaves the source therefore just drops out of its Application. (While it is in the source, ArgoCD still lists it in the Application's `status.resources`.) ArgoCD never prunes it, and never shows it as `ignored (no prune)` or as requiring a prune. The Application does not go OutOfSync for it. The #166 e2e test (`tests/e2e/prune_protection.sh`, PR #329) checks only this: the CRD still exists and is not being deleted.
- `Prune=false` on CRDs stays (points 1 to 3). Today it changes nothing. If a later ArgoCD version starts to track CRDs, it becomes the real guard, and the CRD then behaves like a kept PVC.
- Point 5 and the consequences about a kept orphan (manual delete, OutOfSync, self-heal retries) apply to PVCs and Namespaces only. An orphaned CRD needs no action for ArgoCD; delete it by hand only when you no longer need its resources.
- Re-check this on every ArgoCD bump: run `tests/e2e/prune_protection.sh`.
