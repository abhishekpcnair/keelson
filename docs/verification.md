# Verification ledger

This page lists what an end-to-end (e2e) run has proven, and what is still waiting for one.
A feature is `verified` only when a named e2e run passed on a named commit.

Some work merges before its e2e run, because the build sessions can't start Kind.
Its docs then say "not yet verified end to end", and it gets a row here.
`make verify` fails when a Markdown page says "not yet verified" and no row names that page (`hack/check_rules.py`, rule V1).

V1 only checks that some row names the page. It can't tell which note belongs to which row.
So each row must name every page that holds a note for it, even when another row names the same page.

The release rule is in the [release checklist](release-checklist.md#rows-that-are-not-verified): a stable tag needs every row of the Kind tables and the Release workflow table to be `verified`.

## Status values

| Status | Meaning |
|---|---|
| `verified` | An e2e run passed. The row links the run and names the commit. |
| `pending-owner-run` | No run yet. The owner runs it on Kind (WSL) or on AKS. |
| `failing` | The last run failed. The **Last green run** cell links the issue for the failure. |

## How to update a row

Run the command in the **Check** column. When it passes, set **Status** to `verified` and fill in the run, the commit, the date and the Kubernetes version.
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
| Profile groups (#66) | `README.md`, `docs/comparison.md` | `tests/e2e/groups.sh`, after the helm run above | helm |  | #226: the check misses the native `istio-proxy` sidecar ([#185 comment](https://github.com/abhishekpcnair/keelson/issues/185#issuecomment-7293419395) on `42a6c5b`) | 2026-11-30 | `failing` |
| Profile viewers (`profiles[].viewers`) (#9) | `README.md` | Add a viewer to a profile; the viewer can read but not change its resources | helm | | | | `pending-owner-run` |
| External MySQL for Pipelines (#39) | `README.md` | `make e2e MODULES=external-mysql` | helm | | | | `pending-owner-run` |
| Self-signed TLS (#23) | `README.md` | `make e2e MODULES=tls && tests/e2e/tls_selfsigned.sh` | helm | | | | `pending-owner-run` |
| Quickstart "Install Keelson": root Application with a git source (#143) | `docs/quickstart-kind.md` | Follow `docs/quickstart-kind.md`, "What `make demo` does" > "Install Keelson", on a release commit | root-app (git) | | | | `pending-owner-run` |
| `make kind-up` diagnostics when a rollout fails (#145) | `tests/e2e/README.md` | Make a rollout fail in `make kind-up`; check `.cache/e2e/diagnostics/kind-up/`. Offline test: `hack/test_kind_up_diagnostics.sh` | n/a | | | | `pending-owner-run` |
| `make kind-up` stops on low inotify limits (#182) | | Lower `fs.inotify.max_user_instances`, run `make kind-up`, expect a stop with the limits in the message. Laptop only | n/a | | | | `pending-owner-run` |
| `make doctor` on WSL: the `.wslconfig` and sysctl advice (#195) | `docs/quickstart-kind.md` *(integration)* | On WSL: `make doctor`; apply the printed `.wslconfig` and `/etc/sysctl.d/99-keelson.conf`; `wsl --shutdown`; `make doctor` again shows no `FAIL` | n/a | | | | `pending-owner-run` |
| `make demo`: clone to a running workspace and a finished pipeline run (#196) | `docs/quickstart-kind.md` *(integration)* | On WSL: `make kind-down; make demo` ends with the banner; workspace `test` in `kubeflow-user-example-com` is `Running`; a second `make demo` ends with the banner; `make demo-stop` | helm | | | | `pending-owner-run` |

### Kind (v0.2 and v0.3 modules)

These modules are on the `integration/v0.2` and `integration/v0.3` branches. Each needs a run in both install modes: `make e2e MODULES=<module>` and `E2E_INSTALL=root-app make e2e MODULES=<module>`.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Knative (#156) | `docs/modules/knative.md` *(integration)*, `tests/e2e/README.md` *(integration)*, `docs/comparison.md` | `make e2e MODULES=knative` | helm, root-app | | | | `pending-owner-run` |
| KServe, Serverless mode; first-sync webhook retry; the example AuthorizationPolicy (#157) | `docs/modules/kserve.md` *(integration)*, `docs/comparison.md` | `make e2e MODULES=kserve` | helm, root-app | | | | `pending-owner-run` |
| KServe Standard mode (#157) | `docs/modules/kserve.md` *(integration)* | Not in the smoke test yet. Deploy one InferenceService with `serving.kserve.io/deploymentMode: Standard` | helm | | | | `pending-owner-run` |
| Katib, including the webhook `ignoreDifferences` (#158) | `docs/modules/katib.md` *(integration)*, `tests/e2e/README.md` *(integration)*, `docs/comparison.md` | `make e2e MODULES=katib` | helm, root-app | | | | `pending-owner-run` |
| Trainer (#159) | `docs/modules/trainer.md` *(integration)*, `tests/e2e/README.md` *(integration)*, `docs/comparison.md` | `make e2e MODULES=trainer` | helm, root-app | | | | `pending-owner-run` |
| MLflow, per profile (#161) | `docs/modules/mlflow.md` *(integration)*, `docs/support-matrix.md` *(integration)*, `README.md`, `docs/comparison.md` | `make e2e MODULES=mlflow` | helm, root-app | | | | `pending-owner-run` |
| Hub: Model Registry and Model Catalog; no access policy on the API yet (#162, #173) | `docs/modules/hub.md` *(integration)*, `README.md`, `docs/comparison.md` | `make e2e MODULES=hub` | helm, root-app | | | | `pending-owner-run` |
| Move from deployKF: database, connector Secrets, converted profiles (#160, #171) | `docs/guides/from-deploykf.md` *(integration)* | Convert a real deployKF install with the converter and install the result | helm | | | | `pending-owner-run` |
| External object store: `weed` proof gate (#38) | | Plan section 0 on #38 | n/a | | | | `pending-owner-run` |

### Kind (v0.4 scope)

These features are on the `integration/v0.4` branch.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Upgrade from the previous release (#187, #191) | `docs/upgrade.md` *(integration)* | `make e2e-upgrade`, and `docs/release-checklist.md`, "Upgrade from the previous minor release" on AKS | helm | | | | `pending-owner-run` |
| Uninstall (#187) | `docs/uninstall.md` *(integration)* | Follow `docs/uninstall.md` on a Kind cluster with Keelson installed; nothing from Keelson is left | helm, root-app | | | | `pending-owner-run` |
| Backup and restore (#189) | `docs/operations/backup-restore.md` *(integration)* | Follow each procedure in `docs/operations/backup-restore.md` on a test cluster, then restore into a new one | helm | | | | `pending-owner-run` |
| `KSN` error codes printed by `make kind-up` and `make e2e` (#212) | `docs/troubleshooting/codes.md` *(integration)* | Make a `make kind-up` or `make e2e` step fail; the message names its `KSN-` code and the code's page section | n/a | | | | `pending-owner-run` |

### Release workflow

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| `sbom` job: SBOMs and attestations for every image (#141) | | `gh workflow run release.yaml --ref main -f sbom=true` | n/a | n/a | [46511667061](https://github.com/abhishekpcnair/keelson/actions/runs/46511667061) on `42a6c5b` (dry run) | 2026-11-30 | `verified` |
| e2e release matrix on GitHub-hosted runners (#183) | `tests/e2e/README.md` | Add the `e2e-release` label to a release PR; every scope of the matrix passes. On another base branch: `gh workflow run e2e.yaml --ref <branch> -f scopes='<JSON list>'` | helm, root-app | | | | `pending-owner-run` |

### Scheduled workflows

These checks need a scheduled run on `main`, so they can't block a tag.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Weekly image watch: opens, comments on and closes the unresolved-image issue (#211) | `docs/design/0001-architecture.md` *(integration)* | A scheduled `upstream-watch` run on `main` | n/a | n/a | | | `pending-owner-run` |

### AKS

These checks run by hand after a release. They don't block a tag (Advisor decision on #185). They are part of the [release checklist](release-checklist.md).

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| AKS manual checklist, `aks-entra-external` scenario | `docs/comparison.md` | `docs/release-checklist.md`, "AKS manual test" | helm | | | | `pending-owner-run` |
| Let's Encrypt staging with Azure DNS DNS-01 (#23) | | `docs/release-checklist.md`, "Let's Encrypt staging issuance" | helm | | | | `pending-owner-run` |
| cert-manager Workload Identity for Azure DNS (#150) | `docs/configuration/domain-and-tls.md` *(integration)*, `docs/release-checklist.md` *(integration)* | `docs/release-checklist.md`, "Let's Encrypt with Workload Identity" | helm | | | | `pending-owner-run` |
| ArgoCD single sign-on with Entra ID, and RBAC groups (#215) | `docs/guides/argocd-sso.md` *(integration)*, `docs/guides/aks.md` *(integration)*, `docs/release-checklist.md` *(integration)* | `docs/release-checklist.md`, "ArgoCD SSO" | helm | | | | `pending-owner-run` |
| Dex connector login on the `domain` host, with the public issuer (#257) | `docs/configuration/authentication.md` *(integration)*, `README.md` | Set a Dex connector and `domain`; log in through the connector on the `domain` host | helm | | | | `pending-owner-run` |
| Dex `microsoft` (Entra ID) and `github` (with GitHub Enterprise Server) connector logins (#83, #46) | `README.md` | Set each connector against a real tenant or GitHub Enterprise Server; log in through it on the `domain` host | helm | | | | `pending-owner-run` |

### After a tag

These checks need a published tag, so they can't block one. Run them on the first tag after the feature merges.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| SLSA build provenance for the chart and the `.tgz` (#203) | | `gh attestation verify oci://ghcr.io/abhishekpcnair/charts/keelson:<version> --repo abhishekpcnair/keelson --signer-workflow abhishekpcnair/keelson/.github/workflows/release.yaml`, and the same for `keelson-<version>.tgz` from the GitHub release. On `integration/v0.4` | n/a | n/a | | | `pending-owner-run` |

## Not checks

#185 also lists two owner-only tasks. They are not verifications, so they have no row:
make the `keelson` package on ghcr.io public, and file the upstream drafts collected on #73.
