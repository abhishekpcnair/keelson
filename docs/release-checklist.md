# Release checklist

## Rows that are not verified

The [verification ledger](verification.md) has one row per feature or check, and says whether an e2e run has proven it.

A stable tag (for example `v0.4.0`) needs all of this:

- **A green release matrix.** Every scope of the e2e release matrix passed in CI on the tree the tag points at. A green matrix row counts the same as a run on the owner's machine. A run on the owner's machine counts only with `E2E_PROOF=1 make e2e ...`, or when its transcript shows the `image cache: off` line (see [How to update a row](verification.md#how-to-update-a-row)).
- **`verified` rows for what the matrix covers.** Each ledger row whose check is a matrix scope is `verified`, with that run or a newer one.
- **No hidden gaps.** Every other row of the Kind tables and the Release workflow table that is `pending-owner-run` or `failing` is listed in the release notes, with a link to the ledger. Its docs say "not yet verified end to end" (`make verify`, rule V1), and no page calls the feature tested.
- **Known defects are named.** A `failing` row links an issue (open, or closed as a known limit), and the release notes list it under known issues. A row may be `failing` at a stable tag in two cases only. Its test asserts the defect, so the matrix is still green: today, Workspaces access for groups (#260). Or it is about an artifact of an earlier release: today, the missing SBOM archives and partial SBOM attestations of `v0.2.0`, `v0.3.0` and `v0.4.0`, a permanent known limit (#275).
- **A current ledger.** Every e2e run since the last tag has updated its row.

A release ships as a `-beta.N` tag, for example `v0.5.0-beta.1`, when a module or install path it adds has no scope in the release matrix, or that scope has not passed on the release tree. The release notes of the beta tag list the missing scopes.

The AKS, Scheduled workflows and After a tag tables are exempt: they run after a release (Advisor decision on #185).

History: the first text of this rule asked for every row of the Kind tables and the Release workflow table to be `verified`. `v0.1.0`, `v0.2.0` and `v0.3.0` (2026-12-01) shipped as stable tags with rows still `pending-owner-run`, so they did not meet that text. Each had green CI e2e and laptop runs on its release tree (#249), and `v0.2.0` and `v0.3.0` had a green release matrix. The tags stay as they are. The rule above replaces the first text from `v0.4.0` on (Advisor decision on #194, 2026-12-01). Only the owner can make an exception.

## Sign-off (every release)

Since 2026-12-16 an agent may merge the release PR, and the `tag-release` workflow tags it (owner decision, [2026-12-16](decisions/2026-12-16-agents-merge-and-tag.md)). The owner's standing decision is the sign-off. An agent merges the release PR only after every "Before the tag" box below.

A maintainer who merges the release PR themselves can still add their own `Signed-off-by:` line in GitHub's merge dialog.

Merge the release PR last, after every "Before the tag" box below: the merge makes the tag (see "Tag (last step)").

## Prereleases (alpha, beta)

Before the tag:
- [ ] `main` CI green: verify, and the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`). The run on `main` may use the ArgoCD image cache (#250), so it is not cold proof; the cold proof is the release matrix below
- [ ] The e2e release matrix is green on the release PR's merge result, or by hand on the tagged commit if the base moved (`tests/e2e/README.md`, "Release matrix"). Add the `e2e-release` label to the release PR; it runs the default scopes of the release branch. If the base branch changed after that run, run the matrix again on the merged commit by hand, with the same scopes: `gh workflow run e2e.yaml --ref main -f scopes='<JSON list>'`. This is the release's e2e gate. The matrix runs cold: it never uses the ArgoCD image cache, and its `make kind-up` log says `image cache: off (cold run)` (#250). `profiles:helm` includes `groups.sh`: check its `comma-caveat` line against `docs/configuration/profiles.md`
- [ ] The `release` workflow dry run is green on the latest commit that touched it (it runs on pull requests, and with `gh workflow run release.yaml --ref main`)
- [ ] Support matrix is current (`docs/support-matrix.md`)
- [ ] `MAINTENANCE.md` status line reviewed and its date updated
- [ ] The release notes list every ledger row that is not `verified` ([Rows that are not verified](#rows-that-are-not-verified))
- [ ] Update `docs/comparison.md`: the Maintenance and Supply chain rows, and the "As of" date

After the first push of a new package (one time only):
- [ ] On GitHub, set the `keelson` package on ghcr.io to **public** (the repository's Packages settings). A first push creates a private package, and anonymous `helm install` and the component Applications (ADR 0004) fail with 401 or 403 until it's public.

After every release:
- [ ] Pull the chart without logging in: `helm pull oci://ghcr.io/<owner>/charts/keelson --version <version>`
- [ ] Verify the signature with the GitHub OIDC identity (see the README), and check that the image list attestation is present
- [ ] Verify the build provenance of the chart on ghcr.io and of the `.tgz` on the GitHub release with `gh attestation verify` (see the README). The dry run does not attest, so only a tag checks this: record the result on #185. If a provenance step fails, re-run the failed job (`gh run rerun <run-id> --failed`). The chart is then already public and signed, but the GitHub release is not made yet. A re-run packs, pushes, signs and attests the chart again, so the tag may move to a new digest. That digest gets its own signature and attestations, so the verify commands still pass
- [ ] The GitHub release is marked as a prerelease, and its notes are the `CHANGELOG.md` section
- [ ] `helm show chart oci://ghcr.io/<owner>/charts/keelson --version <version> | grep artifacthub.io` shows the Artifact Hub annotations ([Artifact Hub listing](artifacthub.md)). Once the repository is registered, the Artifact Hub page shows the version and "Signed". Not yet verified end to end

## Minor and major releases

Before the tag:
- [ ] The e2e release matrix is green on the release PR's merge result, or by hand on the tagged commit if the base moved (see Prereleases)
- [ ] Every ledger row that a release matrix scope covers is `verified` with that run ([verification ledger](verification.md)). If a new module has no green scope, tag a `-beta.N` prerelease instead ([Rows that are not verified](#rows-that-are-not-verified))
- [ ] The release notes list every other row of the Kind tables and the Release workflow table that is `pending-owner-run` or `failing`, and each `failing` row links an open issue
- [ ] Flux engine, experimental ([ADR 0012](adr/0012-flux-engine.md), point 14). The release matrix has `core:helm@flux`, `profiles:helm@flux` and `tls:helm@flux`, and a second `profiles:helm@flux` run is green on the same tree. `core:helm@flux` is in no default list, so start it by hand. Start a large matrix in two or three batches: 28 cold jobs at once hit the download limit of `public.ecr.aws`
- [ ] Flux: read the Flux checks in those job logs, not only the job result. Each check script prints its own result lines: the `dependsOn` order, data safety (`0 lost or replaced`), the profile added later, the ignored fields, the upgrade order and the two guards. Put the run links for each acceptance line of ADR 0012 point 14 in the release PR
- [ ] Flux: the Flux rows of the ledger name a run on this tree, and the "What is proven" tables of `docs/flux.md` still match them and still say what no run has shown
- [ ] ArgoCD output: run `make argo-freeze` against the last release tag (`tests/argo-freeze/BASELINE`) and paste its output in the release PR. It is not part of `make verify` since `v0.6.0` (#401). It must pass unless the release changes ArgoCD output on purpose, as an upstream bump does. Then say so in the release PR, and the goldens are the gate
- [ ] The `sbom` dry run is green: `gh workflow run release.yaml --ref main -f sbom=true`. Record its time (the step summary) in the release PR. The job limit is 120 minutes
- [ ] Copy the `REFERENCE:` lines of that dry run (the step summary) into the release's changelog section, under known limits. Each one is an SBOM over 16 MiB that gets a signed reference, not a full attestation (#278). A new name on that list needs a look: is the image new, or did an SBOM grow?
- [ ] `images.json` `unpublished` lists only images that have an entry in `hack/unpublished_images.py` with its own issue and an Advisor approval (today: #179). Read the `NOTE` lines in the `publish` job log: a `published now` note means its entry in `hack/unpublished_images.py` can go
- [ ] `images.json` `config` lists the KServe `storage-initializer`, `agent` and `router` images, and `art-explainer` at the KServe controller tag, and the Knative, Katib, Pipelines and cert-manager config images (#180, #222, #223)
- [ ] `MAINTENANCE.md` status line reviewed and its date updated

After the release:
- [ ] Set `tests/argo-freeze/BASELINE` to the new tag in the first commit after the tag, so the next `make argo-freeze` compares with this release (#401)
- [ ] Flux: follow `docs/flux.md` on a new Kind cluster with the published chart, and update its ledger row. `helm install` from the registry can run only after the release
- [ ] The `sbom` job is green and `sbom.tar.gz` is attached to the release. The job attaches the archive before it attests, so the archive can be attached while the job is red. The job is green only when every SBOM is attested in full or referenced. An SBOM over 16 MiB gets a signed reference (its sha256 and download URL), and the job uploads that file to the release before it attests (#278). If the `sbom` job fails on a tag, re-run the failed job (`gh run rerun <run-id> --failed`). The upload uses `--clobber`, so a re-run replaces the archive. Before a re-run, read the job log under each `FAIL sbom:` line: syft's exit code (137 means it was killed, often out of memory), its stderr tail and `df` of the temp disk
- [ ] cosign errors from Rekor or Fulcio (a 5xx or a timeout) are retried: 5 tries for each call, 10 to 80 s apart (#278). After 3 SBOMs fail in a row, the job stops attesting. Before a re-run, read the `cosign: giving up` lines, and each `FAIL attest:` line in the step summary: the file, its size in bytes and the last error. A 4xx error, such as 413, is not retried, and a re-run does not fix it. The retry and the give-up after 5 tries ran against the real Rekor on the `v0.4.1` tag (run [46775367687](https://github.com/abhishekpcnair/keelson/actions/runs/46775367687), status 502). Not yet verified end to end: a retry that then succeeds, and the format of Fulcio errors
- [ ] SLSA Build L3 provenance (#243), from `0.5.0`: the jobs `provenance-chart-archive`, `provenance-chart-archive-upload` and `provenance-chart-oci` are green. Run both `slsa-verifier` commands from the README (`slsa-verifier` `v2.7.1`) and the L2 `gh attestation verify` and `cosign verify` commands. Check that the release notes, the prerelease flag and the earlier assets did not change: the only new asset is `keelson-<version>.tgz.intoto.jsonl`. Record the result on #185 and #243. If a generator job fails, re-run the failed jobs once (`gh run rerun <run-id> --failed`). If it still fails, do not re-tag and do not attest by hand: the release is L2, a docs PR sets its README row to L2, and a new issue covers the fallback (a reusable release workflow in this repository with `actions/attest-build-provenance` pinned by SHA)
- [ ] `cosign verify-attestation --type cyclonedx` and `--type https://in-toto.io/attestation/reference/v0.1` on the chart pass (see the README). The count of attestations, cyclonedx plus reference, is the number of unique images in `images.json` (`modules`). A re-run skips the SBOMs that are already attested, so the count normally stays the same, except for references. syft writes a random serial number and a timestamp into each SBOM, so each re-run adds one reference and one `sbom-ref-*` asset for each SBOM over 16 MiB. The count can then exceed the unique image count. A release made before this fix (#278) may have duplicates from a re-run
- [ ] The image-list command from the README for this release's type (`--type https://abhishekpcnair.github.io/keelson/attestation/image-list/v1` after `0.5.1`) returns at least one attestation, and each list equals the release's `images.json`. `--type custom` finds none on such a release
- [ ] AKS manual test with the `aks-entra-external` scenario. It is a post-release check, not a gate for the tag; open an issue for a failure:
  - [ ] Fresh AKS cluster, existing ArgoCD, `helm install` of the released chart
  - [ ] Groups (#66): add a profile with `groups` and `auth.serviceAccountIssuers` from the AKS OIDC issuer (`docs/guides/aks.md` section 8). Log in with Entra ID as a member of that group and open Workspaces in the namespace
  - [ ] Create a workspace; run the sample pipeline; artifacts land in the bundled SeaweedFS (bucket `mlpipeline`). The copy to Azure Blob waits for #38.
  - [ ] Upgrade from the previous minor release: Applications return to Healthy without manual steps. On Kind, the `upgrade:root-app` scope of the release matrix tests this before the tag ([Upgrade test](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/README.md#upgrade-test-191))
  - [ ] Let's Encrypt staging issuance (#23): `tls.issuer: letsencrypt`, `acme.server: staging`, Azure DNS. The `Certificate` `keelson-tls` gets Ready, and `curl -k https://<domain>/` shows a certificate from the staging CA. CI can't test this: it has no public DNS
  - [ ] Let's Encrypt with Workload Identity (#150): `tls.acme.dns01.azureDNS.workloadIdentity` on a cluster with `--enable-workload-identity`. The controller pod has `AZURE_FEDERATED_TOKEN_FILE`, and the `Certificate` `keelson-tls` gets Ready. Not yet verified end to end
  - [ ] JWT check at the local gateway (#172): `modules.knative-serving` and `modules.cluster-local-gateway` on, `auth.clusterLocalGateway.requireJwt: true`, `auth.serviceAccountIssuers` from the AKS OIDC issuer. `kubectl -n istio-system port-forward svc/cluster-local-gateway 8081:80`; `curl -s -o /dev/null -w '%{http_code}' -H 'Host: x.y.svc.cluster.local' localhost:8081/` prints 403, and with `-H "Authorization: Bearer $(kubectl -n kubeflow-user-example-com create token default-editor)"` it does not
  - [ ] ArgoCD SSO (#215): follow `docs/guides/argocd-sso.md` with Entra ID; `argocd login <host> --sso`; a `platform-admins` member syncs the root Application; a `kubeflow-ops` member can sync `keelson/dex` but not delete it. When it passes, remove the "Not yet verified end to end" note from the guide

Other checks:
- [ ] `main` CI green: verify, the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`), upstream-watch shows no pending bump older than four weeks
- [ ] Support matrix updated (`docs/support-matrix.md`)
- [ ] Update `docs/comparison.md`: the Maintenance and Supply chain rows, and the "As of" date
- [ ] Release notes: upstream version, breaking changes, migration notes

## Tag (last step, after every "Before the tag" box)

Merging the release pull request makes the tag (#328). The `tag-release` workflow waits for the merge commit's `ci` and `e2e` runs on `main`. When they pass, it tags the commit `v<version>`, from `charts/keelson/Chart.yaml`, and starts the `release` workflow on the tag. It tags only the release commit: the commit whose Chart.yaml version differs from its first parent's. It fails when `CHANGELOG.md` has no `## v<version>` section, or when `ci` or `e2e` failed on that commit. The `e2e` run of a push to `main` has the Kind job and the Flux scopes `profiles:helm@flux` and `tls:helm@flux` (#395), so all three must pass on the release commit before it is tagged.

If `ci` or `e2e` failed on the release commit, re-run it. When it passes, the workflow tags the commit. To check the gate by hand, run `gh workflow run tag-release.yaml --ref main -f sha=<release-commit> -f dry_run=true`, then the same with `-f dry_run=false`. A manual run skips the "differs from its first parent" check, so pass the release commit itself. Watch the `release` run on the tag.

A maintainer can still tag by hand. A tag push publishes too:

```sh
git fetch origin
git tag -s v<version> <merge-commit> -m "Release v<version>"
git tag -v v<version>   # shows a good signature from your key
git push origin v<version>
```
