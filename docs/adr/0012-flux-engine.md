# ADR 0012: Flux as a second GitOps engine

- Status: accepted
- Date: 2026-12-24
- Decided by the Advisor under the owner's delegation (issue #378). The owner can change a ruling below before v0.6.0 merges into `main`. The change goes into this text first.

## Rulings the owner may change

| Ruling | Point |
|---|---|
| Flux is v0.6.0. The 27.03 bump becomes v0.7.0 | 13 |
| Access bindings and policies are deleted when their release is removed without a suspend first. Data, workloads, Profiles and TLS objects stay | 3 |
| A push-event Flux job with two scopes gates tags | 12 |
| Only the pinned Flux minor is supported while experimental | 11 |
| The engine-change guard covers Helm installs only. A docs warning protects a root Application | 8 |
| `make argo-freeze` leaves `make verify` at v0.6.0 | 10 |

## Context

Keelson renders ArgoCD Applications that point at pinned upstream Kubeflow manifests. Some users run Flux and will not install ArgoCD (#369).

The maintainer has decided:

- One value, `gitops.engine: argocd | flux`. The default is `argocd`. Only the chosen engine's objects are rendered.
- The engine is chosen at install time. There is no live move from ArgoCD to Flux in the first release.
- ArgoCD output must not change by one byte. That includes `NOTES.txt`.
- Flux ships first as experimental: core modules first, then other modules one at a time.

**This ADR reverses one non-goal.** `docs/design/0001-architecture.md` section 3 lists "Installing without ArgoCD" as a non-goal. `docs/roadmap.md` lists "installs without ArgoCD" under "Still non-goals" for v1.0. Both lines change with this ADR. The hard rules do not change: wrap, don't copy; no forked images; pin everything. Three points of earlier ADRs now hold for ArgoCD only. Point 15 lists them.

Flux differs from ArgoCD in ways that matter here. Each fact below was read in the Flux 2.10 controller sources (kustomize-controller 1.10.3, helm-controller 1.7.3) or run locally.

| Fact | Effect on Keelson |
|---|---|
| Deleting a Kustomization with `prune: true` deletes what it applied | Turning a module off would delete workloads. Today they stay |
| Flux prunes CRDs like any object. ArgoCD never does | The keep patches are essential, not optional |
| Deleting a HelmRelease uninstalls the release. HelmRelease has no orphan option | MLflow's PVC and every Profile would go |
| `dependsOn` works only inside one kind | Keelson's graph crosses Kustomization and HelmRelease |
| `spec.ignore` takes JSON pointers only | Four `jqPathExpressions` entries cannot be translated by rule |
| A Kustomization applies whatever artifact its source has now | A shared source lets a new tag meet old patches during an upgrade |
| A Helm upgrade stops at the first object it cannot create, and deletes nothing in that try | One release that holds Profiles and bindings gets stuck when a profile is added later (point 6) |
| The offline gates select on `kind: Application` | A Flux render would pass every gate unread |

A throwaway cluster trial ran core on Kind with Kubernetes 1.37, from the `profiles` scenario. Results as of 2026-12-24:

| Run | Flux | Result |
|---|---|---|
| [51630568076](https://github.com/abhishekpcnair/keelson/actions/runs/51630568076) | 2.9.6 | Core healthy after 396 s, 263 s with `--requeue-dependency=5s`, and 429 s with the profiles as a HelmRelease. The run then failed on a bug in the trial's own steady-state check |
| [51633263032](https://github.com/abhishekpcnair/keelson/actions/runs/51633263032) | 2.10.2 | Green in all three variants: install, order, steady state, prune protection and six smoke tests. 271 s with the 5 s requeue |
| [51637686564](https://github.com/abhishekpcnair/keelson/actions/runs/51637686564) | 2.10.2 | Green in all three variants, with stricter live checks: core healthy after 428 s, and 276 s with the 5 s requeue. Its results are in the table "Not yet proven on a cluster" |
| [51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584) | 2.10.2 | Green: the HelmRelease tests of points 3, 4 and 6, one run. Its results are in the table "Not yet proven on a cluster" |

What run 51633263032 showed:

- Every core Kustomization became Ready with `wait: true`. No opt-in module was tried.
- The smoke tests auth-redirect, dashboard, profiles, pipelines, workspaces and pss passed. Their ArgoCD calls went through a shim. Without an engine adapter, `auth-redirect` does not find the dashboard Application, takes a weaker branch and still passes.
- With `spec.ignore`, five reconciles changed nothing on the istio webhook and the `kubeflow-roles` ClusterRoles. One forced apply kept the rules, the `caBundle` and `failurePolicy`. Without `spec.ignore`, Flux rewrote both on every reconcile. The same five-round check did not really run for dashboard, pipelines, workspaces and kubeflow-istio-resources.
- Deleting the workspaces Kustomization with `deletionPolicy: Orphan` kept 37 of 37 objects. Deleting pipelines with the default policy kept 16 of 144: the 14 CRDs and 2 PVCs marked `prune: disabled`.
- A Profile and its bindings in one Kustomization deadlock: the namespace never appears. One `keelson-profiles` HelmRelease with `RetryOnFailure` failed once and succeeded 10 s later. That was a fresh install. No profile was added to a running install.
- HelmReleases applied before the `Profile` CRD existed settled by retries alone: at 226 s with `RetryOnFailure` every 10 s, at 390 s with default settings.
- The chart version arrives with a `+<digest>` suffix, as point 7 expects.
- `lastHandledReconcileAt` is also set when a dependency was not ready. It does not prove that an apply happened.

The trial used its own generated objects, not this chart's templates. Only run [51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584) deleted a HelmRelease. The trial code is thrown away.

Three designs were written and attacked. This ADR takes the smallest one as its base and grafts the safety rules of the other two. A second review then found the faults that points 3, 5, 6, 8, 10 and 12 now settle.

## Decision

### 1. Shape

- New values: `gitops.engine` (default `argocd`) and `gitops.flux.namespace` (default `flux-system`). The `gitops` key is optional, so every existing values file still renders.
- The existing helpers are the neutral module spec: `keelson.enabledModules`, `keelson.translations`, `keelson.keepPatches`, `keelson.componentValues`, `keelson.selfSource`. No ArgoCD code moves.
- `applications.yaml` and `appproject.yaml` get an engine guard and nothing else.
- Flux lives in new files: `_flux.tpl`, `_flux_helm.tpl`, `_flux_check.tpl`, `_flux_guard.tpl`, `flux.yaml`, `flux-helm.yaml`. They render nothing unless the engine is `flux`.
- Flux-only data lives under one new key, `flux:`, in each module file. A module with no `flux:` key is not ported. Enabling it under Flux fails the render and names the module.
- Anything Flux cannot honour fails the render. Nothing is dropped silently.

Example: a kustomize module becomes one Kustomization with the same name and labels as its Application.

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: dashboard
  namespace: flux-system
  labels:
    app.kubernetes.io/part-of: keelson
    keelson.io/module: dashboard
spec:
  sourceRef: {kind: GitRepository, name: keelson-upstream-26-10-0}
  path: ./applications/dashboard/overlays/istio
  interval: 10m
  retryInterval: 1m
  timeout: 5m
  prune: true
  deletionPolicy: Orphan
  wait: true
  dependsOn: [{name: istio}, {name: oauth2-proxy}]   # shortened
  patches: []                                        # translation, keep, afterKeep: same order as ArgoCD
  ignore: []                                         # see point 5
```

`force`, `postBuild` and `targetNamespace` are never set on a core module. Nine upstream objects contain `${...}` text, and five modules write to several namespaces.

### 2. Sources carry their pin in their name

- Upstream: one `GitRepository` named `keelson-upstream-<tag>`, for example `keelson-upstream-26-10-0`, with `ref.tag`. Its `spec.ignore` keeps only `/applications` and `/common`. Any non-empty ignore also stops source-controller from dropping `*.tar.gz`, which model-catalog needs.
- Keelson chart, for components: one `OCIRepository` named `keelson-chart-<version>` with `ref.tag`.
- Third-party charts (MLflow, later): `OCIRepository` named `<chart>-chart-<version>` with tag **and** digest. Flux then enforces the digest that `make chart-cache` only checks offline.

Why the name carries the pin: tag, path and patches must change together, as they do inside one Application. With a new name, a Kustomization changes `sourceRef`, `path` and `patches` in one write, and waits for the new source. Helm removes the old source afterwards. A HelmRelease's spec also changes when the chart version changes, so its generation moves.

The name is the lower-cased pin with every run of other characters turned into `-`. This was tested with `helm template`.

### 3. Data loss

Rule: under Flux, removing a Flux object never deletes a workload or data.

| Event | ArgoCD today | Flux |
|---|---|---|
| A kustomize module is disabled, or its Kustomization is deleted | everything stays | everything stays: `deletionPolicy: Orphan` on every Kustomization |
| An object leaves the upstream source | pruned, except kept kinds | same: the keep patch writes `kustomize.toolkit.fluxcd.io/prune: disabled` |
| A profile is removed from values | Profile and namespace stay; bindings are pruned | same: `Profile` carries `helm.sh/resource-policy: keep`; the Helm upgrade of the access release deletes the bindings |
| A contributor is removed | the binding is pruned | same |
| TLS is turned off, or the `keelson-tls` release is removed | Certificate stays | same: every `keelson-tls` object is kept |
| The profile releases are removed as a whole, or `helm uninstall keelson` runs | bindings and policies stay | Profiles, namespaces and data stay. **Bindings and policies are deleted** |
| `flux uninstall` | n/a | everything stays, access included. The CLI removes the controllers first, so no uninstall runs |

- The keep patches for CRDs, PVCs and Namespaces are always on under Flux. `argocd.pruneProtection.*: false` with engine `flux` fails the render.
- The keep annotation on Helm objects is added by a `postRenderers` patch on the HelmRelease. The published chart and the component templates do not change.
- **Keep fails closed.** Every `helm` or `keelson` module must state `flux.releases`. Each entry has a `name`, the `kinds` it holds (`all` or a list) and the kinds it keeps, `keep` (`all` or a list). A missing key fails the render. A gate checks the lists against the rendered chart:
  - every kind the chart can render is in exactly one release;
  - `PersistentVolumeClaim`, `StatefulSet`, `Deployment`, `Namespace`, `Profile` and `CustomResourceDefinition` are always in `keep`.

Example, in `modules/keelson-profiles.yaml`:

```yaml
flux:
  releases:
    - name: keelson-profiles
      kinds: [Profile]
      keep: [Profile]
    - name: keelson-profiles-access
      kinds: [RoleBinding, AuthorizationPolicy, RequestAuthentication]
      keep: []
```

- `keelson-tls` has one release with `kinds: all` and `keep: all`.
- The one row that differs is on purpose. Helm also skips kept objects on **upgrade**. If bindings were kept, a removed contributor would keep access. Access that goes when its release goes fails closed. Data does not go.
- To leave access in place on uninstall, suspend first. A suspended HelmRelease is deleted without an uninstall. `kubectl patch` takes no label selector, and `flux suspend` has only `--all`, which would also suspend other teams' releases. The documented commands are:

```sh
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson -o name \
  | xargs -r -n1 kubectl -n flux-system patch --type merge -p '{"spec":{"suspend":true}}'
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson \
  -o custom-columns=NAME:.metadata.name,SUSPEND:.spec.suspend
```

  Every row must show `true` before `helm uninstall`. The e2e check runs this exact text from the docs page.
- Known cost of `keep: all` on `keelson-tls`: a ClusterIssuer that a values change drops stays in the cluster, unused.
- No HelmRelease sets `storageNamespace`. The release record then lives in the Flux namespace. A record in a profile namespace could be edited by a contributor, and helm-controller would act on it with cluster-admin rights. A gate enforces this for every later module too.

### 4. Ordering

- **Same kind:** the registry's `dependsOn` edges render as native `dependsOn`. Kustomizations use `wait: true`, so Ready means healthy.
- **Waves are not translated.** Each wave-only ordering is decided once:

| Ordering by wave today | Under Flux |
|---|---|
| `dex` before `dashboard` | Flux-only edge `flux.after: [dex]` on `dashboard`. Both are Kustomizations, so it is native. oauth2-proxy skips OIDC discovery, so it does not wait for Dex by itself |
| `keelson-tls` before `kubeflow-istio-resources` | No edge. Istio loads the Secret when it appears |
| Modules with an empty `dependsOn` above a lower wave | No edge. They need nothing from that wave |

- An edge to an object that is not rendered is dropped. The renderer looks names up in the list of rendered units, so skipped modules and per-instance modules follow one rule. `flux.after` edges drop the same way.
- **Across kinds there is no gate object.** A HelmRelease uses `install.strategy` and `upgrade.strategy` `RetryOnFailure` every 30 s. `install.remediation.retries` is never set: it would uninstall a slow first install. The same holds for a HelmRelease of the user that installs the Keelson chart (#441): `RetryOnFailure`, `disableWait`, no remediation.
- Every cross-kind edge is listed in one table file with two reasons: why it is safe on install, and why on upgrade. A gate computes the cross-kind edges from the registry and fails on one that is not in the table.

| Edge in the first release | Safe on install | Safe on upgrade |
|---|---|---|
| `keelson-tls` after `cert-manager-kubeflow` | The install fails until the `Certificate` CRD exists, then retries | Kept CRDs are never removed. An object is either accepted by the old CRD and valid under the new one, or rejected and retried |
| `keelson-tls` after `istio-namespace` | The install fails until `istio-system` exists, then retries | A kept Namespace is never removed |
| `keelson-profiles` after `dashboard` (both releases of the module) | The install fails until the `Profile` CRD exists, then retries | Same argument |

- This is weaker than a root Application on upgrade: no HelmRelease waits for its Kustomizations. The docs say so. An e2e step changes one value that touches a Kustomization and a component together.
- Flux checks dependencies on every reconcile. An unhealthy dependency also holds back later changes to its dependents. The two profile releases depend on no Flux object, so platform health does not hold back an access change. One thing does: see the limit in point 6.

### 5. Runtime-owned fields

- `ignoreDifferences` maps to `spec.ignore` on the Kustomization. There are no field-removal patches.
- A `jsonPointers` entry translates by rule: `target` is group, kind and name; `paths` is the pointer list. That covers the 14 aggregated ClusterRoles.
- A `jqPathExpressions` entry cannot be translated by rule. Its Flux form is written by hand under `flux.ignore` in the same module file. The render fails if one is missing, or if an entry uses `managedFieldsManagers`.
- `ignoreDifferences` itself is not edited, so ArgoCD output does not change.
- `kustomize-check` fails unless the target object exists in the built output and each `/webhooks/0/` target has exactly one webhook. Each pointer must resolve, or be listed under `injected` in the same `flux.ignore` entry. `injected` means upstream ships no such key and a controller adds it later. Istio's `caBundle` is the one case today. An upstream bump that adds a second webhook then fails offline.
- What Flux 2.10 does with an ignored field, from the source:
  - On create, the shipped value is sent. So istio's `failurePolicy: Ignore` reaches the cluster, and istiod later sets `Fail`.
  - Later, a drifted field is left out of the apply when another server-side-apply manager owns it. Otherwise Flux sends the live value and becomes an owner of that field.
  - Either way the runtime value stays. What is not proven is that istiod and cainjector can still change a field once Flux co-owns it. The ignore check reads `managedFields` and tests exactly that.
- A removal patch would be wrong for istio: the API server would default `failurePolicy` to `Fail` on create.

### 6. keelson-profiles

- **Two HelmReleases** from the same chart, version and values:
  - `keelson-profiles` holds only the `Profile` objects. It keeps them.
  - `keelson-profiles-access` holds the bindings and policies. It keeps nothing.
- The split is two post-render patches with `$patch: delete` and a kind selector. The component templates and the published chart do not change, so the component goldens do not change. This was run with `helm template` and `kustomize build`, and with helm-controller's own post-render code.
- Why not one release. Helm sorts `RoleBinding` before `Profile`. A Helm **upgrade** stops at the first object it cannot create, and it deletes nothing in that try. Add a profile with a contributor to a running install: the new binding gets "namespace not found", the new `Profile` is never sent, so the namespace never appears. Every retry stops at the same place. Contributor removals in the same release wait forever. A fresh install does not show this, because an install tries every object. This was read in the Helm 4.3.3 source and run against Helm's own fake client, not on a cluster.
- With two releases, `keelson-profiles` never needs a profile namespace, so it succeeds alone. `keelson-profiles-access` fails while a new namespace is missing and settles on a retry, 30 s apart.
- There is no `dependsOn` between the two. The Ready state of `keelson-profiles` is **not** a signal that a namespace exists: the profile controller creates it later. A profile with only an owner renders one `Profile` and nothing in the access release.
- **Known limit.** While any one profile namespace is missing, the access release cannot finish an upgrade. Contributor removals in other profiles wait until it does. In normal use that is one retry. If a namespace never appears, the release stays failed and says which object it stopped at. The docs tell the operator to fix or remove that profile. Platform health does not block access changes; a broken profile does.
- A later module that needs a profile namespace (MLflow, Model Registry) must prove its own retry on a cluster, or add a real check on the `Namespace`. Its port issue decides.
- Under engine `flux`, `gitops.flux.namespace` is a reserved profile name, like `argocd.namespace` today. The deployKF converter learns the same name.

### 7. Components and chart sources

- ADR 0004 stands. A component is the same chart in component mode at the same version, consumed by a HelmRelease with `chartRef` to the `keelson-chart-<version>` source. Nothing is vendored.
- `releaseName` is always set to the release's `name` in `flux.releases`. The first one is the ArgoCD Application name. The HelmRelease CRD caps `releaseName` at 53 characters, so a longer name fails the render.
- **Version trap.** When the parent chart itself comes from an `OCIRepository`, `.Chart.Version` is `0.6.0+<digest>`. Under Flux the renderer strips everything from `+` before it writes a tag, a source name or a docs link. ArgoCD code is not touched. Component templates never read `.Chart.Version`.
- New value `keelson.selfSource.insecure` (default `false`) sets `insecure: true` on the chart source, for a plain-HTTP registry in e2e. Under ArgoCD it does nothing. The e2e harness pushes the chart under test to its local registry and passes `repoURL`, `targetRevision` and this value.
- **No cosign `verify` in the first release.** Verifying chart 0.5.2 with Flux's verifier downloaded 337 MB and took over 4 minutes, above Flux's defaults. A release-pipeline issue moves the SBOM attestations off the chart digest first. `docs/verification.md` shows the manual check.

### 8. ArgoCD-only settings under Flux

These fail the render with a message that names the key: `advanced.modules.<m>.appSpecOverride`, `argocd.extraSourceRepos`, a non-default `argocd.destinationServer`, and any `argocd.pruneProtection.*: false`. A Flux form of the override is a later issue, with its own allow-list.

Two in-cluster guards run only in the Flux branch of the chart:

- **Old Flux.** The chart looks up the Kustomization CRD and fails unless it has `spec.deletionPolicy` and `spec.ignore`. The CRD API always exists, so the lookup cannot error.
- **Engine change.** On `helm install` and on `helm upgrade`, if the cluster serves the ArgoCD Application kind and Keelson Applications exist in any namespace, the render fails and names the Application and its namespace. The guard does not read `argocd.namespace`: the new values need not name the namespace of the ArgoCD that manages the install (#429). So on a cluster with ArgoCD, whoever runs Helm must be allowed to list `applications.argoproj.io` in all namespaces. Without that right the render fails with the API server's `forbidden` error, also when no Keelson Application exists. The lookup runs only behind `.Capabilities.APIVersions.Has`, because `lookup` errors on an API group that is not installed.

**What the engine-change guard does not cover.** It needs a live `lookup`. That works only when Helm itself talks to the cluster. ArgoCD renders charts with `helm template`, where `lookup` returns nothing. So a root Application, the recommended ArgoCD install, is **not** guarded: setting `gitops.engine: flux` there would prune the Applications and create Flux objects over the same workloads. That move is unsupported, and only the docs stop it. The warning is on the `gitops.engine` schema description, in `docs/argocd.md` and in `docs/flux.md`. How ArgoCD renders is stated from knowledge of ArgoCD, not from a run.

The ArgoCD branch gets no guard. A move from Flux back to ArgoCD is documented as unsupported.

### 9. Gates before templates

No Flux template merges before these gates do.

1. **Fail closed.** One reader, `hack/rendered_modules.py`, turns a render into module records. A kind it does not know is an error. A parent scenario must yield at least one delivery object (an Application, or a Flux Kustomization or HelmRelease, labelled `app.kubernetes.io/part-of: keelson`). A scenario whose values set `component:` must yield none.
2. **The build checks** (`kustomize-check`, `helm-check`) fail on a Flux kind in an ArgoCD scenario. They skip a Flux scenario only when it names an ArgoCD twin. `upgrade-check` reads cluster snapshots, not scenarios. Since #448 it reads Flux delivery objects: a Kustomization or HelmRelease that is gone or has a new UID fails, and a replaced source is information.
3. **Parity, not a second build.** Each Flux golden names a twin ArgoCD scenario with the same values apart from the engine. Records must match except the keep annotation text, the ignore encoding, the edges (checked against the registry's `dependsOn` and `flux.after`, because ArgoCD orders by wave), the namespace of a Kustomization (ArgoCD names a destination; Flux sets no `targetNamespace`) and the post-render patches of a HelmRelease (the release cover of point 9.5 checks those). `kustomize-check` (678 s) then runs once, and it fails when the final build of a ported module has a namespaced object without a namespace, because only ArgoCD would place it.
4. **Flux rules** on records: Orphan, `prune`, `wait`, no `postBuild`, no `force`; `RetryOnFailure`, no `remediation.retries`, no `storageNamespace`; pinned source names; every `dependsOn` target is rendered and of the same kind, with no cycle.
5. **Registry rules**, in their own tool: the cross-kind table and the release cover of point 3.
6. The Flux reader, the rules and parity merge with hand-written fixtures that include failing cases. Each prints how many modules it checked. Once a Flux scenario exists, zero is an error.
7. Unit tests are found by discovery, not by a hand-kept list in the `Makefile`. A test file that no target runs fails `make rules`. New gates plug into `make verify` through one file each under `hack/mk/`, so no two issues edit the `Makefile`.

### 10. Proof of byte identity

`make argo-freeze`, part of `make verify` **for this milestone**:

1. Take the chart at the tag in `tests/argo-freeze/BASELINE` (`v0.5.2`).
2. Force `version` and `appVersion` in the baseline's `Chart.yaml` to HEAD's. The goldens embed the chart version in 1,339 lines, so a file diff would fail at every release.
3. For each of the baseline's 52 scenarios, render the baseline chart and the HEAD chart with the same values. Then render HEAD again with `gitops.engine: argocd`. All three must be equal. The `v0.5.2` chart never gets the `gitops` key: its schema rejects it. From baseline `v0.6.0`, both charts get `gitops.engine: argocd`, and a scenario whose values select Flux is compared that way only, so Flux output may change.
4. Compare `NOTES.txt` as the text after `NOTES:` in `helm install --dry-run=client` output. The header has a timestamp.
5. Print the number of scenarios compared. Fail if it is not the baseline's count.

**The gate has an exit.** It cannot pass on a change that is meant to alter ArgoCD output, and the next release after this one is an upstream bump. So the v0.6.0 release issue runs it one last time on the release commit, pastes the output, and takes it out of `make verify`. The tool stays as `make argo-freeze BASELINE=<tag>`. After v0.6.0 the goldens are the gate for ArgoCD output, as before. Each later Flux port issue runs the tool by hand against the newest tag and pastes the output. No intended change to ArgoCD output is part of this milestone. If one turns up, stop and ask.

### 11. Versions and support

- Tested: Flux **2.10.2** on the Kubernetes version upstream tests (1.37 for 26.10.0). The `install.yaml` checksum is pinned in `hack/kind-up.sh` and watched by `upstream_watch.py`.
- While experimental, only the pinned Flux minor is supported. Keelson moves to the newest Flux minor at each Keelson minor.
- The chart needs source-controller, kustomize-controller and helm-controller. It installs none of them.
- Not supported in the first release: Flux's multi-tenant lockdown (pipelines needs remote bases), `make status`, and upgrade from an earlier Flux install. The parent chart as a HelmRelease is supported in one shape since #441 (`docs/flux.md`, "Install from Git with a HelmRelease").

### 12. e2e and tag gates

- `tests/e2e/lib/engine.sh` loads `engine_argocd.sh` or `engine_flux.sh` by `E2E_ENGINE`. ArgoCD moves behind it first, with no behaviour change.
- Every script that a first-release Flux scope runs goes through the interface: `run.sh`, the libs, and the smoke and follow-on tests of the `core`, `profiles` and `tls` scopes. `profiles.py` and `dashboard.py` are among them. Scripts for modules not yet ported stay on a short ArgoCD-only list. Under Flux the harness refuses to run a listed script. A test fails if a direct read of `applications.argoproj.io` appears outside the adapter and that list.
- The interface also covers the chart source for components: a neutral "push the chart under test" step, and an engine step that registers the registry. ArgoCD needs a repository Secret. Flux needs none, only `keelson.selfSource.insecure`.
- A scope takes an optional engine suffix, for example `profiles:helm@flux`.
- A forced reconcile in tests uses a field manager whose name does not start with `kubectl`. A root Kustomization undoes plain `kubectl annotate`.
- **Tag gates.** `tag-release` needs the push run of the `e2e` workflow to be green. Today a push runs one job. A new push-event job runs `profiles:helm@flux` and `tls:helm@flux`, so both gate tags. The added cost is estimated at 25 runner-minutes per push to `main`; the issue measures it.
- `core:helm@flux` runs on pull requests that touch Flux templates, module files, the engine files or the harness.
- New Flux checks:
  - **Order.** No dependent finished its first successful reconcile before its dependency did. The check reads `status.history` and takes the earliest `firstReconciled` of a successful entry. It does not read the Ready condition's time: every reconcile resets that. It runs right after the wait loop, because history keeps five entries.
  - **Data safety.** PVC and Profile UIDs survive each row of point 3.
  - **Profile added later.** On a running install, add a second profile with a contributor and a group, and remove a contributor from the first profile, in one change.
  - **Ignore.** Three forced reconciles and one real apply, with `managedFields` read.
  - **Upgrade order**, and the two guards.

### 13. Release

- Flux ships as **v0.6.0** on the 26.10 line. The 27.03 bump becomes **v0.7.0** and keeps "nothing else". The owner decided this on 2026-12-24. The roadmap sentence about numbers moving applied only before v0.5 shipped.
- If `27.03.0` is tagged before Flux is ready, the bump takes the next number and Flux follows. The two never share a release.
- Kill rule: if the Flux engine blocks an upstream bump for more than a week, the bump ships with the affected modules marked not ported under Flux.

### 14. First experimental release

Contents: `gitops.engine: flux` for the 14 default kustomize modules, `keelson-profiles` and `keelson-tls`. Install by `helm install` only. Fresh installs only.

Not ported, so the render fails: mlflow, keelson-mlflow, cluster-local-gateway, knative-serving, kserve, kserve-ui, katib, trainer, spark-operator, model-catalog, model-registry. A profile with `mlflow.enabled` therefore fails under Flux.

Ported since then: cluster-local-gateway and knative-serving (#434, for v0.6.2), and kserve and kserve-ui (#435, for v0.6.2).

Acceptance:

1. `make argo-freeze` passes for all 52 scenarios and for NOTES. ArgoCD output equals v0.5.2 apart from the chart version string.
2. `make verify` passes with the Flux goldens. Parity passes for each. Every gate prints a count above zero. `make rules` lists every test file of this milestone.
3. On Kind (Kubernetes 1.37, Flux 2.10.2), `helm install` with engine `flux` reaches Ready on every Flux object, and the profiles smoke tests pass, in two runs in a row.
4. The order check passes, on first-reconcile times.
5. The data-safety check passes for every row of point 3, including an owner-only profile and the suspend-then-uninstall path, run with the commands as the docs print them.
6. On a running install, one change adds a second profile with a contributor and a group and removes a contributor from the first profile. Both releases become Ready, the new bindings exist and the removed binding is gone.
7. After three forced reconciles and one real apply, the aggregated ClusterRoles have rules, the dashboard `caBundle` is set and istio's `failurePolicy` is `Fail`.
8. The upgrade-order step passes.
9. An unported module, an ArgoCD-only value, an engine change made with Helm and an old Flux CRD each fail the render with a clear message.
10. The docs state the limits: experimental, one Flux minor, the one access row that differs, no migration, weaker upgrade order, a missing profile namespace holds back access changes, and the engine-change guard does not cover a root Application.
11. The push-event Flux job, with both scopes, is green on the release commit.

**Results for v0.6.0 (#401).** The numbers match the list above. The cluster runs are on `9d36dc9`, the head of the release PR #431, on Kind v1.37.0 with Flux 2.10.2.

1. **`make argo-freeze`: passed** on the release commit `1d02b8d`, run in the build session, not in CI: `argo-freeze: compared 52 scenarios (baseline has 52)` and `argo-freeze: OK, manifests and NOTES are equal`, against `v0.5.2`, for the default engine and for `gitops.engine=argocd`. The next commit, `9d36dc9`, only takes the gate out of `make verify`. The last CI run with the gate in was on `055298a`, before the version bump.
2. **`make verify`: passed** in `ci` on `9d36dc9` ([run 51695343243](https://github.com/abhishekpcnair/keelson/actions/runs/51695343243)). `flux-parity: 5 scenarios, 74 modules compared, 0 problem(s)`. `check_rules`: R1 to R5 and F4 checked 77 Flux modules, F1 70 Kustomizations, F2 7 HelmReleases, F3 9 sources, in 5 Flux scenarios. `flux-registry`: F5 checked 3 cross-kind edges in 16 ported modules, F6 2 modules and 7 HelmReleases. `kustomize_check: 45 scenario(s) built, 5 skipped`, each skipped one named with its twin. `make rules` ran all 16 test files that the milestone added (compared with `git diff --diff-filter=A origin/main` for `test_*` files).
3. **Two runs in a row: passed.** `profiles:helm@flux` in [run 51695349049](https://github.com/abhishekpcnair/keelson/actions/runs/51695349049/job/159803636898) and again in [run 51698003869](https://github.com/abhishekpcnair/keelson/actions/runs/51698003869/job/159812405754): "All 16 Kustomizations and HelmReleases Ready after 305s" and "after 304s", then `e2e (profiles): PASS`, and the Pod Security, login and group checks.
4. **Order: passed** in every Flux job. `core:helm@flux` ([job](https://github.com/abhishekpcnair/keelson/actions/runs/51695349049/job/159803637015)) printed a first success for all 14 Kustomizations, from 4 s (`istio-namespace`) to 265 s (`pipelines`) after the install, then "checked 27 dependsOn edge(s)" and "dependsOn order holds for every edge".
5. **Data safety: passed** in all three Flux jobs of run 51695349049 and in run 51698003869. Every step printed `0 lost or replaced`: 437 tracked objects in `core`, 443 to 445 in `profiles`, 439 to 440 in `tls`. The one exception is the generated `oauth2-proxy-parameters-*` ConfigMap: Flux replaces it when `tls.issuer` changes, and the check counts it as pruned. The `profiles` job covers the owner-only profile (step 6) and the suspend-then-uninstall path (step 7), which runs the two commands of `docs/uninstall.md` as printed. After the plain uninstall, "the 9 access objects are gone".
6. **Profile added later: passed**, twice: "profile added: OK. keelson-profiles-access failed 1 time(s) (1 before the resume); both releases Ready 26s after the resume". The new RoleBindings and policies of `keelson-e2e-added` are listed, and the check fails unless the removed contributor's binding is gone.
7. **Ignore: passed** in `core:helm@flux` and both `profiles:helm@flux` runs. After the install, after each of three forced reconciles and after the real apply: "failurePolicy is Fail, the caBundle is set, 3 aggregated ClusterRoles have rules". `managedFields` names `kustomize-controller` and `pilot-discovery` for `failurePolicy`, `cert-manager-cainjector` for the `caBundle` and `clusterrole-aggregation-controller` for the rules.
8. **Upgrade order: passed**, twice: after one `helm upgrade`, `dashboard` was Ready after 50 s and 49 s, and both profile releases after 5 s and 4 s. This is a values change on one chart version, not a version upgrade.
9. **Reject cases: passed.** Offline, in `make schema` of the `ci` run: `gitops-flux-module-not-ported`, `gitops-flux-profile-mlflow`, `gitops-flux-app-spec-override`, `gitops-flux-extra-source-repos`, `gitops-flux-destination-server` and `gitops-flux-prune-protection` are each rejected. On the cluster, in `core:helm@flux`: `helm upgrade` and `helm install` are refused with "ArgoCD already manages Keelson in this cluster (Application guard-check in namespace keelson-guard-check)" and with "the Kustomization CRD in this cluster has no spec.ignore".
10. **Docs: done.** `docs/flux.md` states each limit: the status note (experimental), "Before you start" (Flux 2.10 only), the warning at the top (no move, and no guard for a root Application), "Remove Keelson" (access is deleted) and "Limits" (weaker order on upgrade, and one missing profile namespace).
11. **Open until the merge.** The push-event job can run only on `main`. The same two scopes passed on `9d36dc9`, the tree that the merge gives. `tag-release` tags the merge commit only when its push runs of `ci` and `e2e` have passed, and the `e2e` push run holds `profiles:helm@flux` and `tls:helm@flux`.

### 15. Effect on earlier ADRs

These points stay true for ArgoCD. Under Flux they do not hold. Each ADR gets a one-line pointer to this one.

| ADR | Point | Under Flux |
|---|---|---|
| 0011 | 3: `argocd.pruneProtection.*` can switch the keep patches off | The keep patches are always on. Setting a switch to `false` fails the render |
| 0011 | 6: `helm` modules are not covered, and Keelson uses no post-renderer | A `postRenderers` patch on the HelmRelease is the keep guard for `helm` and `keelson` modules |
| 0009 | 8: a per-profile name may be up to 70 characters | `releaseName` is capped at 53. When MLflow is ported, a profile name over 46 characters cannot use it under Flux. The render fails and says so |

ADR 0004 (components) and ADR 0005 (Helm sources) stand unchanged.

### Not yet proven on a cluster

This table stays open after acceptance. Later issues fill it in. A trial result is evidence, not proof: the shipped templates must pass the check in the third column.

**Results (#429).** Each row now starts with its result, read from the job logs. Unless a row names another run, the run is [51679408899](https://github.com/abhishekpcnair/keelson/actions/runs/51679408899) on `0f7b5f2`, whose tree is the head of `integration/v0.6` before #429: the scopes `core:helm@flux`, `profiles:helm@flux` and `tls:helm@flux` on Kind v1.37.0 with Flux 2.10.2 and the chart under test. The text after "Before:" is the earlier evidence. No row turned out false.

**Upgrade between releases (#448).** Run on Kind, twice each, on `a26be58` ([51787646636](https://github.com/abhishekpcnair/keelson/actions/runs/51787646636), [51787661031](https://github.com/abhishekpcnair/keelson/actions/runs/51787661031)): v0.6.0 from the registry to the chart under test and back (`upgrade:helm@flux`), and the same with the old side on upstream `26.10.0-rc1` (`upgrade-pin:helm@flux`). The chart under test has a new version and the templates of v0.6.0. A field that cannot change was run as a rehearsal only, with one Deployment changed by hand ([51794161864](https://github.com/abhishekpcnair/keelson/actions/runs/51794161864); `docs/operations/failed-upgrade.md`). Not run: a real upstream change of such a field and the way back from it, an interrupted `helm upgrade`, an object that leaves the source or moves between modules, and an upgrade between two releases through a HelmRelease of the chart (#441 moved the tag between two versions with the same content). `docs/upgrade.md` and `docs/flux.md` say the same.

| Point | Evidence so far | What decides | If it fails |
|---|---|---|---|
| Core converges on Flux 2.10.2 with `wait: true` | **Proven.** `core:helm@flux`: "All 14 Kustomizations and HelmReleases Ready after 301s", and the core smoke tests pass. No Kustomization hung. That run had no opt-in module; the next row has Knative Serving (#434). Before: Seen in the trial on 2.10.2, two runs of three variants each ([51633263032](https://github.com/abhishekpcnair/keelson/actions/runs/51633263032), [51637686564](https://github.com/abhishekpcnair/keelson/actions/runs/51637686564)). No core Kustomization hung on `wait: true`. Opt-in modules were not tried. The trial used its own generated objects, not the templates of #392: a 10m timeout on each Kustomization, a 10 s retry, and an extra edge to every module of the previous wave. The chart renders the registry edges only, with a 5m timeout and a 1m retry. **Seen with the real chart**: six `core:helm@flux` runs on 2.10.2 in #420, all green ([51662704002](https://github.com/abhishekpcnair/keelson/actions/runs/51662704002), [51662713513](https://github.com/abhishekpcnair/keelson/actions/runs/51662713513), [51662731388](https://github.com/abhishekpcnair/keelson/actions/runs/51662731388), [51664718645](https://github.com/abhishekpcnair/keelson/actions/runs/51664718645), [51664730175](https://github.com/abhishekpcnair/keelson/actions/runs/51664730175), [51664730279](https://github.com/abhishekpcnair/keelson/actions/runs/51664730279)): all 14 Kustomizations Ready in 271 to 332 s | `core:helm@flux` | The module that hangs gets `flux.wait: false` and explicit health checks in its module file |
| An opt-in module converges with `wait: true`: Knative Serving (#434) | **Seen in two early runs** of the #434 branch, `knative:helm@flux`: [51779906286](https://github.com/abhishekpcnair/keelson/actions/runs/51779906286) on `0a7d390` and [51780352340](https://github.com/abhishekpcnair/keelson/actions/runs/51780352340) on `8503d8a`, all 16 Kustomizations Ready after 304 s and 332 s. `Certificate/routing-serving-certs` did not block it. In the second run the ignore check found the same `resourceVersion` on both Knative webhooks after three forced reconciles, and Knative filled emptied `rules` again | Two runs in a row of `knative:helm@flux` on the commit that merges | Stop and report. `flux.wait: false` needs a new ruling |
| An opt-in module converges with `wait: true`: KServe (#435), and it can be changed again after its controller was down | **Seen in one early run** of the #435 branch, [51786846133](https://github.com/abhishekpcnair/keelson/actions/runs/51786846133) on `1f66c60`: `kserve:helm@flux` and `kserve-jwt:helm@flux`, all 18 Kustomizations Ready after 272 s and 305 s; `kserve` first succeeded 61 s after `knative-serving`. With the JWT check, upstream's tests 1 to 7 passed. With `kserve-controller-manager` at 0 replicas, the reconcile failed on `clusterservingruntime.kserve-webhook-server.validator`; a changed `domain` did not land. (That 52 objects kept their `resourceVersion` proves little: nothing else was pending. The check now puts drift on one ClusterRole and one ConfigMap first.) In [51790708369](https://github.com/abhishekpcnair/keelson/actions/runs/51790708369) on `9fa3a83`, no Warning event of `kserve` named the webhook after the install. After `kubectl delete validatingwebhookconfiguration clusterservingruntime.serving.kserve.io` it landed in 45 s with no forced reconcile, and Flux made the webhook configuration again. kustomize-controller: 0 restarts, pod peak 600 to 644 MiB, file cache included (limit 1 Gi). Not shown: a controller that is down because of its image, and an upgrade across a changed upstream pin | Two runs in a row of `kserve:helm@flux`, and one of `kserve-jwt:helm@flux` and of `kserve:helm`, on the commit that merges | Stop and report. The limit stays in `docs/flux.md` |
| `spec.ignore` stays quiet over repeated and forced reconciles; `failurePolicy` is sent on create | **Proven.** The ignore check, in `core:helm@flux` and `profiles:helm@flux`: after the install and after each of three forced reconciles, `failurePolicy` is `Fail`, the `caBundle` is set and 3 aggregated ClusterRoles have rules; "the kustomize-controller log shows no write to the 5 objects". After a real apply, the ignored field kept its runtime value in each of 3 watch events of every object. On create: "the istio webhook was created with failurePolicy Ignore, and istiod set Fail". Before: Seen in the trial ([51637686564](https://github.com/abhishekpcnair/keelson/actions/runs/51637686564), all three variants). Five real reconciles of istio, kubeflow-roles, kubeflow-istio-resources, dashboard, pipelines and workspaces changed nothing. A forced real apply of the istio webhook, the dashboard webhook and the kubeflow roles kept the rules, the `caBundle` and `failurePolicy`. In a control without `spec.ignore`, Flux rewrote the istio webhook, the kubeflow roles and the poddefaults roles on every reconcile. Not explained: the control did not rewrite the dashboard webhook; its rule stays. Still open: `failurePolicy` on create (source reading only), and the rules as the shipped templates write them | The ignore check | ClusterRoles fall back to Flux-only removal patches. istio has no fallback: the release waits |
| istiod, cainjector and the aggregation controller can still change a field after Flux has adopted it | **Proven.** The ignore check, step 4: "istiod set failurePolicy to Fail again", "cainjector filled the caBundle again", "kubeflow-edit got the rule of a new aggregated role". After the real apply, `managedFields` names kustomize-controller (Apply) and pilot-discovery (Update) for `failurePolicy`, cert-manager-cainjector for the `caBundle` and clusterrole-aggregation-controller for the rules. Before: Source reading only: Flux sends the live value and co-owns the field | The ignore check, which reads `managedFields` after a real apply and then makes the owner change the field again | Same as the row above |
| helm-controller keeps `helm.sh/resource-policy: keep` objects when a HelmRelease is deleted, with the annotation added by a post-renderer | **Proven, with the real chart.** The data-safety check in `profiles:helm@flux`: "after HelmRelease keelson-profiles was deleted: 443 tracked, 0 lost or replaced", and the same after `keelson-profiles-access` was deleted. In `tls:helm@flux`, with `keep: all`: "after TLS was turned off: 439 tracked, 0 lost or replaced", and the `Certificate` kept its UID. Still not covered: the data inside a PVC. The check compares identity only. Before: Helm 4.3 source: the stored manifest is the post-rendered one, and uninstall filters on it. Seen in the trial, one run ([51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584)): a Profile, its namespace, a user's PVC in it and a PVC owned by a release kept their UIDs. Without the patch all four were deleted. Offline, with the patches as #393 renders them: `keep: all` on `keelson-tls` puts the annotation on every object. Not covered on a cluster: `keelson-tls` with `keep: all`, a PVC bound to real data, and the real parent chart (a stand-in chart was uninstalled) | The data-safety check | No fallback. No HelmRelease module ships until it holds |
| Two profile releases settle: on a fresh install, and when a profile is added to a running install | **Proven.** Fresh install, `profiles:helm@flux`: all 16 objects Ready after 332 s, and after 272 s in [51679411371](https://github.com/abhishekpcnair/keelson/actions/runs/51679411371) on `3a7c945`. Added later, with a forced retry: "keelson-profiles-access failed 1 time(s) (1 before the resume); both releases Ready 26s after the resume" (31 s in [51679411371](https://github.com/abhishekpcnair/keelson/actions/runs/51679411371)). **Over a chart version upgrade (#448): proven.** Both releases moved to the new chart source and back, Ready each time, with the same UID and the same RoleBinding and AuthorizationPolicy ([51787646636](https://github.com/abhishekpcnair/keelson/actions/runs/51787646636), [51787661031](https://github.com/abhishekpcnair/keelson/actions/runs/51787661031), both upgrade scopes). Before: One release settled on a fresh install, on its first retry ([51633263032](https://github.com/abhishekpcnair/keelson/actions/runs/51633263032)). The stuck upgrade of one release is from Helm source and a fake-client test. Seen in the trial, one run ([51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584)): both releases Ready 125 s after a fresh install began, and 3 s after one change that added a profile and removed a contributor. One release got stuck on the same change (14 failed tries in 7 minutes). Not covered: a retry in the "added later" step, because the namespace appeared before the first try, and a chart version upgrade | The data-safety check, step "profile added later" | One HelmRelease per profile for the access objects, so one profile cannot hold back another |
| A release whose post-rendered manifest is empty (owner-only profiles) installs and becomes Ready | **Proven.** The data-safety check in `profiles:helm@flux`, step 6: "An owner-only profile as the only profile: the access release has nothing to apply and is Ready", with 0 lost or replaced. Before: The post-render code returns an empty manifest without an error. Seen in the trial, one run ([51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584)): Ready in 2 s, and Ready again after a first contributor was added and removed. Offline, the access release #393 renders for an owner-only profile has an empty manifest after its patches. Not covered: that release on a cluster | The data-safety check, owner-only step | The parent does not render the access release when no profile sets contributors, viewers or groups |
| A HelmRelease that needs a Kustomization settles by retries alone | **Proven.** With the 30 s retry and no `dependsOn` across kinds: `profiles:helm@flux` reached Ready on all 16 objects after 332 s, and `tls:helm@flux` on all 15, `keelson-tls` included, after 302 s. Before: Seen in the trial for the `Profile` CRD, on a fresh install ([51633263032](https://github.com/abhishekpcnair/keelson/actions/runs/51633263032)): Ready at 226 s with a 10 s retry. With the 30 s retry of point 4, both profile releases were Ready 125 s after the first apply, after 3 and 4 failed tries ([51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584), one run). Not covered: `keelson-tls` | `profiles:helm@flux` and `tls:helm@flux` | The component fails its own render until the API kinds it needs are served, through a value passed only under Flux |
| Cross-kind order on upgrade | **Proven for one values change.** The upgrade-order check in `profiles:helm@flux`: after one `helm upgrade`, `dashboard` was Ready after 47 s and both profile releases after 4 s; the new label was on the namespace after 65 s and the new RoleBinding after 1 s. It ran twice more in [51679411371](https://github.com/abhishekpcnair/keelson/actions/runs/51679411371), with 48 s and 4 s both times. **A chart version upgrade (#448): run.** With a new upstream tag, all 16 objects were Ready 211 s and 271 s after `helm upgrade` ([51787646636](https://github.com/abhishekpcnair/keelson/actions/runs/51787646636), [51787661031](https://github.com/abhishekpcnair/keelson/actions/runs/51787661031), `upgrade-pin:helm@flux`). In between they showed `ArtifactFailed` for less than 30 s and then `DependencyNotReady`. In [51787661031](https://github.com/abhishekpcnair/keelson/actions/runs/51787661031), `pipelines` also showed `BuildFailed` at 210 s and 241 s and was Ready by 271 s; its message was not recorded, so the cause is not known. The two tags have the same objects, so no HelmRelease needed something that a Kustomization had not yet made: the order across kinds was not put under stress. Before: Argued in point 4, not run | The upgrade-order check | Document the limit, or stamp the chart version on each Kustomization and make the component wait for it |
| helm-controller's post-renderer accepts the keep patch as the kustomize CLI did | **Proven.** The shipped patches ran in helm-controller 1.7.3 in `profiles:helm@flux` and `tls:helm@flux`: every release became Ready; the `Profile`s and the `Certificate` kept their UIDs when their release went, and the 9 access objects, which carry no keep, were deleted ("the 9 access objects are gone"). Before: Same library, run with the CLI. Seen in the trial, one run ([51644430584](https://github.com/abhishekpcnair/keelson/actions/runs/51644430584)): helm-controller accepted the keep patch and the kind-only `$patch: delete`. The patches as the shipped templates write them (#393) pass offline, in kustomize 5.8.1 and in the post-render code of helm-controller 1.7.3: `keelson-profiles` is left with only `Profile` objects, each kept; `keelson-profiles-access` with every other object, none kept; each object is in exactly one of the two. Not covered: the shipped patches on a cluster | The data-safety check | Rewrite the patch target |
| The two in-cluster guards behave inside a real `helm install` | **Proven** in [51688055059](https://github.com/abhishekpcnair/keelson/actions/runs/51688055059) on `ba4c987` (the #429 branch, `core:helm@flux`). Engine change, server-side dry runs: with one labelled Application in the namespace `keelson-guard-check`, which `argocd.namespace` does not name, `helm upgrade` and `helm install` both fail with "Application guard-check in namespace keelson-guard-check"; the upgrade passes without the CRD and with an unlabelled Application. Old Flux, real calls on the running install: with a copy of the Flux 2.10.2 Kustomization CRD whose `v1` schema has no `spec.ignore`, `helm upgrade keelson` and `helm install keelson-second` both fail with "the Kustomization CRD in this cluster has no spec.ignore". The release stayed at revision 3, `deployed`, and no spec of a Keelson Flux object changed. After the CRD came back, a forced reconcile of `istio` passed and all 14 Kustomizations were Ready, every spec as before. The copy keeps unknown fields of `spec`, so that the swap cannot drop the stored `spec.ignore` of the install. Not run: a real Flux 2.8 or older. Its CRDs met the guard only against a stub API server. Before: Engine change: seen on Kind with Flux 2.10.2 and server-side dry runs ([51669630869](https://github.com/abhishekpcnair/keelson/actions/runs/51669630869)). An upgrade and a new release both failed with one labelled Application in the cluster, and the upgrade passed without it. Old Flux: only against a stub API server, with the real CRDs of Flux 2.4.0 and 2.8.0 (both fail) and 2.10.2 (passes) | The guard check, with the other engine's CRDs absent | Drop the engine-change guard and document the limit |
| The order check's `status.history` is filled as read in the source | **Proven.** The order check reads `status.history` in every Flux job. In `core:helm@flux` it printed a first success for all 14 Kustomizations, then "checked 27 dependsOn edge(s)" and "dependsOn order holds for every edge". Before: Not tried: the trial's order check read the kustomize-controller log instead. Source reading (`firstReconciled` is kept across repeats of one digest) | `core:helm@flux` | Record first-Ready times in the wait loop itself |
| The `install.yaml` checksum for 2.10.2 | **Proven.** `make kind-up` downloads `install.yaml` in every Flux job and stops unless its sha256 equals the pin. All Flux jobs named here passed that step ("Installing Flux v2.10.2"). Before: Taken from one download | The Kind bootstrap issue re-downloads and compares | Stop and report |
| The parent chart as a HelmRelease: helm-controller renders it, `lookup` works there, and `disableWait` with `RetryOnFailure` settles | **Proven in two runs on one commit** (#441), [51794281647](https://github.com/abhishekpcnair/keelson/actions/runs/51794281647) and [51794307078](https://github.com/abhishekpcnair/keelson/actions/runs/51794307078) on `c51d11b`, scope `profiles:helmrelease@flux`: install, a values change, a new `ref.tag`, the engine guard, detach and adopt, removal. The chart version was `<version>+<digest>` and the chart source of the components had the tag without the digest (point 7). Not run: a parent Kustomization, `serviceAccountName`, another namespace, the old-Flux guard, an upgrade from v0.6.0 |

Out of scope for the first release, and unproven: recovery of trainer when its webhook is down, controller memory with all modules, and a live move from ArgoCD.

## Consequences (including the effect on upstream bumps)

- **Upstream bumps cost more.** Each bump must pass on both engines once Flux has shipped. Parity keeps the 678 s build to one run. The Flux goldens, the cross-kind table and the one-webhook check are re-read at each bump.
- A bump changes the source name. Kustomizations move to the new tag in one write each. An object that moves between two modules in a bump can be pruned by the module that reconciles first. The bump report lists such objects. It also filters the Flux pin lines (source name, `ref.tag`, `sourceRef.name`) out of the golden diff, and the bump command gains steps for `flux.ignore`, the cross-kind table and the Flux goldens. One issue of this milestone does that, because the next release is a bump.
- `make argo-freeze` leaves `make verify` at v0.6.0. After that, NOTES output has no standing gate again. Later Flux ports run the tool by hand.
- A Flux bump is a second pin to follow, with its own e2e run.
- Every module and patch is now reviewed for two engines. Module files gain a small `flux:` key, which is engine data in a registry that was meant to be neutral. The other choice was to change ArgoCD output.
- ArgoCD annotations inside components stay. They do nothing under Flux. Removing them is a cleanup, not a need.
- Under Flux, access objects go when their release goes. ArgoCD leaves them. The uninstall page states both.
- Under Flux, the profiles component is two releases. A profile whose namespace never appears holds back access changes for every profile until it is fixed or removed. How ArgoCD behaves in the same case was not compared.
- The engine-change guard protects Helm installs only. A root Application has no guard.
- Under Flux, upgrade order across kinds rests on retries. ArgoCD under a root Application orders by wave.
- Flux has no AppProject. The controllers run with their default rights.
- Tags now wait for a Flux job with two scopes, about 25 more runner-minutes per push to `main`. If a Flux job blocks an urgent ArgoCD fix, the maintainer may release with the job marked non-blocking under a tracked issue.
- Later work, one issue each: mlflow with keelson-mlflow, cluster-local-gateway with knative-serving (done, #434), kserve with kserve-ui (done, #435), katib, trainer, spark-operator, model-catalog, model-registry; an upgrade between two releases through the parent HelmRelease (the HelmRelease itself is done, #441); `make status` for Flux; cosign `verify`; a Flux override key.
