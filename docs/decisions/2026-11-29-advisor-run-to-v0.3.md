# Advisor decisions: run to v0.3 (2026-11-29)

The owner delegated decisions to a fable-model Advisor so the build session could run autonomously to roadmap v0.3 (owner message, 2026-11-29). Owner-only actions stayed owner-only: tags, package visibility, upstream issues, licensing. This file is the record. Each decision is also posted on its issue, and the summary is in #73.


Facts marked **[verified]** were checked in `.cache/upstream/26.10.0`, the repo, or the upstream source. Facts marked **[unverified]** must be proven by the builder before they are relied on.

Standing rule for every item: Kind can't run in the session, so no feature below has e2e proof when it merges. Each one adds its commands to the owner's e2e hand-off list, and its docs say "not yet verified end to end" until that run passes.

## 1. ADR 0007, external object store (#38)

**Decision: accept ADR 0007 with option 5, amended in three ways. Option 2 is rejected, not kept as a fallback. #38 is implementable for v0.1.0, behind a proof gate.**

Reason: the spike facts hold **[verified]**: `sync.py` fixes the bucket (`mlpipeline`), the endpoint (`<host>.kubeflow<domain>:9000`) and calls `iam.create_access_key`; the SeaweedFS README documents `remote.configure` and `filer.remote.gateway` for S3, Azure Blob and GCS. Option 5 leaves Pipelines untouched. Option 2 deletes an upstream controller and re-states its logic, which is the larger bend of "wrap, don't copy".

Amendments (edit the ADR, set `Status: accepted`):
1. **Sidecar patch, not a new Deployment and Job.** Upstream's `seaweedfs` NetworkPolicy lets same-namespace pods reach port 8333 only **[verified]**, so a separate pod can't reach the filer or master. ADR 0004 also forbids Keelson-authored workloads. Add one container to upstream's `seaweedfs` Deployment by patch (rule-4 header). It runs `remote.configure` and then the sync process, over localhost.
2. **Narrow R5 exception** (this bends R5's letter, not hard rule 2): a patch may carry an `image:` only when the string is byte-identical to an image in the unpatched build of the same module. `check_rules.py` and `make kustomize-check` enforce it; `list_images.py` already fails on a new image. No other patch gets this.
3. **Honest name.** The local SeaweedFS volume stays the primary copy, so this is not an external store. `storage.objectStore` keeps one value, `bundled`. Design goal 7 gets a caveat: "v0.1 copies artifacts to a remote store; a true external store waits for upstream (ADR 0007, option 1)". This changes a design goal's wording; I am doing so under the delegation.

Values shape:
```yaml
storage:
  objectStore: bundled            # only value in v0.1.0
  remoteSync:
    enabled: false
    type: s3                      # s3 | azure   (gcs later: it needs a mounted credentials file)
    bucket: ""                    # existing bucket or container; Keelson never creates it
    s3: { endpoint: "", region: "" }
    secretRef: { name: "", accessKeyKey: accesskey, secretKeyKey: secretkey }   # Secret in kubeflow; azure: account name and key
```

Builder must-haves, in order:
- **Proof gate before the plan.** Download the `weed` binary at the pinned version (4.51, checksum verified, scratchpad only, never committed). Run two local instances and record the transcript on #38. Prove: (a) sync of a bucket that already exists and holds objects, (b) resume after a restart, (c) what a local delete does remotely. **[unverified]**: whether `filer.remote.gateway -createBucketAt` picks up the pre-existing `mlpipeline` bucket. Prefer `remote.mount` of the user's bucket onto `/buckets/mlpipeline` plus `filer.remote.sync`, because it honours `bucket` and needs no create-bucket right; use the README's gateway if that fails. If neither works, stop: #38 moves to v0.2 and v0.1.0 ships without it.
- Credentials reach the sidecar only as env from `secretRef` (rule 6). No Secret is rendered.
- `make kustomize-check` builds the patched module and asserts the sidecar image equals upstream's.
- e2e on Kind (`MODULES=remote-sync`): a second SeaweedFS (same pinned image, test fixture only) is the remote; run the sample pipeline; assert the artifact appears remotely and again after a `seaweedfs` pod restart. Azure is not tested in CI; it goes on the AKS manual checklist.
- Docs: volume size still matters; the remote copy lags; lifecycle deletes propagate; restore is a manual procedure marked untested, with the warning that per-namespace IAM keys are not restored **[unverified]**.
- If the owner's e2e run fails on this and the fix isn't small, revert the merge. It must not block the tag.
- Draft the option-1 upstream proposal for `kubeflow/pipelines` in #73. The owner files it.

ADR: 0007, accepted, amended as above. Design §18 Q4 is resolved by it (Azure Blob through `type: azure`).

## 2. Kyverno: #67, #114, ADR 0006

**Decision: drop Kyverno from v0.1.0, and from the run to v0.3. Accept ADR 0006 as written. Close #67 as not planned.**

Reason: design goal 5 and §16 keep Kyverno only "if #67 needs it". Decision 1 removes that need, and the spike shows the copy would not have worked anyway. ADR 0006's own decision 1 says v0.1 does not ship the oidc-client copy; its option C needs a Kind proof of namespaced RBAC that the session can't run. Installing an admission controller to save one `kubectl` step is poor value.

Builder:
- Merge PR #125 with `Status: accepted` and one added line: "Kyverno is not installed by Keelson through v0.3; option C needs a new plan after that."
- Close #67 (not planned, link ADR 0007). Move #114 off v0.1.0 to the backlog, no milestone, and keep `needs-adr` off (the ADR exists).
- One docs PR: remove `policy` from the design §5.3 sketch, the wave -40 row in §6, and "+ Kyverno" in §16; rewrite §9 and goal 5 to "no Kyverno in v0.1 to v0.3"; make the schema reject `policy` (drop the placeholder); fix the mentions in `docs/argocd.md`, `docs/configuration/authentication.md` and `docs/backlog.md`.
- ADR 0005 stays accepted. Amend it: the Kyverno row becomes "not used"; first use is MLflow (item 10). The `helm` engine work moves to v0.3.

## 3. #141

- **Item 1 (module set, timeout):** the SBOM set is every image the released chart can reference, not the defaults. Add `hack/release-values.yaml` that enables every module and every `workspaces.kinds` entry; `list_images.py` and the release workflow use it. Set `timeout-minutes: 120` and parallel 6. Run one `sbom=true` dry run on the release PR and record the time in the PR.
- **Item 2 (notebook images):** no. notebooks-v1 is not offered, so `spawner_ui_config.yaml` is never deployed; WorkspaceKind image options are already listed **[verified in `list_images.py`]**. Document that in the script's docstring and close the item.
- **Item 3 (digest):** yes. Resolve each tag to its `linux/amd64` manifest digest at release time, scan `repo@digest`, and write the tag-to-digest map into `images.json`. Images already pinned by digest are used as they are. amd64 only (ARM64 is a non-goal). Use a tool already on the runner; add no new unpinned tool.
- **Item 6 (prerelease test):** no extra prerelease tag. Add `--clobber` to `gh release upload`, and a line in `docs/release-checklist.md`: if the `sbom` job fails on a tag, re-run the failed job.

One PR for items 1 to 3 and 6 (they share `release.yaml`). Then close #141. No ADR.

## 4. #33, Profile health check

**Decision: close as not planned.** The controller at `kubeflow/dashboard` `v2.0.1` writes the condition with `r.Update` while the CRD has the status subresource, and never sets `ProfileSucceed` **[verified in upstream source and the CRD]**. A check would never fire, and the approved plan already said to close in that case.

Builder: add one row to `docs/argocd.md` ("no Profile health check, and why"); add a `docs/backlog.md` entry "reopen when upstream persists Profile conditions", checked at each upstream bump; put the Stage B draft in #73 for the owner to file. No ADR.

## 5. #40, PostgreSQL

**Decision: stays blocked on upstream. Remove it from milestone v0.2; no milestone, label `blocked-upstream`.** `env/cert-manager/` has no PostgreSQL variant at 26.10.0 **[verified]**. Options 2 and 3 copy about 150 lines of upstream patches. `/upstream-bump` checks for a `cert-manager` PostgreSQL env at each new tag. The upstream draft stays in #73. No ADR.

## 6. Merged plan deviations (PR #155)

**Decision: ratify all three. No changes required.**
- **#23:** wave -55 is correct (the Certificate lives in `istio-system`, after `istio-namespace` at -80). Both engine rules are recorded as ADR 0004 amendments **[verified in the ADR]**.
- **#66:** `source.context` is recorded in ADR 0004 point 3. It never enables a component, which is the right limit.
- **#39:** the additions are checks and tooling only.

Condition: the four e2e command lines in PR #155 stay on the hand-off list and gate the v0.1.0 tag.

## 7. New issues

| Issue | When | Approach |
|---|---|---|
| #143 | v0.1.0 (reopen; it was closed with only a workaround) | Docs only, option 1: `docs/quickstart-kind.md` installs through a root Application, as `docs/argocd.md` already recommends. Plain `helm install` stays as a short alternative with the sidecar workaround. Option 2 (chart renders a root Application) is not for this run; it needs an ADR. |
| #145 | v0.1.0, part 1 only | `hack/kind-up.sh` prints `describe pod` and recent events on a failed rollout and writes them to `.cache/e2e/diagnostics/`. No fix until a failure gives evidence. |
| #146 | v0.2 | Read-only spike first, from `kubeflow/pipelines` 2.18.0 and ML Metadata source: which TLS options the API server, cache server and MLMD accept for MySQL. If all three can, add `database.external.tls` with a CA `secretRef` (patches with headers). If one can't, draft an upstream issue for the owner and keep the documented limit. |
| #148 | v0.1.0 | As the issue says: `not.pattern` on both keys, two reject cases, `make values-ref`, one docs sentence. |
| #150 | v0.2 | A headed patch on `cert-manager`: pod label `azure.workload.identity/use: "true"` and the ServiceAccount client-ID annotation, from a new `tls.acme.dns01.azureDNS.workloadIdentity` key. Golden and `kustomize-check` only; AKS manual checklist. |

#148 and #145 part 1 are plan-approved by this decision if the plan matches the row. The others need a plan and an Advisor approval. No ADRs.

## 8. v0.1.0 release

**Decision: yes. The session may cut and merge the release commit (CHANGELOG, chart `0.1.0`). The owner tags.**

Amendment (#202): superseded for later releases. The maintainer merges the release PR and tags, each with their own sign-off (`docs/release-checklist.md`). The v0.1.0 release PR (#175) merged before this rule.

Must be true first:
1. Items 1 (or #38 moved to v0.2 by its gate), 2, 3, 4, #143, #145 part 1 and #148 are merged; #42 part 3 is merged or moved with #38.
2. `make verify` is green on the head; milestone v0.1.0 has no open issue.
3. The `release.yaml` dry run with `sbom=true` is green on the release PR.
4. ADRs 0006 and 0007 say `accepted`; the design doc matches items 1 and 2.
5. The release PR body and #73 carry a "do not tag until" list: every e2e command (PR #155's four, plus `remote-sync`), the AKS manual checklist, and "set the ghcr package public".

After the merge, **`main` is frozen** except for v0.1.0 fixes until the owner tags. v0.2 is built on `integration/v0.2` and v0.3 on `integration/v0.3`. Their release PRs are opened but not merged until the earlier tag exists.

## 9. v0.2 scope and sourcing

**Decision:** v0.2 is KServe with Knative, Katib, Trainer, the deployKF converter, #146 and #150. Spark stays v0.4+ and Hub stays v0.3, as §16 says.

| Module | Path at 26.10.0 **[all build, verified]** | Namespace | Wave | dependsOn |
|---|---|---|---|---|
| `knative-serving` | `common/knative/knative-serving/overlays/gateways` | `knative-serving`, `istio-system` | 30 | istio, cert-manager-kubeflow |
| `cluster-local-gateway` | `common/istio/cluster-local-gateway/base` | `istio-system` | 30 | istio |
| `kserve` | `applications/kserve/kserve` | `kserve` | 40 | knative-serving, cluster-local-gateway, cert-manager-kubeflow |
| `kserve-ui` | `applications/kserve/kserve-ui` | `kserve` | 45 | kserve, dashboard |
| `katib` | `applications/katib/upstream/installs/katib-with-kubeflow` | `kubeflow` | 40 | dashboard, cert-manager-kubeflow |
| `trainer` | `applications/trainer/overlays` | `kubeflow-system` (made by `kubeflow-namespace`) | 40 | kubeflow-namespace |

- **Knative is its own module**, and so is `cluster-local-gateway`. It is required: Knative's `knative-local-gateway` Service selects the `cluster-local-gateway` pods **[verified]**. Knative Eventing is not offered.
- **All six are opt-in (`defaultEnabled: false`).** This departs from principle 6 (upstream's example enables them). Reason: an upgrade from v0.1 must not add six Applications, and Kind can't hold them all. Record it in **ADR 0008 (accepted): "Add-on modules are opt-in"**.
- No engine change for dependencies: enabling `kserve` without its two dependencies fails at render and names them. The docs give the three-line snippet.
- All Kustomize sources (ADR 0002). Record `upstreamHelmChart` where a draft exists.
- One issue and branch per module, each with a golden scenario, `kustomize-check`, a `namespaces:` list, a smoke test script and a docs page. e2e runs one module at a time (`MODULES=kserve`), never all together.
- **The deployKF converter stays in v0.2.** It is plain Python with unit tests and needs no cluster. Write fixtures by hand. Copy no deployKF code or sample files; if copying seems needed, stop and queue it for the owner (licensing is owner-only). The docs must not call Keelson deployKF's successor (§17).

## 10. v0.3 scope and sourcing

**MLflow source: acceptable under ADR 0005.** The MLflow project publishes its own chart at `oci://ghcr.io/mlflow/charts/mlflow`; chart version equals the MLflow version, the default image is `ghcr.io/mlflow/mlflow:v<version>-full`, and release candidates publish no chart (from `charts/README.md` and `Chart.yaml` in `mlflow/mlflow`, where master shows `3.18.0`). **[unverified]**: the newest published version. The builder runs `helm show chart oci://ghcr.io/mlflow/charts/mlflow --version <x>` and pins that exact version. If ghcr.io can't be reached from the session, stop and ask the owner; do not pin a guessed version. `mlflow.org` is outside the session's allowed network, so its docs page was not read.

Builder constraints for MLflow:
- Amend ADR 0005: add the row `ghcr.io/mlflow/charts` / `mlflow`, and the OCI form (`repoURL` without `oci://`, as in ADR 0004). The `helm` engine work, R1/R2/R5 for chart sources and the `upstream_watch.py` chart check land in the first PR (ADR 0005 point 6).
- **ADR 0009 (accepted): "Per-profile module instances".** One Application per profile that sets `profiles[].mlflow.enabled: true`, destination the profile namespace, named `mlflow-<profile>`. It is opt-in per profile.
- No `image` key in `valuesObject`. Defaults are SQLite and a PVC, labelled not for production. Production takes the backend URI through the chart's `backendStoreUriFrom.secretKeyRef` and S3 keys through env `secretKeyRef`, from user Secrets in the profile namespace.
- SSO: a `keelson` component renders a `VirtualService` on `kubeflow-gateway` at `/mlflow/<profile>/`. Requests pass oauth2-proxy at the gateway, and the profile's existing `AuthorizationPolicy`s decide access. Keelson adds no second auth layer. **[unverified]**: the chart's static-prefix and `allowed_hosts` values; if MLflow can't be served under a path prefix with chart values alone, stop and return to the Advisor.

**Hub:**
- `model-catalog`: module on `applications/hub/overlays/model-catalog`, namespace `kubeflow`, opt-in.
- `model-registry`: **Kustomize source on upstream's overlay with a namespace override, not a `keelson` component** (a component would re-author workloads). Source `applications/hub/overlays/model-registry`, ArgoCD `kustomize.namespace: <profile>`, plus headed JSON6902 patches that replace upstream's four hard-coded `kubeflow-user-example-com` hosts. `kustomize-check` guards them.
- **One instance only in v0.3**, in the profile named by `hub.modelRegistry.profile` (render fails if it isn't in `profiles[]`). The overlay ships three ClusterRoleBindings whose subject is one namespace's ServiceAccount **[verified]**, and fixed gateway routes (`/model-registry/`, `/api/model_registry/`) **[verified]**, so several instances would collide. Draft an upstream issue for per-namespace instances; the owner files it.
- The bundled PostgreSQL and its literal Secret are upstream's; label them not for production.

## 11. Other blockers and risks

1. **No e2e in the session** is the main risk. Three unproven milestones will stack. Keep each issue's merge a `--no-ff` merge so it can be reverted alone, and keep the hand-off list current in #73 after every merge.
2. **Rule 5:** the owner's "one milestone PR" decision is extended to v0.2 and v0.3. This bends rule 5 for packaging only: one branch, one cold review and one `--no-ff` merge per issue stay mandatory.
3. **Rule 7:** this document approves approaches. Each plan still needs an Advisor approval comment before `plan-approved`, except where an item says otherwise.
4. **Owner-only queue** (keep in #73): tag v0.1.0, v0.2.0, v0.3.0; ghcr package visibility; the upstream drafts (Pipelines external store, Profile conditions, PostgreSQL overlay, Model Registry instances, auth secrets, dashboard menu, WorkspaceKinds overlay); any NOTICE or licence question.
5. **Upstream bump:** if `upstream-watch` opens a bump during the run, triage it only. No bump inside a milestone.
6. **Stop conditions:** return to the Advisor when a proof gate fails (item 1, MLflow prefix), when a module needs a patch over about 40 lines or a re-stated upstream object, or when any change would add an image, a new source repo outside the two named here, or a Keelson-authored workload.
7. Dependabot PRs #153 and #154 may merge when `verify` and the release dry run are green.

## ADR summary

| ADR | Action | Status |
|---|---|---|
| 0005 | Amend: Kyverno row unused; add the MLflow OCI row (v0.3) | accepted |
| 0006 | Merge PR #125, add one line | accepted |
| 0007 | Amend (sidecar patch, R5 exception, `remoteSync` naming) | accepted |
| 0008 | New: add-on modules are opt-in (v0.2) | accepted |
| 0009 | New: per-profile module instances (v0.3, MLflow) | accepted |

## Amendment to item 9 (Advisor, 2026-11-29, issue #156)
- `cluster-local-gateway` is wave **29** (not 30), so `knative-serving` (wave 30) can list it in `dependsOn`.
- `knative-serving.dependsOn`: istio, cert-manager-kubeflow, kubeflow-istio-resources, cluster-local-gateway.
- `kserve` still lists both `knative-serving` and `cluster-local-gateway`.

## Amendments (Advisor, 2026-11-29, issues #146, #159, #160, #171)
- **#159 / item 9:** `trainer.dependsOn` is `[kubeflow-namespace, istio]`. Upstream's `trainer-webhook` NetworkPolicy selects `service.istio.io/canonical-name: trainer`, which only the Istio injector sets **[verified]**. Wave stays 40. No golden diff expected; one new reject case; smoke test asserts the label.
- **#146 / items 7 and 9:** not built. ML Metadata 1.14.0 (Connector/C v3.0.8 on BoringSSL) fails the host-name check for every certificate, and without the check it falls back to plain text when the server offers no TLS (`my_auth.c:188-204`) **[verified by reading the source; not run]**. Docs-only limit, two upstream drafts in #73 (owner files), issue stays open with `blocked-upstream`, no milestone, `plan-approved` removed after the docs merge. Does not gate the v0.2 tag.
- **#160:** PR 1 size (1180 lines without golden output) accepted as is, no split, not a precedent. Merge `integration/v0.2` into the branch and re-run `make golden` and `make verify` first.
- **#171:** plan-approved by reference to the #160 plan and Advisor comment, with six amendments (output path `auth.dex.connectors[]`, `dex-connector-<id>` for the two rejected Secret names, size estimate before the build with a stop line).

## Amendments (Advisor, 2026-11-29, second round: issues #159, #171, #146, #73)
- **#159 (narrows ruling 4 of comment 7263006467):** `tests/e2e/trainer.sh` step 0b follows the `pipelines.sh` pattern. With `E2E_INSTALL=helm` it restarts `deployment/kubeflow-trainer-controller-manager` once when the pod lacks `service.istio.io/canonical-name=trainer`, then re-checks and fails if the label is still missing. Under `root-app`, or with `E2E_INSTALL` unset, it fails. It never restarts `jobset-controller-manager`; the caBundle wait stays a failure. No change to `pipelines.sh`, `lib.sh` or user docs; update the script header and `tests/e2e/README.md:88`. Reviewer checks that one diff. Comment: https://github.com/abhishekpcnair/keelson/issues/159#issuecomment-7264011968
- **#171:** size accepted at `4b0f7cd` (1221 added lines without golden output: converter 349, guide 140, tests 102, fixtures 628, other 2). No split, not a precedent. The ~350 converter line held (349); the quarter-over-estimate lines did not (converter 349 against 300, guide 140 against 125) after the review fixes, and this was not reported as such. Freeze: no more converter or guide lines except wrong-output or secret-leak fixes. PR body carries the table and the two deviations. Follow-up backlog issue: split the 762-line script into a package before the next feature. The next issue that plans over 400 lines splits in the plan. Comment: https://github.com/abhishekpcnair/keelson/issues/171#issuecomment-7264015098
- **#146 / #73:** the two upstream drafts (google/ml-metadata, kubeflow/pipelines; both "not reproduced; from reading source") and the optional owner check are in #73: https://github.com/abhishekpcnair/keelson/issues/73#issuecomment-7264021592. Draft (a) asks to add and document `--mysql_config_ssl*` flags, because ML Metadata `v1.14.0` has none **[verified in `metadata_store_server_main.cc:315-331`]**. #146 ships in v0.2 as a documented limit, not as a feature; release notes must not list MySQL TLS as a feature. The `Co-Authored-By` trailer on `cc1acb2` does not block the merge; no force-push; tell the owner in #73. Comment: https://github.com/abhishekpcnair/keelson/issues/146#issuecomment-7264023489

## Later rulings (Advisor, 2026-11-29)
Each is posted on its issue or PR. This list is the record.
- **#162 (Hub) size:** 820 lines without golden output, accepted as is. Most of it is guards that the amendments required. Merged into `integration/v0.3`.
- **#141 Kind image:** the SBOM set leaves out `platform: kind` (upstream's `docker.io/bitnamisecure/kubectl:latest`). It has a guard test, a quickstart sentence and a backlog row. The upstream draft goes to #73.
- **v0.1.0 release gate (#175):** merge after CI. The `sbom=true` dry run moves to the owner's do-not-tag list. ADR 0007 is accepted as amended before the merge.
- **#159 restart:** `trainer.sh` copies the `pipelines.sh` pattern. It restarts only the Trainer controller, and only under `E2E_INSTALL=helm`. It never restarts JobSet.
- **#171 size:** 1221 lines without golden output, accepted as is and not a precedent. The converter and the guide are frozen except for fixes. A backlog issue covers splitting the script into a package.
- **#146:** ships in v0.2 as a documented limit, not as a feature. Release notes list it as a known limit, never as "MySQL over TLS".
