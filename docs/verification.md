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
| `failing` | The last run failed, or the feature has a known defect that its test asserts. The **Last green run** cell links the issue. A row about an artifact of an earlier release can stay `failing` for good; it then links the closed issue that records the decision. |

## How to update a row

Run the command in the **Check** column, or find the CI run that ran it. When it passes, set **Status** to `verified` and fill in the run, the commit, the date and the Kubernetes version.
For a CI run, link the run and name the job. Write only what the run proved: if the test skips a step or accepts a known failure, say so in the **Feature** cell.
For a local run, link the issue comment that holds the transcript. A local Kind run must use `E2E_PROOF=1 make e2e ...`, or its transcript must show the `image cache: off` line: a run on a cluster that pulled through the local image cache (`tests/e2e/README.md`, #251) does not count.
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
| Local pull-through image cache for Kind, dev only (#251): the node image sets containerd's registry `config_path`, a second cluster pulls through the cache, upstream is the fallback | `tests/e2e/README.md` | The owner's WSL check list on [#251](https://github.com/abhishekpcnair/keelson/issues/251) (a dev check, not a proof run). After the second cached `make kind-up`, the `quay.io` proxy's log shows `GET /v2/argoproj/argocd/` requests (`tests/e2e/README.md`, "Local image cache for Kind"). Offline tests: `hack/test_kind_cache.sh`, `hack/test_kind_cache.py` | n/a | | | | `pending-owner-run` |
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
| MLflow link from Pipelines runs, experimental (#220): the parent run in the linked profile's MLflow, runs and tasks succeed in linked and unlinked profiles, and a pod without a sidecar is still denied (checks 7 to 10 of `tests/e2e/mlflow.py`) | `docs/modules/mlflow.md`, `docs/modules/pipelines.md` | `make e2e MODULES=mlflow` | helm, root-app | | | | `pending-owner-run` |
| Hub: Model Registry and Model Catalog (#162) | | `make e2e MODULES=hub` | helm, root-app | v1.37.0 | [46629625632](https://github.com/abhishekpcnair/keelson/actions/runs/46629625632) on `6fe0776`, jobs `release hub:helm` and `release hub:root-app`. Laptop, on `6fe0776`: [helm](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7312455725), [root-app](https://github.com/abhishekpcnair/keelson/issues/249#issuecomment-7313438641) | 2026-12-01 | `verified` |
| Hub: Model Registry and Model Catalog on an external PostgreSQL server (#169). The e2e database uses `sslMode: disable` | `docs/modules/hub.md` *(integration)*, `tests/e2e/README.md` *(integration)* | `make e2e MODULES=hub-external-db` and `E2E_INSTALL=root-app make e2e MODULES=hub-external-db` (CI: the `hub-external-db:helm` scope) | helm, root-app | | Not yet on the tip merged with `integration/v0.5`. Before that merge, on `5a8e868`: [helm](https://github.com/abhishekpcnair/keelson/issues/169#issuecomment-7336541536), [root-app](https://github.com/abhishekpcnair/keelson/issues/169#issuecomment-7337147667) | | `pending-owner-run` |
| Hub external database TLS: `sslMode: require` and `verify-full` (#169). `verify-full` was checked by reading the pgx source only | `docs/modules/hub.md` *(integration)* | Point `hub.modelRegistry.database` and `hub.modelCatalog.database` at a PostgreSQL server with TLS, once with `require` and once with `verify-full` (a certificate from a public CA); the registry and catalog smoke tests pass | helm | | | | `pending-owner-run` |
| Module page notes that no smoke test covers: the KServe example AuthorizationPolicy and which first-sync case happens (#157); the Trainer controller restart after a `helm` install (#159); MLflow in-cluster access and PVC reuse (#161); Model Registry API access for contributors, viewers and groups (#173) | `docs/modules/kserve.md`, `docs/modules/trainer.md`, `docs/modules/mlflow.md`, `docs/modules/hub.md` | Try each note on a Kind cluster with the module on | helm | | | | `pending-owner-run` |
| Move from deployKF: database, connector Secrets, converted profiles (#160, #171) | `docs/guides/from-deploykf.md` | Convert a real deployKF install with the converter and install the result | helm | | | | `pending-owner-run` |
| External object store: `weed` proof gate (#38) | `docs/adr/0007-external-object-store.md` | Plan section 0 on #38 | n/a | | Gate failed: [#38 ruling](https://github.com/abhishekpcnair/keelson/issues/38#issuecomment-7345808584); gate 2 waits for the SeaweedFS version of `27.03` | 2026-12-02 | `failing` |

### Kind (v0.4 scope)

These features are on the `integration/v0.4` branch.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| Upgrade from the previous release through the root Application, scope `profiles` (#187, #191). Last run: `v0.4.1` to `aad649e`. Both have chart `0.4.1`, so that run checked only the commits after the tag. Before it: `v0.2.0` to `287fa62` (chart `0.3.0`) | | `E2E_INSTALL=root-app make e2e-upgrade` (CI: the `upgrade:root-app` scope) | root-app | v1.37.0 | [46830501768](https://github.com/abhishekpcnair/keelson/actions/runs/46830501768) on `aad649e` (release PR #295 of `v0.4.2`), job `release upgrade:root-app`; before it [46675018424](https://github.com/abhishekpcnair/keelson/actions/runs/46675018424) on `287fa62` (`integration/v0.4`) | 2026-12-02 | `verified` |
| Upgrade with `helm upgrade`; the snapshot upload when the upgrade test fails; the upgrade on AKS (#187, #191) | `docs/upgrade.md`, `tests/e2e/README.md` | `make e2e-upgrade`, and `docs/release-checklist.md`, "Upgrade from the previous minor release" on AKS | helm | | | | `pending-owner-run` |
| Uninstall (#187) | `docs/uninstall.md` | Follow `docs/uninstall.md` on a Kind cluster with Keelson installed; nothing from Keelson is left | helm, root-app | | | | `pending-owner-run` |
| Backup and restore (#189) | `docs/operations/backup-restore.md` | Follow each procedure in `docs/operations/backup-restore.md` on a test cluster, then restore into a new one | helm | | | | `pending-owner-run` |
| `KSN` error codes printed by `make kind-up`, `make e2e` and `make status` (#212, #213) | `docs/troubleshooting/codes.md` | Make a `make kind-up` or `make e2e` step fail; the message names its `KSN-` code and the code's page section | n/a | | | | `pending-owner-run` |

### Kind (v0.5 scope)

These features are on the `integration/v0.5` branch.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| ArgoCD never prunes CRDs and PVCs; how often self-heal retries a kept orphan; the PVC kept when the Model Registry profile moves (#166) | `docs/adr/0011-argocd-never-prunes-crds-and-pvcs.md` *(integration)*, `docs/argocd.md` *(integration)*, `docs/modules/pipelines.md` *(integration)*, `docs/modules/hub.md` *(integration)* | `tests/e2e/prune_protection.sh` after `make e2e MODULES=core` (on `feat/166-prune-protection-e2e`, the second #166 branch), and the hub profile move in the #166 owner commands | helm, root-app | | | | `pending-owner-run` |
| ArgoCD never prunes the Namespaces that upstream ships; a cascade delete still deletes them (#289) | `docs/adr/0011-argocd-never-prunes-crds-and-pvcs.md` *(integration)*, `docs/argocd.md` *(integration)* | After `make e2e MODULES=core`: move a module's `source.path` so a shipped Namespace leaves the source; the Namespace stays and ArgoCD logs `ignored (no prune)` | helm, root-app | | | | `pending-owner-run` |
| Dex login before upstream's `dex_login_test.py`: the `deploy/dex` rollout gate, the gateway JWKS gate (`gateway JWKS (#265)` line), one login with no retry, and a diagnostics group on its `401` (#265 part 2). Cause documented upstream, not reproduced: no run logged "absent at first poll" and no login got a `401`, so the wait and the diagnostics group never ran | `tests/e2e/README.md` *(integration)* | `make e2e MODULES=kserve` (CI: every scope with the dashboard; the `e2e-release` matrix and `kserve:helm` dispatches) | helm, root-app | v1.37.0 | PR matrix [47890597780](https://github.com/abhishekpcnair/keelson/actions/runs/47890597780) green on `9eda523` after one re-run. Proof run 1, `kserve:helm` [47930202706](https://github.com/abhishekpcnair/keelson/actions/runs/47930202706): success. Proof run 2, [47936028602](https://github.com/abhishekpcnair/keelson/actions/runs/47936028602): failed on the InferenceService timeout (#265 part 2b), not the Dex `401`; the gate logged "kid present, waited 0s" and the login passed. The root cause of the `401` is not reproduced ([ruling](https://github.com/abhishekpcnair/keelson/issues/265#issuecomment-7498962718)) | 2026-12-07 | `pending-owner-run` |
| KServe ART explainer default tag is the `kserve-controller` tag (#223) | `docs/modules/kserve.md` *(integration)* | `make e2e MODULES=kserve` runs `kserve_art_default_check` (CI: the `kserve` scopes) | helm, root-app | | | | `pending-owner-run` |
| KServe controller watches Knative Services: `kserve.sh` finds no `won't watch serving.knative.dev/v1/Service` line, or after a `helm` install restarts `kserve-controller-manager` once and checks again; the `kserve InferenceService diagnostics (#265)` group on failure (#265 part 2b). Proof: 10 green `kserve:helm` runs on the final head, at least one with the restart `::warning`, and 2 green `kserve:root-app` runs with the `ok` line and no restart. Without a restarted run: cause verified in the KServe source, not reproduced | `docs/modules/kserve.md` *(integration)*, `tests/e2e/README.md` *(integration)* | `make e2e MODULES=kserve` (CI: the `kserve` scopes and `kserve:helm` dispatches) | helm, root-app | | | | `pending-owner-run` |
| Keelson `domain` in Knative's `config-domain` and KServe's `ingressDomain`; Route URL of a test Knative Service; Route `Ready` and path routing on `domain` are not checked (#164) | `docs/modules/knative.md` *(integration)*, `docs/modules/kserve.md` *(integration)*, `docs/configuration/domain-and-tls.md` *(integration)* | `tests/e2e/kserve_domain.sh` after `make e2e MODULES=kserve` (CI: the `kserve:helm` scope) | helm | | | | `pending-owner-run` |
| Upstream bump drill: step 7 (`make e2e`) and its time (#209) | `docs/upstream-bump-drill.md` *(integration)* | On a bump branch: `make kind-up && time make e2e MODULES=core` | helm | | | | `pending-owner-run` |
| Katib on the external MySQL server (#167) | `docs/modules/katib.md` | `make e2e MODULES=katib-external-db` (CI: the `katib-external-db:helm` scope) | helm | v1.37.0 | [46852256664](https://github.com/abhishekpcnair/keelson/actions/runs/46852256664) on `2b15acb`, job `release katib-external-db:helm` | 2026-12-02 | `verified` |
| The switch from bundled Katib MySQL: dump and load, and the kept `katib-mysql` PVC (#167) | `docs/modules/katib.md` | Follow `docs/modules/katib.md`, "Switching moves the trial metrics", on a cluster with bundled Katib MySQL | helm | | | | `pending-owner-run` |
| Kind lite profile: profiles scenario with Pipelines off; memory figure (#205) | `docs/quickstart-kind.md` *(integration)* | `make e2e MODULES=lite && tests/e2e/pss.sh` (CI: the `lite:helm` and `lite:root-app` scopes), plus the owner's WSL `docker stats` run for the memory figure | helm, root-app | | | | `pending-owner-run` |
| Switch an install to the renamed upstream repo, `upstream.manifestsRepo: https://github.com/kubeflow/community-distribution`: every Application shows the new repo, `Synced` and `Healthy`, and no workload Pod restarts (#201) | `docs/upgrade.md` *(integration)* | `make kind-up && tests/e2e/run.sh core --set upstream.manifestsRepo=https://github.com/kubeflow/community-distribution`; then on a fresh `make e2e MODULES=core` install, `helm -n argocd upgrade keelson charts/keelson --reuse-values --set upstream.manifestsRepo=https://github.com/kubeflow/community-distribution` (commands on #201; optional, after v0.5.0) | helm | | | | `pending-owner-run` |

### Release workflow

The `sbom` job runs after the tag is pushed, so a failure on a tag is found after that release. It is fixed by a re-run of the job, and it blocks the next stable tag only if the dry run fails too.

| Feature | Docs | Check | Install mode | Kubernetes | Last green run | Date | Status |
|---|---|---|---|---|---|---|---|
| `sbom` job: an SBOM for every image (#141), each attested, or a signed reference for an SBOM over 16 MiB (#278). On a tag: `v0.1.0` has `sbom.tar.gz` (run [46579409441](https://github.com/abhishekpcnair/keelson/actions/runs/46579409441)) | | `gh workflow run release.yaml --ref main -f sbom=true`, then a tag run with a green `sbom` job | n/a | n/a | [#278](https://github.com/abhishekpcnair/keelson/issues/278): no green tag run yet. The `v0.4.1` run [46775367687](https://github.com/abhishekpcnair/keelson/actions/runs/46775367687) failed in the attest step, before the reference change. Last green dry run: [46511667061](https://github.com/abhishekpcnair/keelson/actions/runs/46511667061) on `42a6c5b`. The `sbom=true` dry run on `integration/launch` passed on `213878a` ([47822992540](https://github.com/abhishekpcnair/keelson/actions/runs/47822992540)): 84 SBOMs in full and 1 by reference, and a second pass attested none. It stays `failing` until the `sbom` job passes on a tag | 2026-12-07 | `failing` |
| `sbom` job on the `v0.2.0`, `v0.3.0` and `v0.4.0` tags: none of these releases has `sbom.tar.gz`, and their SBOM attestations are partial. Permanent known limit, will not be fixed | | None. Do not re-run these jobs: a re-run uses the tag's workflow, fails on the same SBOM and adds duplicate attestations. Compare the release's `images.json` with the one on `v0.4.1`: `cmp` for `v0.3.0` and `v0.4.0`, the `jq` subset check for `v0.2.0` (see the README) | n/a | n/a | [#275](https://github.com/abhishekpcnair/keelson/issues/275) (a known limit, Advisor decision 2026-12-07). Runs [46627384942](https://github.com/abhishekpcnair/keelson/actions/runs/46627384942), [46700538701](https://github.com/abhishekpcnair/keelson/actions/runs/46700538701) and [46761926365](https://github.com/abhishekpcnair/keelson/actions/runs/46761926365) failed on the tag run and again on the 2026-12-07 re-run. No green run on any of the three tags, and none is expected | 2026-12-07 | `failing` |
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
| SLSA Build L3 provenance for the chart digest and the `.tgz`, from `slsa-github-generator` (#243) | `README.md` *(integration)*, `docs/design/0001-architecture.md` *(integration)*, `docs/development-factory.md` *(integration)* | `docs/release-checklist.md`, the SLSA Build L3 item: both `slsa-verifier` commands from the README on the `v0.5.0` tag, and the release's notes, prerelease flag and assets are unchanged apart from the added `.intoto.jsonl` | n/a | n/a | | | `pending-owner-run` |
| Image-list attestation (`images.json`, `--type custom`) on the chart digest (#229) | `README.md` *(integration)* | The image-list command from the README on a released tag (`0.4.1` or newer): it returns at least one attestation, and each list equals the release's `images.json`. Post the output on [#229](https://github.com/abhishekpcnair/keelson/issues/229) | n/a | n/a | | | `pending-owner-run` |

## Not checks

#185 also lists two owner-only tasks. They are not verifications, so they have no row:
make the `keelson` package on ghcr.io public, and file the upstream drafts collected on #73.
