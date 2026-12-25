# Changelog

## v0.6.0

2026-12-25. Keelson can now install Kubeflow with Flux in place of ArgoCD. **Flux support is experimental.** Upstream is still Kubeflow Community Distribution `26.10.0`.

**If you use ArgoCD, nothing changes.** ArgoCD is still the default. The rendered Applications and the install notes are the same as in v0.5.2, byte for byte, apart from the chart version. No values change is needed. Never change `gitops.engine` on a running install: there is no supported move between the engines. See [Upgrade: v0.5.2 to v0.6.0](docs/upgrade.md#v052-to-v060).

**If you want to try Flux**, follow [Flux setup](docs/flux.md). Set `gitops.engine: flux` and run `helm install` on a cluster that already has Flux 2.10 and no Keelson.

What works under Flux, on Kind in CI:

- The 14 default modules: cert-manager, Istio, Dex, oauth2-proxy, the dashboard, Pipelines and Workspaces.
- Profiles, with contributors and groups, and a self-signed TLS certificate.
- A module, a profile or TLS that you turn off, and `helm uninstall`, delete no workload and no data.

What does not work under Flux yet:

- The opt-in modules: MLflow, Knative, KServe, Katib, Trainer, Spark Operator, Model Registry and Model Catalog. The render fails and names the module, so nothing is half installed.
- A move from ArgoCD to Flux, or back.
- A private mirror of the Kubeflow manifests, or a private chart registry.
- `make status`, and a signature check inside the cluster.

What nobody has run under Flux:

- A cluster other than Kind, and a Flux version other than 2.10.2.
- An upgrade from one Keelson release to the next. This is the first release with Flux.
- `helm install` of the published `0.6.0` chart. That can run only after the release.

One thing differs from ArgoCD: under Flux, `helm uninstall` deletes the access that Keelson gave to contributors, viewers and groups. [Uninstall](docs/uninstall.md#keep-access-suspend-first) shows how to keep it.

What ran on this tree:

- **Release e2e matrix**, 28 scopes, in CI on the release PR #431 at 9d36dc9, started by hand in three batches ([run 51695349049](https://github.com/abhishekpcnair/keelson/actions/runs/51695349049), [run 51696616982](https://github.com/abhishekpcnair/keelson/actions/runs/51696616982), [run 51697895716](https://github.com/abhishekpcnair/keelson/actions/runs/51697895716)): the 27 scopes of the `integration/v0.6` list and `core:helm@flux`. Every job ran cold, with no image cache. 27 scopes passed on their first run. `katib-external-db:helm` failed in `make kind-up`, before Keelson was installed: `public.ecr.aws` answered `toomanyrequests: Data limit exceeded` seven times for an ArgoCD image. Its repeat passed ([run 51699986613](https://github.com/abhishekpcnair/keelson/actions/runs/51699986613)). In `kserve:root-app`, upstream `kserve_test.sh` passed on the second of its two allowed attempts, after the known test 2b race (#262).
- **Upgrade from v0.5.2** through the root Application, scope `upgrade:root-app`, in the first batch: `upgrade check from v0.5.2: PASS (0 failures, 0 notes)`. This is an ArgoCD upgrade.
- **Flux**, on Kind v1.37.0 with Flux 2.10.2: `core:helm@flux`, `profiles:helm@flux` and `tls:helm@flux` in the first batch, a second `profiles:helm@flux` run ([run 51698003869](https://github.com/abhishekpcnair/keelson/actions/runs/51698003869)) and a second `core:helm@flux` run on the pull request ([run 51695343205](https://github.com/abhishekpcnair/keelson/actions/runs/51695343205)). Every Flux object became Ready: 14 after 271 s, 16 after 305 s and 304 s, 15 after 272 s. The `dependsOn` order held for all 27 edges. No tracked object was lost or replaced in any data-safety step, apart from one generated oauth2-proxy ConfigMap, which Flux replaces when `tls.issuer` changes. Both guards refused `helm install` and `helm upgrade`.
- **`ci`** passed on 9d36dc9 ([run 51695343243](https://github.com/abhishekpcnair/keelson/actions/runs/51695343243)), and so did the `release` workflow's chart dry run ([run 51695343727](https://github.com/abhishekpcnair/keelson/actions/runs/51695343727)). After 9d36dc9 only docs, this changelog, one Artifact Hub text and the failure cleanup of one Flux e2e check changed.

SBOM: the `sbom` dry run passed on `integration/v0.6` at 0c33553 ([run 51684764714](https://github.com/abhishekpcnair/keelson/actions/runs/51684764714)), with chart version `0.5.2`. It is not on this tree; no image changed after it. The job took 37 minutes. The first pass attested 108 SBOMs in full and 1 by reference (`attested=108 referenced=1`). The second pass attested none: `sbom: attested=0 referenced=0 skipped=109 failed=0 not-tried=0`. That is the same 109 images as in v0.5.2. The dry run uses a throwaway key and does not write to the public transparency log.

### Features

- **Flux as a second GitOps engine, experimental.** New values `gitops.engine` (`argocd`, the default, or `flux`) and `gitops.flux.namespace`. With `flux`, the chart renders one `GitRepository` for the pinned Kubeflow release and one Flux `Kustomization` for each of the 14 default modules, in `dependsOn` order. ArgoCD output does not change (#385, #387, #392)
- Under Flux, profiles and TLS are HelmReleases of the Keelson chart: `keelson-profiles`, `keelson-profiles-access` and `keelson-tls`. New value `keelson.selfSource.insecure` is for a plain-HTTP test registry (#393)
- Under Flux, `helm install` and `helm upgrade` fail early in two cases: the cluster's Flux is older than 2.9, or ArgoCD already manages Keelson there, in any namespace. The second guard does not cover a root Application (#397, #429)
- CI installs Keelson with Flux on Kind: `core:helm@flux` on pull requests that touch Flux files, and `profiles:helm@flux` and `tls:helm@flux` on every push to `main`, so both gate release tags. The Flux checks cover the `dependsOn` order, data safety by UID, a profile added later, ignored fields and the order of an upgrade (#383, #384, #388, #391, #394, #395, #396)
- New gates in `make verify`: `make flux-parity` proves that each Flux scenario equals its ArgoCD twin, and `make flux-registry` checks the Flux data of the module files. `make argo-freeze` compares ArgoCD output with a released chart; it was a gate for this release only (#382, #389, #390)
- `make rules` finds the unit tests by itself, and `hack/bump_report.py` knows the Flux engine (#379, #400)

### Fixes

- The rule checks, `list_images.py` and `image_sizes.py` read rendered output through one reader. An unknown delivery kind, a module without exactly one source and a Flux object without an ArgoCD twin now fail (#380, #381, #386, #409)
- e2e only: `kserve.sh` no longer passes on an accepted 404 or 503 in upstream's test 2b. It repeats the host-based request for up to 60 s and needs a 200 with a prediction (#265)

### Upstream

- Keelson still pins Kubeflow Community Distribution `26.10.0`. The next upstream release, `27.03`, is planned for v0.7.
- The Flux engine is tested with Flux `v2.10.2` only. Keelson installs no Flux controller.

### Docs

- New page: Flux setup (`docs/flux.md`), with what works, the limits and what a cluster run has proven (#398, #427)
- The uninstall, upgrade, failed-upgrade, backup and troubleshooting pages say what Flux does differently (#399)
- ADR 0012 records the design of the Flux engine, and the result of each cluster check (#378, #429)
- The README, the ledger and the release checklist record the checks of the `v0.5.2` tag (#185)

### Not yet verified

These rows of the [verification ledger](docs/verification.md) are not `verified`. Each needs a run before its docs drop the note.

- Flux: `flux uninstall`; a CRD, PVC or Namespace that leaves the upstream source; the data inside a PVC after an uninstall; deleting the workloads and data after `helm uninstall` (#395): [Kind (v0.6 scope, Flux)](docs/verification.md#kind-v06-scope-flux)
- Flux: `helm install` of the published `0.6.0`; the `flux bootstrap` patch; a cluster other than Kind; `gitops.flux.namespace` other than `flux-system`; an upgrade between two releases; `tls.issuer: letsencrypt`; profile `viewers` (#398): [Kind (v0.6 scope, Flux)](docs/verification.md#kind-v06-scope-flux)
- Profile viewers, `profiles[].viewers` (#9): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The local pull-through image cache for Kind, dev only (#251): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- KServe Standard mode (#157): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Hub on external PostgreSQL through the root Application, and its TLS modes `require` and `verify-full` (#169): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Module page notes that no smoke test covers (#157, #159, #161, #173), with the kept `mysql-pv-claim` and the Model Registry upgrade-first rule (#166): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- The move from deployKF (#160, #171): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- `helm upgrade` in the `profiles` upgrade test, the snapshot upload when the upgrade test fails, and the upgrade on AKS (#187, #191): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Uninstall (#187): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Backup and restore (#189): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- The `KSN` error codes of `make kind-up`, `make e2e` and `make status` (#212, #213): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Prune protection for upstream Namespaces (#289): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The Dex login gates (#265 part 2): cause documented upstream, not reproduced: [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ART explainer tag of an InferenceService made before the upgrade (#223): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The KServe controller restart after a plain `helm install` (#265 part 2b): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- Route `Ready`, path routing and host-based URLs on `domain` (#164): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The upstream bump drill, step 7 (#209): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch from bundled Katib MySQL (#167): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The memory figure of the Kind lite profile (#205): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch to the renamed upstream repo (#201): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ArgoCD UI look at the `spec.info` rows (#214): [Kind (v0.5.1 scope)](docs/verification.md#kind-v051-scope)
- The dashboard menu look: hidden entries and an external link in a new tab (#216): [Kind (v0.5.1 scope)](docs/verification.md#kind-v051-scope)
- Recovery from a failed upgrade: the API server part on Kind, and the full drill with ArgoCD and KServe (#368): [Kind (v0.5.2 scope)](docs/verification.md#kind-v052-scope)
- The `sbom` job's error paths: a cosign retry that then succeeds, and the format of Fulcio errors (#278): [Release workflow](docs/verification.md#release-workflow)

The AKS, Scheduled workflows and After a tag tables are exempt; they run after a release.

### Known issues

- A member of a profile group gets `403` on Workspaces through the gateway (#260). [Ledger](docs/verification.md#kind-v01-scope).
- The external object store `weed` proof gate failed, so remote sync for Pipelines artifacts is deferred with no target release (#38, ADR 0007). [Ledger](docs/verification.md#kind-v02-and-v03-modules).
- KServe after a plain `helm install`: InferenceServices may not start until the KServe controller restarts (#265). See [v0.5.0](#v050).
- With `auth.clusterLocalGateway.requireJwt`, a request with a token gets `404` from `cluster-local-gateway` in the e2e runs (no route on that port, #262), so the runs show that a request with no token is denied, not that namespace isolation works (#172).

### Known limits

- The Flux engine is experimental, and its limits are listed in [Flux setup](docs/flux.md#limits). The short list is at the top of this section.
- Under Flux, one missing profile namespace holds back every access change: until it is fixed, a contributor you removed from another profile keeps access.
- MLflow has no supported downgrade from 3.19.0 (#367). See [v0.5.2](#v052).
- `v0.2.0`, `v0.3.0` and `v0.4.0` have no SBOM archive and only partial SBOM attestations. This will not be fixed (#275). Use `v0.4.1` or later. [Ledger](docs/verification.md#release-workflow).
- An SBOM over 16 MiB gets a signed reference, not a full attestation (#278). The dry run on 0c33553 had one, the same image as in `v0.5.2`:

```
REFERENCE: kserve/lmsysorg_sglang_v0.5.14.cdx.json 23466818 sha256:1bf6c3236fcc121164201b3883aaeedb38cdf8ba34ddeaffa2012c716090e6ba sbom-ref-lmsysorg_sglang_v0.5.14.1bf6c3236fcc.cdx.json
```

The tag run makes the SBOM again, so the sha256 on the release differs.

## v0.5.2

2026-12-24. The second patch release after v0.5.0, still on upstream Kubeflow Community Distribution `26.10.0`. What you will notice:

- **MLflow moves to 3.19.0, with a one-way database migration (#367).** If a profile has MLflow on, back up that profile's MLflow database **before** you upgrade Keelson. The migration runs as soon as ArgoCD syncs the new release, and MLflow 3.18.1 does not start on a migrated database. A Git revert does not undo it. Follow [Upgrade: v0.5.1 to v0.5.2](docs/upgrade.md#v051-to-v052).
- **A new opt-in module, Spark Operator, marked experimental (#206).** It is off until you turn it on. See [Spark Operator](docs/modules/spark.md).
- **The image-list attestation has a new predicate type (#229).** `cosign verify-attestation --type custom` finds nothing on this release. Use `--type https://abhishekpcnair.github.io/keelson/attestation/image-list/v1`; the [README](README.md#install) has the full command.
- **A new page, [Recover from a failed upgrade](docs/operations/failed-upgrade.md) (#368).** It covers a new CRD that is applied while its controller fails. The full recovery is not yet verified end to end.

No values change is needed. With MLflow off and no new module turned on, only the chart version and the links built from it change. Most other entries below are tooling and docs.

What ran on this tree:

- **Release e2e matrix**, 25 scopes, in CI on the release PR #375 at 92ef48d ([run 51587384456](https://github.com/abhishekpcnair/keelson/actions/runs/51587384456)): profiles, tls, external MySQL, the upgrade from v0.5.1, knative, kserve, `kserve-jwt`, katib, Katib on external MySQL, trainer, mlflow, hub, Hub on external PostgreSQL, lite and the new `spark`, by `helm install` and through the root Application where the matrix has both. Every job passed on its first run. In both `kserve-jwt` jobs, upstream `kserve_test.sh` passed tests 1 to 7 on the second of its two allowed attempts: the first got `403` in test 2b, the known race of #262. In both `kserve` jobs it needed no second attempt. In both `mlflow` jobs, checks 7 to 10 printed `ok`. In `kserve:helm`, the domain check printed `kserve-domain: OK`.
- **MLflow upgrade from v0.5.1**, scope `upgrade-mlflow` (#373), at 92ef48d ([run 51588232624](https://github.com/abhishekpcnair/keelson/actions/runs/51588232624)): through the root Application and with `helm upgrade`. In both, both profiles went from `3.18.1` to `3.19.0`, and the one MLflow run that the test makes in each profile before the upgrade read back after it. Both databases are SQLite. The migration of an external database has not been run.
- **The `release` workflow's chart dry run** passed on 92ef48d ([run 51587314158](https://github.com/abhishekpcnair/keelson/actions/runs/51587314158)), and `ci` passed on the same commit ([run 51587313677](https://github.com/abhishekpcnair/keelson/actions/runs/51587313677)). After 92ef48d only docs and this changelog changed.

SBOM: the `sbom` dry run passed on `main` at 2476b7f ([run 51582664561](https://github.com/abhishekpcnair/keelson/actions/runs/51582664561)), the commit this release was cut from, with chart version `0.5.1`. It is not on this tree. It took 41 minutes. The first pass attested 108 SBOMs in full and 1 by reference (`attested=108 referenced=1`). The second pass attested none: `sbom: attested=0 referenced=0 skipped=109 failed=0 not-tried=0`. That is one image more than in v0.5.1: the Spark operator. The dry run uses a throwaway key and does not write to the public transparency log.

What ran before this tree, on the pull requests:

- **MLflow upgrade from v0.5.1**, the same scope, on 45cb18d: root Application ([run 51567771432](https://github.com/abhishekpcnair/keelson/actions/runs/51567771432)) and `helm upgrade` ([run 51574310531](https://github.com/abhishekpcnair/keelson/actions/runs/51574310531)). The first run's `helm` job failed in the Pipelines smoke test on v0.5.1, before the upgrade; the second run is its repeat.
- **Spark Operator**, scopes `spark:helm` and `spark:root-app`, on 5e35b82 ([run 50518532289](https://github.com/abhishekpcnair/keelson/actions/runs/50518532289)).
- **Laptop runs on Kind**, after v0.5.1: the quickstart install with a git source (#143), `make kind-up` diagnostics (#145), prune protection for CRDs and PVCs (#166), the stop on low inotify limits (#182) and the client tools guide (#219). The [ledger](docs/verification.md) links each run.

### Features

- opt-in `spark-operator` module, experimental: Kubeflow Spark Operator 2.5.2 from upstream's `applications/spark/spark-operator/overlays/kubeflow`, in namespace `kubeflow` (#206)
- the image-list attestation uses its own predicate type, `https://abhishekpcnair.github.io/keelson/attestation/image-list/v1`, in place of `custom`; the README shows how to verify it for each release range (#229)
- the e2e scope `upgrade-mlflow:<install>` upgrades from the last release with MLflow on, and reads an MLflow run seeded on the old release back through the new server (#373)
- `hack/bump_report.py <old> <new>` prints the mechanical `/upstream-bump` checks for two upstream tags, and lists golden diff lines other than `targetRevision` (#282)

### Fixes

- `make kind-up` reads upstream's pinned `KIND_NODE_IMAGE` line with or without the `${KIND_NODE_IMAGE:-...}` default (#284)
- `make kustomize-check` stops when `.cache/render` was rendered at another upstream tag than `upstream.manifestsRef`, instead of checking a stale render; run `make clean golden-check` to render again (#283)
- e2e only: the kserve test waits up to 2 minutes for KServe's webhook before the ART dry run, so a controller restart just before it no longer fails the test (#351)

### Upstream

- MLflow chart 3.19.0. MLflow migrates its tracking database on start, and the migration is one-way: back up each profile's MLflow database before you upgrade (#367)
- ArgoCD v3.6.7 and metrics-server v0.9.2 for `make kind-up`, and the v3.6.7 `argocd` CLI in CI. ArgoCD v3.6.7 reports an HPA with a metrics-fetch failure as Progressing for 2 minutes before Degraded (#366)
- Keelson still pins Kubeflow Community Distribution `26.10.0`.

### Docs

- new page: recover from a failed upgrade, when a new CRD is applied and its controller does not come up (#368)
- `MAINTENANCE.md` and the factory give one target for following an upstream release: a Keelson release within 4 weeks of the tag, aiming for 2 (#293)
- the design doc says an upstream release opens a bump issue, not an automated bump PR (#294)
- the design doc names its author by GitHub handle, as the factory does (#280)
- comments that state an upstream fact at the pinned tag carry `upstream-fact:`, `/upstream-bump` lists them for re-checking, and `make rules` (U1) fails on a new unmarked one (#285)
- `hack/deploykf-convert` is now a small package under `hack/deploykf/`; its usage and output do not change (#176)
- CLAUDE.md rule 5 reads "one issue per branch"; a milestone PR only packages reviewed issues (#237)
- CLAUDE.md rule 5 also names PR mode, an issue's own PR into `main` outside a milestone (#350)

### Not yet verified

These rows of the [verification ledger](docs/verification.md) are not `verified`. Each needs a run before its docs drop the note.

- Profile viewers, `profiles[].viewers` (#9): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The local pull-through image cache for Kind, dev only (#251): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- KServe Standard mode (#157): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Hub on external PostgreSQL through the root Application, and its TLS modes `require` and `verify-full` (#169): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Module page notes that no smoke test covers (#157, #159, #161, #173), now with the kept `mysql-pv-claim` and the Model Registry upgrade-first rule (#166): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- The move from deployKF (#160, #171): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- `helm upgrade` in the `profiles` upgrade test, the snapshot upload when the upgrade test fails, and the upgrade on AKS (#187, #191): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Uninstall (#187): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Backup and restore (#189): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- The `KSN` error codes of `make kind-up`, `make e2e` and `make status` (#212, #213): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Prune protection for upstream Namespaces (#289): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The Dex login gates (#265 part 2): cause documented upstream, not reproduced: [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ART explainer tag of an InferenceService made before the upgrade (#223): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The KServe controller restart after a plain `helm install` (#265 part 2b): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- Route `Ready`, path routing and host-based URLs on `domain` (#164): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The upstream bump drill, step 7 (#209): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch from bundled Katib MySQL (#167): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The memory figure of the Kind lite profile (#205): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch to the renamed upstream repo (#201): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ArgoCD UI look at the `spec.info` rows (#214): [Kind (v0.5.1 scope)](docs/verification.md#kind-v051-scope)
- The dashboard menu look: hidden entries and an external link in a new tab (#216): [Kind (v0.5.1 scope)](docs/verification.md#kind-v051-scope)
- Recovery from a failed upgrade: the API server part on Kind, and the full drill with ArgoCD and KServe (#368): [Kind (v0.5.2 scope)](docs/verification.md#kind-v052-scope)
- The `sbom` job's attestations on a tag, checked with `cosign verify-attestation` (#278): [Release workflow](docs/verification.md#release-workflow)

The AKS, Scheduled workflows and After a tag tables are exempt; they run after a release. The new image-list predicate type (#229) is in the After a tag table, and is first checked on this tag.

### Known issues

- A member of a profile group gets `403` on Workspaces through the gateway (#260). [Ledger](docs/verification.md#kind-v01-scope).
- The external object store `weed` proof gate failed, so remote sync for Pipelines artifacts is deferred with no target release (#38, ADR 0007). [Ledger](docs/verification.md#kind-v02-and-v03-modules).
- KServe after a plain `helm install`: InferenceServices may not start until the KServe controller restarts (#265). See [v0.5.0](#v050).
- With `auth.clusterLocalGateway.requireJwt`, a request with a token gets `404` from `cluster-local-gateway` in the e2e runs (no route on that port, #262), so the runs show that a request with no token is denied, not that namespace isolation works (#172).

### Known limits

- MLflow has no supported downgrade from 3.19.0. To go back to v0.5.1 you restore each profile's MLflow database from a backup. Those steps are in [the upgrade notes](docs/upgrade.md#v051-to-v052), and nobody has run them yet (#367).
- `v0.2.0`, `v0.3.0` and `v0.4.0` have no SBOM archive and only partial SBOM attestations. This will not be fixed (#275). Use `v0.4.1` or later. [Ledger](docs/verification.md#release-workflow).
- An SBOM over 16 MiB gets a signed reference, not a full attestation (#278). The dry run on 2476b7f had one, the same image as in `v0.5.1`:

```
REFERENCE: kserve/lmsysorg_sglang_v0.5.14.cdx.json 23466818 sha256:36ef1f53eff624236a27d8ea67794f8e7ca07ec56b3e45833417d2a3cdaf7db8 sbom-ref-lmsysorg_sglang_v0.5.14.36ef1f53eff6.cdx.json
```

The tag run makes the SBOM again, so the sha256 on the release differs.

## v0.5.1

2026-12-19. The first patch release after v0.5.0, still on upstream Kubeflow Community Distribution `26.10.0`. It adds an opt-in JWT check at `cluster-local-gateway`, opt-in dashboard menu links, ArgoCD Info rows on every Application and Artifact Hub metadata. Nothing changes until you opt in, apart from the Info rows and the chart version. Read [Upgrade: v0.5.0 to v0.5.1](docs/upgrade.md#v050-to-v051) before you upgrade. #242, #322 and #328 merged after the v0.5.0 release commit and are already in the `v0.5.0` tag. The v0.5.0 notes don't name them, so they are listed here.

What ran on this tree:

- **Release e2e matrix**, 23 scopes, in CI on the release PR #343 at 0c03d22 ([run 50481211817](https://github.com/abhishekpcnair/keelson/actions/runs/50481211817)): profiles, tls, external MySQL, the upgrade from v0.5.0, knative, kserve, the new `kserve-jwt`, katib, Katib on external MySQL, trainer, mlflow, hub, Hub on external PostgreSQL and lite, by `helm install` and through the root Application where the matrix has both. Every job passed on its first attempt. In both `kserve-jwt` jobs, upstream `kserve_test.sh` passed tests 1 to 7 with no re-run. In both `mlflow` jobs, checks 7 to 10 printed `ok`. In `kserve:helm`, the domain check printed `kserve-domain: OK`.
- **The `release` workflow's chart dry run** passed on 0c03d22 ([run 50481202290](https://github.com/abhishekpcnair/keelson/actions/runs/50481202290)), and `ci` passed on the same commit ([run 50481201940](https://github.com/abhishekpcnair/keelson/actions/runs/50481201940)).

SBOM: the `sbom` dry run passed on 0c03d22 in 33 minutes ([run 50481210462](https://github.com/abhishekpcnair/keelson/actions/runs/50481210462), job `sbom-dry-run`). The first pass attested 107 SBOMs in full and 1 by reference (`attested=107 referenced=1`). The second pass attested none: `sbom: attested=0 referenced=0 skipped=108 failed=0 not-tried=0`. The dry run uses a throwaway key and does not write to the public transparency log.

### Features

- opt-in JWT check at `cluster-local-gateway` with upstream's `m2m-auth` overlay (`auth.clusterLocalGateway.requireJwt`): in-cluster callers with no valid service-account JWT get `403` (#172)
- opt-in dashboard menu links that open in a new tab (`dashboard.externalLinks`), and hiding the menu entries of modules that are off (`dashboard.hideDisabledModules`) (#216)
- ArgoCD shows Docs, Troubleshooting and Stability rows on each Keelson Application (`spec.info`), linked at the installed release (#214)
- the chart carries Artifact Hub metadata (licence, category, links, icon, prerelease flag and a changelog from `CHANGELOG.md`), and the release workflow can push `artifacthub-repo.yml` once the repository is registered (#204)
- the upgrade test checks that a pipeline run and a workspace made before the upgrade are still there after it, with the same state and volume (#236)
- `tests/e2e/prune_protection.sh` checks that ArgoCD keeps a CRD and a PVC that leave a module source, with codes KSN-011 and KSN-012; CI runs it on pull requests (#166)
- the `tag-release` workflow tags a merged release commit once its CI passes and starts the release on the tag, so releases no longer wait for a hand-pushed tag (#328)

### Fixes

- the weekly upstream-watch image check fetches the third-party Helm charts first, so it runs again (#322)

### Upstream

- ArgoCD v3.6.4 for `make kind-up` and the CI `argocd` CLI (#321)
- MLflow chart 3.18.1 (#327)
- Keelson still pins Kubeflow Community Distribution `26.10.0`.

### Docs

- the factory names GitHub's default `good first issue` label; the duplicate `good-first-issue` label is deleted (#242)
- ADR 0011 says why CRDs are kept today: ArgoCD never tracks CRDs, so `Prune=false` is a guard for later ArgoCD versions; `docs/argocd.md` and `docs/upgrade.md` no longer say an orphaned CRD makes its Application OutOfSync (#334)

### Not yet verified

These rows of the [verification ledger](docs/verification.md) are not `verified`. Each needs a run before its docs drop the note.

- Profile viewers, `profiles[].viewers` (#9): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The quickstart install with a git source (#143): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make kind-up` diagnostics when a rollout fails (#145), and the stop on low inotify limits (#182): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The local pull-through image cache for Kind, dev only (#251): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- KServe Standard mode (#157): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Hub on external PostgreSQL through the root Application, and its TLS modes `require` and `verify-full` (#169): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Module page notes that no smoke test covers (#157, #159, #161, #173): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- The move from deployKF (#160, #171): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- `helm upgrade`, the snapshot upload when the upgrade test fails, and the upgrade on AKS (#187, #191): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Uninstall (#187): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Backup and restore (#189): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- The `KSN` error codes of `make kind-up`, `make e2e` and `make status` (#212, #213): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Prune protection for CRDs, PVCs and the kept Model Registry PVC (#166), and for upstream Namespaces (#289): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The Dex login gates (#265 part 2): cause documented upstream, not reproduced: [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ART explainer tag of an InferenceService made before the upgrade (#223): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The KServe controller restart after a plain `helm install` (#265 part 2b): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- Route `Ready`, path routing and host-based URLs on `domain` (#164): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The upstream bump drill, step 7 (#209): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch from bundled Katib MySQL (#167): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The memory figure of the Kind lite profile (#205): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch to the renamed upstream repo (#201): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ArgoCD UI look at the `spec.info` rows (#214): [Kind (v0.5.1 scope)](docs/verification.md#kind-v051-scope)
- The dashboard menu look: hidden entries and an external link in a new tab (#216): [Kind (v0.5.1 scope)](docs/verification.md#kind-v051-scope)
- The `sbom` job's attestations on a tag, checked with `cosign verify-attestation` (#278): [Release workflow](docs/verification.md#release-workflow)

The AKS, Scheduled workflows and After a tag tables are exempt; they run after a release. The JWT check on `platform: generic` (#172) is in the AKS table, and the Artifact Hub metadata in the published chart (#204) is first checked on this tag.

### Known issues

- A member of a profile group gets `403` on Workspaces through the gateway (#260). [Ledger](docs/verification.md#kind-v01-scope).
- The external object store `weed` proof gate failed, so remote sync for Pipelines artifacts is deferred with no target release (#38, ADR 0007). [Ledger](docs/verification.md#kind-v02-and-v03-modules).
- KServe after a plain `helm install`: InferenceServices may not start until the KServe controller restarts (#265). See [v0.5.0](#v050).
- With `auth.clusterLocalGateway.requireJwt`, a request with a token gets `404` from `cluster-local-gateway` in the e2e runs (no route on that port, #262), so the runs show that a request with no token is denied, not that namespace isolation works (#172).

### Known limits

- `v0.2.0`, `v0.3.0` and `v0.4.0` have no SBOM archive and only partial SBOM attestations. This will not be fixed (#275). Use `v0.4.1` or later. [Ledger](docs/verification.md#release-workflow).
- An SBOM over 16 MiB gets a signed reference, not a full attestation (#278). The dry run on 0c03d22 had one, the same image as in `v0.5.0`:

```
REFERENCE: kserve/lmsysorg_sglang_v0.5.14.cdx.json 23466818 sha256:5e49393add4ed6a518052f429b2e92cd1f30a9c6872d628700e9e8b116b4a3c4 sbom-ref-lmsysorg_sglang_v0.5.14.5e49393add4e.cdx.json
```

The tag run makes the SBOM again, so the sha256 on the release differs.

## v0.5.0

2026-12-08. Production add-ons for upstream Kubeflow Community Distribution `26.10.0`: external databases for Katib and the Hub, prune protection, a Kind lite profile, an opt-in MLflow link from Pipelines, and SLSA Build L3 provenance. Read the behaviour changes in [Upgrade: v0.4.2 to v0.5.0](docs/upgrade.md#v042-to-v050) before you upgrade.

What ran on this tree:

- **Release e2e matrix**, 21 scopes, in CI on the release PR #296 at d2b01e8 ([run 47984778331](https://github.com/abhishekpcnair/keelson/actions/runs/47984778331)): profiles, tls, external MySQL, the upgrade from v0.4.2, knative, kserve, katib, Katib on external MySQL, trainer, mlflow, hub, Hub on external PostgreSQL and lite, by `helm install` and through the root Application where the matrix has both. Every job passed on its first attempt, so the `kserve:helm` re-run below was not used.
- **The same matrix on 44e4247**, after #323 merged: all 21 scopes passed on their first attempt ([run 47996251966](https://github.com/abhishekpcnair/keelson/actions/runs/47996251966)). In `kserve:helm`, the new KServe watch check printed `ok` (no `won't watch` line, no restart).
- **Merges after d2b01e8.** #323 (#265 part 2b) changes `tests/e2e`, its fixture and unit test, `changes/265.md`, `docs/modules/kserve.md` and `docs/verification.md`. #324 changes one unit test, `tests/e2e/test_dex_login.sh` (#265). Neither changes a chart file, module or golden output, and neither adds an image. Its own proof: 10 `kserve:helm` and 2 `kserve:root-app` runs on 71f1d75, all green ([ruling](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7506927475)).
- **The `demo` CI job** and the release workflow's chart dry run passed on d2b01e8 ([run 47984778270](https://github.com/abhishekpcnair/keelson/actions/runs/47984778270), [run 47984778401](https://github.com/abhishekpcnair/keelson/actions/runs/47984778401)).

SBOM: the `sbom` dry run passed on d2b01e8 in 40 minutes ([run 47984791387](https://github.com/abhishekpcnair/keelson/actions/runs/47984791387), job `sbom-dry-run`). The first pass attested 107 SBOMs in full and 1 by reference (`attested=107 referenced=1`). The second pass attested none: `sbom: attested=0 referenced=0 skipped=108 failed=0 not-tried=0`. #323 added no images, so the image list of this tree is the one that run scanned. The dry run uses a throwaway key and does not write to the public transparency log. The `sbom` job passed on the `v0.4.2` tag ([run 47841327749](https://github.com/abhishekpcnair/keelson/actions/runs/47841327749)), the first green tag run.

### Features

- `domain` also sets Knative's `config-domain` and KServe's `ingressDomain` (#164). Path-based InferenceService URLs on the Keelson domain are not yet verified end to end.
- ArgoCD no longer prunes CRDs and PVCs that Keelson modules deploy (`argocd.pruneProtection`), a behaviour change (#166)
- Katib can use the external MySQL server (`database.external.katib`, credentials from a `secretRef`) (#167)
- Hub modules can use your own PostgreSQL server, with credentials from a `secretRef` (`hub.modelRegistry.database`, `hub.modelCatalog.database`) (#169)
- the Model Registry keeps its database PVC `metadata-postgres` when `hub.modelRegistry.profile` changes or its Application is deleted (#170)
- Kind lite profile without Pipelines for smaller machines: a golden scenario, the e2e scope `MODULES=lite` and a quickstart section (#205)
- the ArgoCD Application health check names the child Application and its sync phase in its message. Re-apply `hack/argocd/argocd-cm-health.yaml` (#214)
- opt-in link from Kubeflow Pipelines runs to the profile's MLflow server, `profiles[].mlflow.trackPipelines` (experimental); a linked profile adds an Istio Sidecar for `ml-pipeline` in `kubeflow`, scoped to that profile's MLflow host (#220)
- `make verify` checks that the last release's golden values still render with the current chart (#240)
- releases from 0.5.0 add SLSA provenance for the chart archive and OCI digest, made by `slsa-github-generator` in isolated jobs (Build L3, not yet verified on a tagged release); the README shows the `slsa-verifier` commands (#243)
- `make kind-up KIND_CACHE=1` keeps pulled images in a local pull-through cache that survives `make kind-down`, for development only; `make kind-cache-down` deletes it (#251)
- `make status` lists Deployments whose pods run without the Istio sidecar, with code KSN-010 and the restart command (#277)
- ArgoCD no longer prunes the Namespaces that upstream ships in Keelson modules (`argocd.pruneProtection.namespaces`), a behaviour change (#289)

### Fixes

- the Model Registry REST API admits only users with access to its profile namespace; other signed-in users get `403`. This is a behaviour change: add a user as a contributor, or to one of the profile's groups, if they need access (#173)
- the release image list and SBOMs cover the KServe images named only in config: `storage-initializer`, `agent`, `router` and the pinned ART explainer default (#180)
- accept `github.com/kubeflow/community-distribution`, the renamed `kubeflow/manifests`, as `upstream.manifestsRepo` (#201)
- the release image list and SBOMs cover images that Knative, Katib, Pipelines and cert-manager name only in config, env or args (#222)
- KServe's ART explainer defaults to `kserve/art-explainer:v0.21.0` instead of the moving `latest` tag (#223)
- e2e only (#265): the Dex login waits for the Dex rollout and for the gateway's config to hold a Dex key id (upstream's JWKS start-up window), runs once, and prints a diagnostics group on a `401` on the last hop after the login POST; kserve failures save the KServe and Knative controller logs; the kserve smoke test checks that the KServe controller watches Knative Services, restarts it once after a plain `helm install`, and prints an InferenceService diagnostics group on failure. The chart does not change; see Known issues
- hack tools retry a kustomize build when a remote upstream resource fetch fails (#272)

### Upstream

- No upstream bump. Keelson still pins Kubeflow Community Distribution `26.10.0`.

### Docs

- ADR 0007 records the failed remote-sync gate; remote sync is deferred with no target release (#38)
- AKS guide: Pipelines artifacts stay in the bundled SeaweedFS until #38; how to back them up (#42)
- upstream bump drill: time per `/upstream-bump` step and what broke across one upstream release (#209)
- ADR 0010 sets when a module moves to an upstream Kubeflow Helm chart; no module moves before v1.0 (#217)
- the README shows how to verify the image-list attestation (#229)
- the `/implement`, `/review` and `/release` commands and the reviewer follow the integration-branch workflow: issue branches are pushed without a PR, findings go on the issue, and only the milestone PR reaches `main` (#238)
- design doc section 16 points at `docs/roadmap.md` and the release timeline in #273 (#239)
- name the maintainer by GitHub handle in the development-factory Roles table (#241)
- e2e image size report and `hack/image_sizes.py` (`make image-sizes`), to decide which Kubeflow images CI could cache (#252)
- the Kind quickstart lists the opt-in modules that shipped, with links, and only what is still missing (#274)

### Not yet verified

These rows of the [verification ledger](docs/verification.md) are not `verified`. Each needs a run before its docs drop the note.

- Profile viewers, `profiles[].viewers` (#9): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The quickstart install with a git source (#143): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make kind-up` diagnostics when a rollout fails (#145), and the stop on low inotify limits (#182): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The local pull-through image cache for Kind, dev only (#251): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- KServe Standard mode (#157): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Hub on external PostgreSQL through the root Application on this tree, and its TLS modes `require` and `verify-full` (#169): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Module page notes that no smoke test covers (#157, #159, #161, #173): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- The move from deployKF (#160, #171): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- `helm upgrade`, the snapshot upload when the upgrade test fails, and the upgrade on AKS (#187, #191): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Uninstall (#187): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Backup and restore (#189): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- The `KSN` error codes of `make kind-up`, `make e2e` and `make status` (#212, #213): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Prune protection for CRDs, PVCs and the kept Model Registry PVC (#166), and for upstream Namespaces (#289): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The Dex login gates (#265 part 2): cause documented upstream, not reproduced: [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The ART explainer tag of an InferenceService made before the upgrade (#223): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The KServe controller restart after a plain `helm install` (#265 part 2b): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- Route `Ready`, path routing and host-based URLs on `domain` (#164): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The upstream bump drill, step 7 (#209): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch from bundled Katib MySQL (#167): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The memory figure of the Kind lite profile (#205): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The switch to the renamed upstream repo (#201): [Kind (v0.5 scope)](docs/verification.md#kind-v05-scope)
- The `sbom` job's attestations on a tag, checked with `cosign verify-attestation` (#278): [Release workflow](docs/verification.md#release-workflow)

The AKS, Scheduled workflows and After a tag tables are exempt; they run after a release. The SLSA Build L3 provenance (#243) and the image-list attestation (#229) are first checked on this tag.

### Known issues

**KServe after a plain `helm install`: InferenceServices may not start until the KServe controller restarts (#265).** The KServe controller (v0.21.0) looks for Knative's Service CRD once, when it starts. A plain `helm install` does not order the modules, so the controller can start first. It then rejects every Serverless InferenceService until its process restarts. The InferenceService stays `Unknown`, has no Knative Service, and should show a `ServerlessModeRejected` event. Fix: `kubectl -n kserve rollout restart deployment/kserve-controller-manager`. A root Application installs in sync-wave order and avoids this. A root Application without the `Application` health check may be exposed; that is not tested. The chart does not fix this.

How sure we are: the cause is read from the KServe source, and it fits the failed CI runs (4 of about 18 helm-mode runs on 2026-12-07; none in root-app mode). It is not reproduced. The e2e test now checks for it and restarts the controller in helm mode, but 12 runs on 2026-12-08 did not hit it, so neither the event nor the fix has been seen on a cluster yet.

Release matrix exception for this release only (#265 rulings [7498962718](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7498962718) and [7506927475](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7506927475), owner approval [7505229733](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7505229733)): if the `release kserve:helm` job fails with exactly `RuntimeError: Timeout to start the InferenceService isvc-sklearn`, that job may be re-run once. The ledger then names both job ids, the failed one and the green one. A second failure stops the release. The release checklist does not change, and the exception ends with v0.5.0 or when #265 part 2b closes. The matrix runs above did not use it.

- A member of a profile group gets `403` on Workspaces through the gateway (#260). [Ledger](docs/verification.md#kind-v01-scope).
- The external object store `weed` proof gate failed, so remote sync for Pipelines artifacts is deferred with no target release (#38, ADR 0007). [Ledger](docs/verification.md#kind-v02-and-v03-modules).

### Known limits

- `v0.2.0`, `v0.3.0` and `v0.4.0` have no SBOM archive and only partial SBOM attestations. This will not be fixed (#275). Use `v0.4.1` or later. [Ledger](docs/verification.md#release-workflow).
- An SBOM over 16 MiB gets a signed reference, not a full attestation (#278). The dry run on d2b01e8 had one:

```
REFERENCE: kserve/lmsysorg_sglang_v0.5.14.cdx.json 23466818 sha256:f488ac9f0da361ffac504a044dc5d9a96df3df69cec939214a343e415dde9aa0 sbom-ref-lmsysorg_sglang_v0.5.14.f488ac9f0da3.cdx.json
```

The tag run makes the SBOM again, so the sha256 on the release differs. The name is the same as in `v0.4.2`.

### Not in this release

- Artifact Hub listing (#204) and dashboard links for disabled modules (#216) did not merge before the cut.

## v0.4.2

The launch release. The chart is the same as in v0.4.1: no key, default, template or Application changed. No values changes: for every golden scenario, the only change is the chart version.

What ran on this tree:

- **Release e2e matrix**, 5 scopes, in CI on aad649e ([run 46830501768](https://github.com/abhishekpcnair/keelson/actions/runs/46830501768)): tls, profiles by `helm install` and through the root Application, external MySQL, and the upgrade from v0.4.1. All passed. The release workflow's chart dry run passed on the same commit ([run 46830501774](https://github.com/abhishekpcnair/keelson/actions/runs/46830501774)).
- **knative and kserve through the root Application**, in CI on aad649e ([run 46845365844](https://github.com/abhishekpcnair/keelson/actions/runs/46845365844)). Both passed.
- **The `demo` CI job** on aad649e ([run 46830501714](https://github.com/abhishekpcnair/keelson/actions/runs/46830501714)): `make demo` ends with its banner, the Workspace is `Running`, the gateway answers, a second `make demo` passes, and `make demo-stop` passes.
- **Laptop runs (Kind on WSL) on this branch**, each on a fresh cluster with the Workspace image pre-pulled, by `helm install`: katib on 3f29e9f, with the Katib trial images also pre-pulled ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7333802179); the first try on 576ecfc timed out while a 3 GB trial image pulled, [#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7331122596)); trainer on 576ecfc ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7331669225)); kserve on 576ecfc ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7332381501)) and on aad649e ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7338596813)); mlflow on 3f29e9f ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7332985390)). kserve through the root Application on aad649e failed once at the 45-minute timeout, with `kserve` and `kserve-ui` not yet created ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7340033622)). A second run on the same commit passed, with `kserve` about 12 minutes late ([#265](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7342066491), see Known issues). `make doctor` and `make demo` from a fresh clone on bac975b took 27m53s to a finished pipeline run ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7324160918)).

The other module scopes (katib, trainer, mlflow and hub in both install modes, knative and kserve by `helm install`) did not run in CI on this tree. That is accepted because the chart is the same as in v0.4.1. Apart from its version, it is also the chart on which every module scope passed in the full v0.4.0 release matrix (17 scopes, [run 46709178801](https://github.com/abhishekpcnair/keelson/actions/runs/46709178801) on 3b87fc4). The laptop runs above cover katib, trainer, kserve and mlflow on this branch.

SBOM: the SBOM of `lmsysorg/sglang:v0.5.14` is over 16 MiB (23,466,818 bytes). It gets a signed reference attestation (its sha256 and its download URL), not a full attestation (#278). The sbom dry run passed on `213878a` ([run 47822992540](https://github.com/abhishekpcnair/keelson/actions/runs/47822992540), 33 min): the first pass attested 84 SBOMs in full and 1 by reference, and a second pass attested none (`attested=0 referenced=0 skipped=85`). The dry run uses a throwaway key and does not write to the public transparency log, so this tag is the first real run. Not yet verified end to end: the reference attestation and the cosign retry against the real Rekor. The `sbom` job failed on `v0.2.0`, `v0.3.0`, `v0.4.0` and `v0.4.1`. See the [verification ledger](docs/verification.md) for the result on this tag.

```
REFERENCE: kserve/lmsysorg_sglang_v0.5.14.cdx.json 23466818 sha256:20914cee012b5000b20f673fa9c4ecf4ce09e5f704048f795e7fd67d6b7d7585 sbom-ref-lmsysorg_sglang_v0.5.14.20914cee012b.cdx.json
```

### Features

- `make doctor` checks the prerequisites for Kind (tools, Docker memory, disk, port 8080, inotify, WSL) and prints a fix for each problem; `make kind-up` runs it first (#195)
- `make demo` goes from a clone to a Kind cluster with a kept notebook and a finished pipeline run, and `make demo-stop` stops its port-forward (#196)

### Fixes

- kind-up names error code KSN-002 when an image pull runs out of tries, and KSN-002 now names the rate limit that #145's diagnostics found (#145)
- CI pins every action by commit SHA, grants write scopes per job only, and runs OpenSSF Scorecard (#197)
- `make e2e KEEP=1` forwards the port the gateway serves and prints a URL that works when `domain` is set (#244)
- The e2e workflow installs kind and kubectl with retries and pinned checksums instead of helm/kind-action (#259). The `demo` workflow still uses helm/kind-action.
- kserve e2e prints the gateway access log, a fresh host-route reply and the route objects when upstream test 2b races (#265)
- the weekly image check reports an image whose registry still answers HTTP 429 after retries as not checked, not as missing (#269)
- tests/e2e/trainer.sh points to upstream-bump step 5e (the Trainer pin check), not 5d (#270)
- an SBOM over 16 MiB gets a signed reference attestation in place of a full one, so the release sbom job can pass (#278)

### Docs

- the README states the real release status, what you get with its test state, and a try-it block for Kind (#193)
- `docs/verification.md` lists what e2e has proven; `make verify` fails when a "not yet verified" note has no ledger row, and a stable tag needs a green e2e release matrix, `verified` ledger rows for what the matrix covers, and release notes that list every other row that is not `verified`; a module with no green matrix scope ships as `-beta.N` (#194)
- the Kind quickstart leads with `make doctor` and `make demo`, keeps one manual install path under "What `make demo` does", and `make print-tag` prints the pinned upstream tag (#198)
- publish docs/ as a mkdocs-material site on GitHub Pages, with a strict build in CI and pinned, hashed requirements (#199)
- add "Choosing a Kubeflow installer", a dated and sourced comparison page with when not to pick Keelson (#200)
- add GOVERNANCE.md, MAINTAINERS.md and "How Keelson is built" (AI agents draft, a human maintainer signs off the release merge and tag), a "first PR in 30 minutes" path in CONTRIBUTING, and a human sign-off step in the release checklist (#202)

### Not yet verified

These rows of the [verification ledger](docs/verification.md) are not `verified`. Each needs a run before its docs drop the note.

- Profile viewers, `profiles[].viewers` (#9): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- The quickstart install with a git source (#143): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make kind-up` diagnostics when a rollout fails (#145), and the stop on low inotify limits (#182): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195): [Kind (v0.1 scope)](docs/verification.md#kind-v01-scope)
- KServe Standard mode (#157): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- Module page notes that no smoke test covers (#157, #159, #161, #173): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- The move from deployKF (#160, #171): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- The external object store `weed` gate (#38): [Kind (v0.2 and v0.3 modules)](docs/verification.md#kind-v02-and-v03-modules)
- `helm upgrade`, the snapshot upload when the upgrade test fails, and the upgrade on AKS (#187, #191): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Uninstall (#187): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- Backup and restore (#189): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)
- The `KSN` error codes of `make kind-up`, `make e2e` and `make status` (#212, #213): [Kind (v0.4 scope)](docs/verification.md#kind-v04-scope)

### Known issues

- A member of a profile group gets `403` on Workspaces through the gateway (#260). [Ledger](docs/verification.md#kind-v01-scope).
- The `sbom` job has no green run on a tag (#278). [Ledger](docs/verification.md#release-workflow).
- `v0.2.0`, `v0.3.0` and `v0.4.0` have no `sbom.tar.gz`, because their `sbom` jobs failed (`v0.4.0`: [run 46761926365](https://github.com/abhishekpcnair/keelson/actions/runs/46761926365)) (#275). [Ledger](docs/verification.md#release-workflow).
- `make` targets in the hack tools that build the trainer module can fail when the remote JobSet manifest fetch fails. A rerun usually passes (#272).
- On a slower machine with the root-app install, kserve and kserve-ui can appear 10 to 15 minutes after the other Applications. knative-serving's sync needs retries, and the #163 health check keeps the root waiting. It finishes healthy (#265 comments [7341842970](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7341842970), [7342066491](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7342066491)). In one laptop run on aad649e they were not created within the 45-minute e2e timeout ([#249](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7340033622)).

### Moved to v0.5.0

- Artifact Hub listing (#204). It changes `Chart.yaml`, which fits a minor release better.

## v0.4.1

The release e2e matrix (tls, profiles in both install modes, external MySQL, upgrade) passed in CI on 5b24550 before this release commit. A local Kind run is in progress and is not yet a result. SBOM archives: v0.2.0 and v0.3.0 have no `sbom.tar.gz`, because their sbom jobs failed at a Rekor 502. The v0.4.0 sbom job was still running when this commit was made, and its archive is not attached yet. The cosign retry (#278) is new in this release, so it does not help those tags; their archives stay missing until their sbom jobs are re-run (#275). No values changes: for every golden scenario, the only change is the chart version.

### Features

- `make status` prints a read-only summary of the Keelson Applications by sync wave, with a KSN error code for each known problem (not yet verified end to end) (#213)

### Fixes

- kind-up and the upgrade test pre-pull the test Workspace image, and workspaces.sh waits while the Workspace pod starts (#276)
- the release sbom job retries Rekor and Fulcio errors, attaches the SBOM archive first, and skips SBOMs already attested on a re-run (#278)

### Upstream

- `make kind-up` and CI use ArgoCD v3.6.3 (7 security advisories); other kind-up and CI tool pins are already the newest stable releases (#181)

### Docs

- ADOPTERS.md and an "I installed Keelson" issue template; the Community-verified ledger table follows in #279 (#210)

### Known issues

- `make` targets in the hack tools that build the trainer module can fail when the remote JobSet manifest fetch fails. A rerun usually passes (#272).

## v0.4.0

The release e2e matrix passes on Kind in CI, including the new upgrade test from v0.2.0 (#191). Every scope passed on 7a7743a except the upgrade test, which passed on 287fa62 after its fix. On a local Kind run, the upgrade test, `core` by `helm install` and `profiles` through the root Application also passed (with the Workspace image pre-pulled, #276), and the uninstall guide was walked through and fixed. AKS is a post-release check. MAINTENANCE.md (#218): response targets confirmed by the owner.

### Features

- `make verify` fails on a removed values key, a narrowed type or enum, or a changed default since the last release, unless `docs/deprecations.md` names the key (#186)
- module files declare a stability level (experimental or ga), shown in the values reference and module docs (#190)
- an e2e upgrade test, `make e2e-upgrade` and the `upgrade:root-app` release-matrix scope, installs the last release tag, upgrades with the same values file, and fails on a lost CRD, PVC or Profile, or an Application removed without an upgrade note (#191)
- the release workflow attests SLSA v1 build provenance (Build L2) for the chart archive and the OCI chart digest with `actions/attest-build-provenance`, and the README shows the `gh attestation verify` commands (#203)
- the weekly upstream-watch run checks that every pinned image, Kind-only ones included, still resolves (digest-pinned ones by digest), and opens, comments on and closes one issue (#211)
- error codes (KSN-001 to KSN-004) for `make kind-up` and the `make e2e` wait, documented in docs/troubleshooting/codes.md and checked by `make verify` (#212)

### Docs

- docs/upgrade.md and docs/uninstall.md: how to upgrade, notes per release, and a safe uninstall order (not yet verified end to end) (#187)
- the development factory describes parallel work (issue branches, integration branches, fast lane, WIP cap) in place of the one-PR-in-flight rule (#188)
- backup and restore guide for the Pipelines database and artifacts, profiles and Workspace PVCs (#189)
- ArgoCD single sign-on recipe that points ArgoCD at the same identity provider as Dex, with an RBAC group example (#215)
- `MAINTENANCE.md` gives a dated status line, response targets confirmed by the owner, how a release is cut, a 3-month end-of-life notice and a hand-off plan; linked from the README and `SECURITY.md` (#218)
- client tools in a Workspace, with pinned versions of the KFP SDK, Kale and the Kubeflow SDK for 26.10.0 (#219)
- profiles groups note says the kubeflow-groups header arrives base64-encoded, not lost (#260)

### Known issues

- `make` targets in the hack tools that build the trainer module can fail when the remote JobSet manifest fetch fails. A rerun usually passes; a fix is in progress (#272).

## v0.3.0

The `mlflow` and `hub` scopes pass the release e2e matrix on Kind, both by `helm install` and through the root Application, in CI and on a local Kind run. AKS is a post-release check.

### Features

- an MLflow tracking server per profile with `profiles[].mlflow.enabled`, from the MLflow project's chart 3.18.0 (ADR 0005, ADR 0009), served at `/mlflow/<profile>/` through `kubeflow-gateway`. (#161)
- opt-in Hub modules: `model-catalog` in kubeflow, and one `model-registry` instance in the profile named by `hub.modelRegistry.profile` (#162)

### Known limits

- Model Registry: any signed-in user can read and write models through `/api/model_registry/`, because upstream's AuthorizationPolicy admits all gateway traffic. Only the UI checks namespace access (#173). Do not treat Hub as ready for shared clusters until #173 is decided.
- MLflow: every profile member can read, write and delete; there is no read-only viewer role yet. The default SQLite backend and PVC are not for production.

## v0.2.0

Add-on modules are opt-in (ADR 0008): an upgrade from v0.1 adds no Applications. The add-on modules (knative, kserve, katib, trainer) pass the release e2e matrix on Kind, both by `helm install` and through the root Application, in CI; knative and kserve also passed on a local Kind run. AKS is a post-release check.

### Features

- tls.acme.dns01.azureDNS.workloadIdentity lets cert-manager log in to Azure DNS with Azure Workload Identity (#150)
- opt-in knative-serving and cluster-local-gateway modules for KServe, and ADR 0008: add-on modules are opt-in (#156)
- opt-in kserve and kserve-ui modules for model serving on Knative (#157)
- opt-in katib module (Katib v0.19.0 from katib-with-kubeflow, bundled MySQL) (#158)
- opt-in trainer module (Kubeflow Trainer v2.4.0 with bundled JobSet v0.13.0 from applications/trainer/overlays, in kubeflow-system) (#159)
- `hack/deploykf-convert` converts the domain and an external Pipelines MySQL from deployKF values into Keelson values, and lists what it can't convert. Guide: docs/guides/from-deploykf.md (#160)
- `hack/deploykf-convert` converts deployKF Dex connectors (oidc, microsoft, github) and profiles into Keelson values. Profiles need `--owner` (#171)

### Fixes

- the release image list and SBOMs cover the opt-in add-on modules (`hack/release-values.yaml`) (#165)
- the kserve smoke test accepts only the 404 that upstream test 5 gets on base, and re-runs once on the test 2b policy race (#262)
- the release sbom job frees runner disk, gives each scan its own temp dir, and prints syft's stderr tail and the free disk when a scan fails (#266)

### Docs

- Pipelines external MySQL over TLS is a documented limit: ML Metadata 1.14.0 cannot check the server host name (#146)

### Known limits

- Pipelines external MySQL cannot use TLS: ML Metadata 1.14.0 cannot check the server host name. This is a documented limit, not a feature, and waits for upstream (#146).
- Remote sync of the bundled object store (ADR 0007) is not in this release. Its proof gate has not run (#38).
- The cluster-local gateway does not check JWTs (upstream `base`), so KServe predictors with an allow policy are reachable in-cluster without a token (#172).
- The kserve smoke test does not exercise upstream's KServe tests 5 to 7. On `base`, test 5 reaches a gateway port with no routes and gets 404, and the script stops there (#262). It does not show path-based routing to work: test 2a with a token gets 404, which upstream accepts (#263).
- The SBOM does not cover `kserve/kserve-kernelcachenode-agent:v0.21.0`. Upstream does not publish it, and its DaemonSet runs no pods. `images.json` lists it under `unpublished` (#179).

## v0.1.0

### Features

- `tls.issuer: selfsigned` and `tls.issuer: letsencrypt` issue a cert-manager `Certificate` for `domain` in a new `keelson-tls` component Application (wave -55, just before the Gateway): self-signed by upstream's issuer, or from Let's Encrypt (staging by default) with a DNS-01 Azure DNS solver. The Gateway serves it with an HTTP to HTTPS redirect and secure cookies. (#23)
- `database.mode: external` points Kubeflow Pipelines at your MySQL server, with credentials from a Secret in `kubeflow`, and removes bundled MySQL. `make kustomize-check` fails if any upstream consumer still reads `mysql-secret`. (#39)
- Dex `github` connectors support GitHub Enterprise Server: `enterprise.hostName`, and an optional CA from a Secret (`enterprise.rootCASecretRef`), mounted into Dex. Rendering is tested; a `github` connector login is not yet verified end to end (the `oidc` connector login is). (#46)

### Fixes

- the release workflow logs cosign in to ghcr.io before signing; the `v0.1.0-alpha.1` run pushed the chart but could not sign it (#224)
- `make kind-up` stops when the inotify limits are below upstream's values, instead of warning; below them istio-cni-node crash-loops on Kind (#182)
- the values schema rejects the top-level `policy` key: Keelson does not install Kyverno through v0.3 (ADR 0006). Remove `policy:` from your values.yaml before upgrading. (#114)
- the schema rejects `dex-passwords` (upstream's Dex Secret in `auth`) for `auth.oidcClient.secretRef.name` and `auth.cookie.secretRef.name`. (#120)
- the release SBOMs cover every module and WorkspaceKind on `platform: generic` (`hack/release-values.yaml`). Each image is scanned by its linux/amd64 digest, and `images.json` is now `{"modules", "digests"}`; alpha.1 consumers read a flat `{module: [images]}` map. Digest lookups retry on rate limits and registry errors. The `sbom` job gets 120 minutes, 6 parallel scans and an upload with `--clobber`. (#141)
- the Kind quickstart installs through a root Application, so sync waves order the install and Pipelines pods get the Istio sidecar; plain Helm stays as an alternative. (#143)
- when a rollout fails, `make kind-up` prints and saves `describe` output and recent events to `.cache/e2e/diagnostics/kind-up/`, so CI uploads them. (#145)
- the nightly e2e run is opt-in: it runs only when the repository variable `NIGHTLY_E2E` is `true`. Push, PR and manual runs are unchanged. (#147)
- the schema rejects `dex-oidc-client` and `dex-passwords` as Dex connector `secretRef.name` and `enterprise.rootCASecretRef.name`: those are upstream Secrets in `auth`. (#148)
- the `Application` health check reports Progressing while a child's sync operation is still running, so sync waves wait for it. Re-apply `hack/argocd/argocd-cm-health.yaml`. (#163)
- the e2e workflow runs a release matrix, one runner per module and install mode, from a manual run with a `scopes` input or from the `e2e-release` PR label; the release checklist uses it as the e2e gate, and AKS becomes a post-release check (#183)
- every tool download in CI and `make kind-up` retries on transient errors, and the kubeconform download is now checked against a pinned sha256 (#208)
- e2e scripts register every cleanup with `on_exit`, so a failure after `port_forward_gateway` still collects diagnostics and restores the release; the `groups.sh` sidecar check and the Pipelines doc's sidecar check accept a native `istio-proxy` sidecar (an init container) (#226)
- `make kind-up` pre-pulls the ArgoCD images inside each Kind node with retries, so a registry rate limit (429) no longer fails the install; it also sets ArgoCD's `imagePullPolicy` to `IfNotPresent` on the Kind cluster, so an existing cluster restarts ArgoCD once on the next `make kind-up` (#228)
- e2e smoke tests reach a Gateway that serves only `domain` at http(s)://<domain> through the port-forward, so the tls scope no longer gets 403 from http://localhost. Upstream's tests hard-code http://localhost:8080, so in the tls scope they are skipped and a smaller API authorization check runs instead: no pipeline runs under TLS. The `core` scope still runs upstream's tests (#230)
- the e2e external MySQL check connects over TCP (upstream's hardened MySQL container has no Unix socket), waits for mysqld, runs before the smoke tests, and keeps the MySQL pod evidence in the job log and diagnostics (#234)
- the `groups.sh` login helper starts at `/oauth2/start`, so the test reaches Dex instead of stopping at the Kubeflow front page (#253)
- the workspaces e2e test keeps the upstream API trace (no longer truncated by curl), waits for the `workspaces-backend` rollout, retries only an Envoy 503 (with a warning when a retry was needed) and prints the `kubeflow-workspaces` pods and events on failure (#235)
- CI keeps the bytes of the three ArgoCD images between `kind` job runs on `main` with `actions/cache` and imports them into each Kind node, checked by digest; a miss or a bad entry falls back to the pull with retries, and the release matrix stays cold. Restoring a saved cache across runs is not yet verified (#250)
- with Dex connectors, the Dex issuer is the public `<domain URL>/dex`, so it matches the connector `redirectURI` and connector logins no longer fail with HTTP 500; the gateway `dex-jwt` rule, oauth2-proxy and profile group access expect the same issuer. Turning connectors on or off changes the issuer, so users log in again (#257)

### Docs

- docs/argocd.md explains why there is no Profile health check. (#33)
- `docs/argocd.md` names the first release `v0.1.0-alpha.1` and says `platform: kind` is for Kind only. (#140)
- Keelson has a logo: `docs/assets/logo.svg` and light and dark wordmarks, shown in the README. (#149)

### Known issues

- `profiles[].groups` (#66) is experimental. The groups grant Kubernetes RBAC and workload network access, but not Workspaces access through the gateway: Envoy passes the groups claim on in the `kubeflow-groups` header as base64-encoded JSON, which the Workspaces backend cannot match, so a group member gets 403 (#260). Use `contributors` or `viewers` for Workspaces access.

## v0.1.0-alpha.1

### Features

- module registry engine. The chart renders an `AppProject` and one ArgoCD `Application` per enabled module in `charts/keelson/modules/`. Ships the 10 core dependency modules (cert-manager, Istio, oauth2-proxy, Dex, Kubeflow namespace, roles and Istio resources) and adds the `platform`, `argocd.destinationServer`, `argocd.extraSourceRepos`, `modules.<name>.enabled` and `advanced.modules.<name>.appSpecOverride` values. `appSpecOverride` is an allow-list (`syncPolicy`, `ignoreDifferences`, `info`, `revisionHistoryLimit`, `source.path`, and a small `source.kustomize` subset with image-free inline patches), so it can't change the pinned source, project or destination. (#1)
- ArgoCD health checks for sync waves. `hack/argocd/argocd-cm-health.yaml` adds `Application` and `Workspace` health checks that you apply to `argocd-cm` yourself (the chart never writes it), tested offline by `make health-check`. The engine now fails if a module's wave isn't higher than its dependencies' waves. See `docs/argocd.md`. (#2)
- `make kind-up` creates a Kind cluster in upstream's CI shape and installs a pinned ArgoCD (v3.6.2); `make kind-down` deletes it. (#3)
- `make e2e MODULES=core` installs Keelson on a Kind cluster with ArgoCD, waits until every Application is Synced and Healthy, and runs module smoke tests (an auth redirect check through Istio, oauth2-proxy and Dex). (#4)
- `domain` and `tls.issuer` (`none` | `existing` | `external`). The Kubeflow Gateway serves only on `domain`; `existing` adds HTTPS on :443 with your `tls.secretRef` Secret and an HTTP redirect; `existing` and `external` turn on secure oauth2-proxy cookies. Adds the module `translations` hook and `make kustomize-check`, which builds patched modules against the pinned upstream offline. (#5)
- Dex connectors and static users. New `environment` (`dev` | `production`), `auth.staticUsers.enabled` and `auth.dex.connectors[]` with the `oidc` type. Client IDs and secrets come only from a `secretRef` Secret in `auth`. `production` needs static users off and at least one connector. `make kustomize-check` fails if the Dex config drifts from upstream. (#6)
- `dashboard` module (central dashboard, PodDefaults webhook, profile controller with KFAM) from `applications/dashboard/overlays/istio`, on by default at wave 0. Modules can now declare `ignoreDifferences`; the dashboard uses it so ArgoCD doesn't reset the cert-manager-injected webhook `caBundle`. (#7)
- `profiles[]` (name, owner, contributors, viewers) renders Kubeflow `Profile`s (`Prune=false`) and KFAM-shaped contributor and viewer `RoleBinding`s and `AuthorizationPolicy`s, so the dashboard lists them, in a new `keelson-profiles` Application (wave 10). Adds the `keelson` module source type and chart component mode (ADR 0004), `keelson.selfSource`, and `check_rules.py` checks for chart sources (exact SemVer, allowlisted repo) and for images in component output. `groups` is not supported yet (#28). (#9)
- `profileNamespaceLabels` adds labels to every profile namespace through the profile controller's labels ConfigMap. Pod Security stays upstream's baseline (Pod Security Admission, no Kyverno), and Pod Security keys are rejected. `make verify` checks the restated upstream labels for drift. (#11)
- `pipelines` module (wave 20): multi-user Kubeflow Pipelines from `applications/pipeline/overlays`, with bundled SeaweedFS and MySQL (not for production). Smoke test runs upstream's pipeline and SeaweedFS isolation tests. (#12)
- `workspaces` module (Notebooks v2) from `applications/workspaces/overlays/istio`, and a `workspace-kinds` module that installs the upstream sample WorkspaceKinds chosen in `workspaces.kinds` (default `[jupyterlab]`). notebooks-v1 is not offered (design §18, Q5). (#14)
- the release workflow takes notes from `CHANGELOG.md`, marks `-alpha`/`-beta` versions as prereleases, attaches an image list attested with cosign, and has a dry run that runs on pull requests; adds `docs/support-matrix.md` and a prerelease checklist. (#15)
- `make verify` checks each module's `namespaces:` list against the upstream `kubectl kustomize` output (#18)
- the values schema rejects unknown top-level keys, so a typo such as `platfrom: kind` fails instead of using the default. Placeholders declare the keys that later issues add. Before upgrading, remove any stray top-level keys from your values.yaml. (#19)
- e2e root-Application mode on main and nightly installs through an in-cluster OCI registry and asserts that sync waves order the install (#22)
- `microsoft` (Entra ID) and `github` Dex connector types. `microsoft` needs a single-tenant `tenant` and makes emails lowercase by default. `github` needs at least one `orgs[]` entry. GitHub Enterprise is not supported yet (#46). (#26)
- `auth.oidcClient.secretRef` and `auth.cookie.secretRef` make oauth2-proxy and Dex read their client and cookie secrets from your Secrets, not from upstream's public literals. `environment: production` requires both. The names `oauth2-proxy` and `dex-oidc-client` are rejected. (#27)
- kind-up verifies the sha256 of the pinned ArgoCD install.yaml before it applies it (#31)
- `make values-ref` generates `docs/reference/values.md` from `values.schema.json`. `make verify` fails when the file is stale or a schema property has no `description`. (#41)
- e2e checks that Dex opens an OIDC connector that Keelson configured (`tests/e2e/auth_oidc.sh`, after the core run). (#43)
- the values schema rejects uppercase letters in `domain`. (#48)
- `0.1.0` and later releases attach a CycloneDX SBOM for each upstream image (`sbom.tar.gz`), attested to the chart digest with cosign. `hack/list_images.py` also lists WorkspaceKind image options. (#61)
- upstream-watch reports newer ArgoCD and metrics-server releases for the kind-up pins (#62)
- `make kustomize-check` verifies that each `ignoreDifferences` entry names a resource in the upstream overlay, and that `/rules` entries on a ClusterRole still have `aggregationRule`. (#108)
- `make e2e MODULES=profiles` installs the profiles scenario. The harness reuses the in-cluster registry of the root-Application mode (#22) to serve the chart under test, and overrides `keelson.selfSource` in the harness only. CI runs `profiles` on main, nightly and on PRs that touch profiles, the component engine or the e2e harness. (#129)

### Fixes

- rule R5 finds image changes in JSON and JSON6902 patches, and in `*.json` patch files (#24)
- ignore a `.cache` symlink, not only a directory, and add rule R6 that rejects tracked symlinks in `make verify` (#25)
- e2e starts one run per PR event and cancels superseded runs (#30)
- kind-up retries the apiserver check after a cluster restart (#35)
- core Applications reach Synced/Healthy on Kind (ignore controller-owned fields, metrics-server in kind-up, inotify limits in CI e2e) (#37)
- R6 fails on a --repo path that is not a git repository (#47)
- kind-up existing-cluster checks time out after 5s per call (#55)
- `make namespaces` uses the pinned `kustomize build`, the same binary as `make kustomize-check` (#59)
- `check_namespaces` errors go to stderr and handle bad module files and a tool that cannot run (#60)
- the engine rejects `ignoreDifferences` entries (registry or `appSpecOverride`) that name no field to ignore (#64)
- `appSpecOverride` `syncOptions` merge into the engine defaults by key, so an override keeps `ServerSideApply=true` and `CreateNamespace=true` (#65)
- `make health-check` fails when the argocd CLI exits non-zero and cleans up its temp files; `CONTRIBUTING.md` names the pinned CLI; e2e checks that `make kind-up` applied the health checks under their own field manager. (#70)
- R6 fails when git cannot run; the R6 tests do not depend on the locale or a parent repo (#71)
- check_kind_up_health uses the kind-keelson context (#76)
- the engine rejects empty `ignoreDifferences` items and checks the `appSpecOverride` of disabled modules. A bad override on a disabled module now fails the render. (#79)
- T1 checks indented doc comments, fails on a missing `--templates` folder or one with no `*.tpl` files, and shows how many comments it checked (#84)
- an `ignoreDifferences` entry in an `appSpecOverride` also forces `RespectIgnoreDifferences=true` (#88)
- `check_namespaces` gives clear N0 messages for an empty `source:` and for a module file that is not UTF-8 (#89)
- `extraConfig` guard keys for the `microsoft` and `github` connectors are blocked in any letter case. (#91)
- remove the `loadAllGroups` key of the `github` connector. Dex ignores it while `orgs` is set, and `orgs` is required. (#92)
- `check_version` raises `VersionError`, so callers add their own prefix; the namespaces check tests cover a missing `kustomize_install.sh` (#98)
- `extraConfig` keys are ASCII only, so Unicode case folding cannot bypass the guard keys. (#103)
- auth-redirect cleans up its route on every exit, and logs every hop body (#109)
- kind-up prints the same Keelson install command as the quickstart and the e2e harness (#118)
- dashboard e2e retries a gateway 403 after login (visibly, 5 tries) and the failure dump covers istiod and the gateway (#139)

### Docs

- Kind quickstart (`docs/quickstart-kind.md`): create the cluster, install core, wait for the Applications, look at the login, clean up. The README links to it. (#16)
- ADR 0004 (proposed) ships Keelson-owned resources through the chart's component mode (#21)
- design goal 7 is MySQL only in v0.1; PostgreSQL waits for an upstream cert-manager overlay (#40)
- AKS production guide: existing ArgoCD, production values, domain and TLS, Entra ID login, exposing the gateway and upgrades. It is marked "not yet tested on AKS". (#42)
- ADR 0004 selfSource overrides pin an exact chart version, not a digest (#57)
- CLAUDE.md lesson and `make rules` check T1: a helper doc comment in the chart templates comes directly before its own `define` (#80)
- the Kind quickstart covers the dashboard login, a profile namespace, a workspace and a sample pipeline run. (#111)
- ADR 0005 allows Helm sources for non-Kubeflow upstream charts (#119)
