# Verification ledger

This page lists what an end-to-end (e2e) run has proven, and what is still waiting for one.
A feature is `verified` only when a named e2e run passed on a named commit.
A green CI run of the row's check counts the same as a run on the owner's machine. For a module, that is its scope in the e2e release matrix.

Some work merges before its e2e run, because the build sessions can't start Kind.
Its docs then say "not yet verified end to end", and it gets a row here.
`make verify` fails when a Markdown page says "not yet verified" and no row names that page (`hack/check_rules.py`, rule V1).

V1 only checks that some row names the page. It can't tell which note belongs to which row.
So each row must name every page that holds a note for it, even when another row names the same page.

The release rule is in the [release checklist](release-checklist.md#rows-that-are-not-verified). In short: a stable tag needs a green e2e release matrix on the tree it tags, and `verified` rows for everything that matrix covers. Every other row that is not `verified` is listed in the release notes. A `verified` row is never a promise about a later commit.

## Status values

| Status | Meaning |
|---|---|
| `verified` | An e2e run passed. The row links the run and names the commit. |
| `pending-owner-run` | No run yet. The owner runs it on Kind (WSL) or on AKS, or a CI run proves it. |
| `failing` | The last run failed, or the feature has a known defect that its test asserts. The **Last green run** cell links the issue. |

## How to update a row

Run the command in the **Check** column, or find the CI run that ran it. When it passes, set **Status** to `verified` and fill in the run, the commit, the date and the Kubernetes version.
For a CI run, link the run and name the job. Write only what the run proved: if the test skips a step or accepts a known failure, say so in the **Feature** cell.
For a local run, link the issue comment that holds the transcript.
When it fails, set **Status** to `failing`, open an issue and link it in **Last green run**.
When it is `verified`, remove this row's "not yet verified" notes from the pages in the **Docs** column, and remove those pages from the row.
A page can hold notes for several rows. Keep the note that belongs to another row, and keep that page in the other row.
The first row of the Kind (v0.1 scope) table is an example of a `verified` row.

## Ledger

The **Docs** column names each page, by its path in the repository, that has a "not yet verified" note for the row.
A marker after a page says where its note is, when that is not `main`: *(integration)* for an `integration/v0.x` branch, or the name of a feature branch.
Move a page's marker away when its note reaches `main`.

### Kind (v0.1 scope)

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Core, dashboard, workspaces, pipelines and profiles; sync-wave order; Pod Security labels (#11, #22) | | `make e2e MODULES=profiles && tests/e2e/pss.sh` (CI `e2e` on `main`) | root-app | v1.37.0 | [46312079204](https://github.com/abhishekpcnair/keelson/actions/runs/46312079204) on `42a6c5b` (release PR #175) | 2026-11-29 | `verified` |
| The same, with `helm upgrade --install` | | `E2E_INSTALL=helm make e2e MODULES=profiles && tests/e2e/pss.sh` | helm |  | [#185 comment](https://github.com/abhishekpcnair/keelson/issues/185#issuecomment-7293419395) on `42a6c5b` | 2026-11-30 | `verified` |
| Dex OIDC connector (#43) | | `tests/e2e/auth_oidc.sh`, after the helm run above | helm |  | [#185 comment](https://github.com/abhishekpcnair/keelson/issues/185#issuecomment-7293419395) on `42a6c5b` | 2026-11-30 | `verified` |
| Profile groups: RoleBindings, workload network access, and a client-sent `kubeflow-groups` header is refused (#66). `groups.sh` passes; it asserts the Workspaces `403` of the next row as an expected failure. The sidecar check of #226 is fixed | | `tests/e2e/groups.sh`, after the helm run above (CI: the `profiles:helm` scope of the release matrix) | helm | v1.37.0 | [46830501768](https://github.com/abhishekpcnair/keelson/actions/runs/46830501768) on `aad649e` (release PR #295 of `v0.4.2`), job `release profiles:helm`; before it [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`; laptop: [#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7301057043) on `c9230ef` | 2026-12-02 | `verified` |
| Profile groups: a group member opens Workspaces through the gateway (#66) | `README.md`, `docs/comparison.md` | `tests/e2e/groups.sh`, with step 5 changed to expect `200` | helm | | #260: Envoy writes the `groups` claim into `kubeflow-groups` as base64 JSON, so it matches no RoleBinding group and the member gets `403`. No green run. The fix waits on upstream | 2026-12-01 | `failing` |
| Profile viewers (`profiles[].viewers`) (#9) | `README.md` | Add a viewer to a profile; the viewer can read but not change its resources | helm | | | | `pending-owner-run` |
| External MySQL for Pipelines (#39) | | `make e2e MODULES=external-mysql` (CI: the `external-mysql:helm` scope) | helm | v1.37.0 | [46830501768](https://github.com/abhishekpcnair/keelson/actions/runs/46830501768) on `aad649e` (release PR #295 of `v0.4.2`), job `release external-mysql:helm`; before it [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776` | 2026-12-02 | `verified` |
| Self-signed TLS (#23) | | `make e2e MODULES=tls && tests/e2e/tls_selfsigned.sh` (CI: the `tls:helm` scope) | helm | v1.37.0 | [46830501768](https://github.com/abhishekpcnair/keelson/actions/runs/46830501768) on `aad649e` (release PR #295 of `v0.4.2`), job `release tls:helm`; before it [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776` | 2026-12-02 | `verified` |
| Quickstart "Install Keelson": root Application with a git source (#143) | `docs/quickstart-kind.md` | Follow `docs/quickstart-kind.md`, "What `make demo` does" > "Install Keelson", on a release commit | root-app (git) | | | | `pending-owner-run` |
| `make kind-up` diagnostics when a rollout fails (#145) | `tests/e2e/README.md` | Make a rollout fail in `make kind-up`; check `.cache/e2e/diagnostics/kind-up/`. Offline test: `hack/test_kind_up_diagnostics.sh` | n/a | | | | `pending-owner-run` |
| `make kind-up` stops on low inotify limits (#182) | | Lower `fs.inotify.max_user_instances`, run `make kind-up`, expect a stop with the limits in the message. Laptop only | n/a | | | | `pending-owner-run` |
| `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195) | `docs/quickstart-kind.md` | On WSL: `make doctor`; apply the printed `.wslconfig` and `/etc/sysctl.d/99-keelson.conf`; `wsl --shutdown`; `make doctor` again shows no `FAIL` | n/a | | | | `pending-owner-run` |
| `make demo`: clone to a running workspace and a finished pipeline run (#196). The second `make demo` and `make demo-stop` ran in CI only, not on WSL | | On WSL: `make kind-down; make demo` ends with the banner; workspace `test` in `kubeflow-user-example-com` is `Running`; a second `make demo` ends with the banner; `make demo-stop` (CI: the `demo` workflow) | helm | v1.37.0 | [46830501714](https://github.com/abhishekpcnair/keelson/actions/runs/46830501714) on `aad649e`, job `demo`. Laptop (WSL), first `make demo` only: [`bac975b`](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7324160918) from a fresh clone, [`3f29e9f`](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7334170659) | 2026-12-02 | `verified` |

### Kind (v0.2 and v0.3 modules)

These modules shipped in `v0.2.0` and `v0.3.0`. Each needs a run in both install modes: `make e2e MODULES=<module>` and `E2E_INSTALL=root-app make e2e MODULES=<module>`. The release matrix runs both.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Knative (#156). The wrapper accepts upstream's last check getting `200` and not `403`: the base cluster-local-gateway does not check JWTs | | `make e2e MODULES=knative` | helm, root-app | v1.37.0 | [46610049666](https://github.com/abhishekpcnair/keelson/actions/runs/46610049666) on `2061962`, jobs `release knative:helm` and `release knative:root-app`; again in [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`. Laptop, on `6dd4f94`: [helm](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7303445365), [root-app](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7304070943). Root-app again in [46845365844](https://github.com/abhishekpcnair/keelson/actions/runs/46845365844) on `aad649e`, job `release knative:root-app` | 2026-12-02 | `verified` |
| KServe, Serverless mode: upstream's `kserve_test.sh` up to its test 5 (#157). Cluster-local auth is not tested: the script stops at test 5, and tests 6 and 7 do not run (`tests/e2e/kserve.sh`) | | `make e2e MODULES=kserve` | helm, root-app | v1.37.0 | [46610049666](https://github.com/abhishekpcnair/keelson/actions/runs/46610049666) on `2061962`, jobs `release kserve:helm` and `release kserve:root-app`; again in [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`. Laptop, on `f27f519`: [helm](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7304751744), [root-app](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7305700416). Root-app again in [46845365844](https://github.com/abhishekpcnair/keelson/actions/runs/46845365844) on `aad649e`, job `release kserve:root-app`. Laptop on `integration/launch`, helm: [`576ecfc`](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7332381501), [`aad649e`](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7338596813); root-app on `aad649e`: [#265 comment](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7342066491) (passed; `kserve` appeared about 12 minutes late). An earlier root-app run on `aad649e` timed out at 45 minutes before `kserve` was created ([#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7340033622)) | 2026-12-02 | `verified` |
| KServe Standard mode (#157) | `docs/modules/kserve.md` | Not in the smoke test yet. Deploy one InferenceService with `serving.kserve.io/deploymentMode: Standard` | helm | | | | `pending-owner-run` |
| Katib, including the webhooks after a forced sync (#158) | | `make e2e MODULES=katib` | helm, root-app | v1.37.0 | [46610049666](https://github.com/abhishekpcnair/keelson/actions/runs/46610049666) on `2061962`, jobs `release katib:helm` and `release katib:root-app`; again in [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`. Laptop, helm only, on `3f29e9f` with the Katib trial images pre-pulled: [#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7333802179). Without the pre-pull it timed out on `576ecfc` while a 3 GB trial image pulled ([#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7331122596)) | 2026-12-02 | `verified` |
| Trainer (#159) | | `make e2e MODULES=trainer` | helm, root-app | v1.37.0 | [46610049666](https://github.com/abhishekpcnair/keelson/actions/runs/46610049666) on `2061962`, jobs `release trainer:helm` and `release trainer:root-app`; again in [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`. Laptop, helm only, on `576ecfc`: [#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7331669225) | 2026-12-02 | `verified` |
| MLflow, per profile (#161) | | `make e2e MODULES=mlflow` | helm, root-app | v1.37.0 | [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`, jobs `release mlflow:helm` and `release mlflow:root-app`. Laptop, on `6fe0776`: [helm](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7314620853), [root-app](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7311572570). Laptop, helm, on `3f29e9f` (`integration/launch`): [#249 comment](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7332985390) | 2026-12-02 | `verified` |
| Hub: Model Registry and Model Catalog (#162) | | `make e2e MODULES=hub` | helm, root-app | v1.37.0 | [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`, jobs `release hub:helm` and `release hub:root-app`. Laptop, on `6fe0776`: [helm](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7312455725), [root-app](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7313438641) | 2026-12-01 | `verified` |
| Module page notes that no smoke test covers: the KServe example AuthorizationPolicy and which first-sync case happens (#157); the Trainer controller restart after a `helm` install (#159); MLflow in-cluster access and PVC reuse (#161); the Model Registry API without an access policy (#173) | `docs/modules/kserve.md`, `docs/modules/trainer.md`, `docs/modules/mlflow.md`, `docs/modules/hub.md` | Try each note on a Kind cluster with the module on | helm | | | | `pending-owner-run` |
| Move from deployKF: database, connector Secrets, converted profiles (#160, #171) | `docs/guides/from-deploykf.md` | Convert a real deployKF install with the converter and install the result | helm | | | | `pending-owner-run` |
| External object store: `weed` proof gate (#38) | | Plan section 0 on #38 | n/a | | | | `pending-owner-run` |

### Kind (v0.4 scope)

These features are on the `integration/v0.4` branch.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Upgrade from the previous release through the root Application, scope `profiles` (#187, #191). Last run: `v0.4.1` to `aad649e`. Both have chart `0.4.1`, so that run checked only the commits after the tag. Before it: `v0.2.0` to `287fa62` (chart `0.3.0`) | | `E2E_INSTALL=root-app make e2e-upgrade` (CI: the `upgrade:root-app` scope) | root-app | v1.37.0 | [46830501768](https://github.com/abhishekpcnair/keelson/actions/runs/46830501768) on `aad649e` (release PR #295 of `v0.4.2`), job `release upgrade:root-app`; before it [46675018424](https://github.com/abhishekpcnair/keelson/actions/runs/46675018424) on `287fa62` (`integration/v0.4`) | 2026-12-02 | `verified` |
| Upgrade with `helm upgrade`; the snapshot upload when the upgrade test fails; the upgrade on AKS (#187, #191) | `docs/upgrade.md`, `tests/e2e/README.md` | `make e2e-upgrade`, and `docs/release-checklist.md`, "Upgrade from the previous minor release" on AKS | helm | | | | `pending-owner-run` |
| Uninstall (#187) | `docs/uninstall.md` | Follow `docs/uninstall.md` on a Kind cluster with Keelson installed; nothing from Keelson is left | helm, root-app | | | | `pending-owner-run` |
| Backup and restore (#189) | `docs/operations/backup-restore.md` | Follow each procedure in `docs/operations/backup-restore.md` on a test cluster, then restore into a new one | helm | | | | `pending-owner-run` |
| `KSN` error codes printed by `make kind-up`, `make e2e` and `make status` (#212, #213) | `docs/troubleshooting/codes.md` | Make a `make kind-up` or `make e2e` step fail; the message names its `KSN-` code and the code's page section | n/a | | | | `pending-owner-run` |

### Release workflow

The `sbom` job runs after the tag is pushed, so a failure on a tag is found after that release. It is fixed by a re-run of the job, and it blocks the next stable tag only if the dry run fails too.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| `sbom` job: an SBOM for every image (#141), each attested, or a signed reference for an SBOM over 16 MiB (#278). On a tag: `v0.1.0` has `sbom.tar.gz` (run [46579409441](https://github.com/abhishekpcnair/keelson/actions/runs/46579409441)) | | `gh workflow run release.yaml --ref main -f sbom=true`, then a tag run with a green `sbom` job | n/a | n/a | [#278](https://github.com/abhishekpcnair/keelson/issues/278): no green tag run yet. The `v0.4.1` run [46775367687](https://github.com/abhishekpcnair/keelson/actions/runs/46775367687) failed in the attest step, before the reference change. Last green dry run: [46511667061](https://github.com/abhishekpcnair/keelson/actions/runs/46511667061) on `42a6c5b`. The `sbom=true` dry run on `integration/launch` passed on `213878a` ([47822992540](https://github.com/abhishekpcnair/keelson/actions/runs/47822992540)): 84 SBOMs in full and 1 by reference, and a second pass attested none. It stays `failing` until the `sbom` job passes on a tag | 2026-12-07 | `failing` |
| `sbom` job on the `v0.2.0`, `v0.3.0` and `v0.4.0` tags: none of these releases has `sbom.tar.gz`, and their SBOM attestations are incomplete | | `gh run rerun 46627384942 --failed`, `gh run rerun 46700538701 --failed` and `gh run rerun 46761926365 --failed`, then `sbom.tar.gz` is on each release | n/a | n/a | #275: cosign got a `502` from rekor in the attest step of run [46627384942](https://github.com/abhishekpcnair/keelson/actions/runs/46627384942) (`v0.2.0`) and of run [46700538701](https://github.com/abhishekpcnair/keelson/actions/runs/46700538701) (`v0.3.0`). The `sbom` job of run [46761926365](https://github.com/abhishekpcnair/keelson/actions/runs/46761926365) (`v0.4.0`) failed too. No green run on any of the three tags | 2026-12-01 | `failing` |
| e2e release matrix on GitHub-hosted runners (#183) | | Add the `e2e-release` label to a release PR; every scope of the matrix passes. On another base branch: `gh workflow run e2e.yaml --ref <branch> -f scopes='<JSON list>'` | helm, root-app | v1.37.0 | By label: [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776` (release PR of `v0.3.0`, 16 scopes) and [46610049666](https://github.com/abhishekpcnair/keelson/actions/runs/46610049666) on `2061962` (`v0.2.0`, 12 scopes). By hand: [46675018424](https://github.com/abhishekpcnair/keelson/actions/runs/46675018424) on `287fa62` | 2026-12-01 | `verified` |

### Scheduled workflows

These checks need a scheduled run on `main`, so they can't block a tag.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Weekly image watch: opens, comments on and closes the unresolved-image issue (#211) | `docs/design/0001-architecture.md` | A scheduled `upstream-watch` run on `main` | n/a | n/a | | | `pending-owner-run` |

### AKS

These checks run by hand after a release. They don't block a tag (Advisor decision on #185). They are part of the [release checklist](release-checklist.md).

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| AKS manual checklist, `aks-entra-external` scenario | `docs/comparison.md` | `docs/release-checklist.md`, "AKS manual test" | helm | | | | `pending-owner-run` |
| Let's Encrypt staging with Azure DNS DNS-01 (#23) | `README.md` | `docs/release-checklist.md`, "Let's Encrypt staging issuance" | helm | | | | `pending-owner-run` |
| cert-manager Workload Identity for Azure DNS (#150) | `docs/configuration/domain-and-tls.md`, `docs/release-checklist.md` | `docs/release-checklist.md`, "Let's Encrypt with Workload Identity" | helm | | | | `pending-owner-run` |
| ArgoCD single sign-on with Entra ID, and RBAC groups (#215) | `docs/guides/argocd-sso.md`, `docs/guides/aks.md`, `docs/release-checklist.md` | `docs/release-checklist.md`, "ArgoCD SSO" | helm | | | | `pending-owner-run` |
| Dex connector login on the `domain` host, with the public issuer (#257) | `docs/configuration/authentication.md`, `README.md` | Set a Dex connector and `domain`; log in through the connector on the `domain` host | helm | | | | `pending-owner-run` |
| Dex `microsoft` (Entra ID) and `github` (with GitHub Enterprise Server) connector logins (#83, #46) | `README.md` | Set each connector against a real tenant or GitHub Enterprise Server; log in through it on the `domain` host | helm | | | | `pending-owner-run` |

### After a tag

These checks need a published tag, so they can't block one. Run them on the first tag after the feature merges.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| SLSA build provenance for the chart and the `.tgz` (#203) | | `gh attestation verify oci://ghcr.io/abhishekpcnair/charts/keelson:<version> --repo abhishekpcnair/keelson --signer-workflow abhishekpcnair/keelson/.github/workflows/release.yaml`, and the same for `keelson-<version>.tgz` from the GitHub release. On `integration/v0.4` | n/a | n/a | | | `pending-owner-run` |

## Not checks

#185 also lists two owner-only tasks. They are not verifications, so they have no row:
make the `keelson` package on ghcr.io public, and file the upstream drafts collected on #73.
