# Release checklist

## Prereleases (alpha, beta)

Before the tag:
- [ ] `main` CI green: verify, and the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`). The run on `main` may use the ArgoCD image cache (#250), so it is not cold proof; the cold proof is the release matrix below
- [ ] The e2e release matrix is green on the release PR's merge result, or by hand on the tagged commit if the base moved (`tests/e2e/README.md`, "Release matrix"). Add the `e2e-release` label to the release PR; it runs the default scopes of the release branch. If the base branch changed after that run, run the matrix again on the merged commit by hand, with the same scopes: `gh workflow run e2e.yaml --ref main -f scopes='<JSON list>'`. This is the release's e2e gate. The matrix runs cold: it never uses the ArgoCD image cache, and its `make kind-up` log says `image cache: off (cold run)` (#250). `profiles:helm` includes `groups.sh`: check its `comma-caveat` line against `docs/configuration/profiles.md`
- [ ] The `release` workflow dry run is green on the latest commit that touched it (it runs on pull requests, and with `gh workflow run release.yaml --ref main`)
- [ ] Support matrix is current (`docs/support-matrix.md`)
- [ ] `MAINTENANCE.md` status line reviewed and its date updated

After the first push of a new package (one time only):
- [ ] On GitHub, set the `keelson` package on ghcr.io to **public** (the repository's Packages settings). A first push creates a private package, and anonymous `helm install` and the component Applications (ADR 0004) fail with 401 or 403 until it's public.

After every release:
- [ ] Pull the chart without logging in: `helm pull oci://ghcr.io/<owner>/charts/keelson --version <version>`
- [ ] Verify the signature with the GitHub OIDC identity (see the README), and check that the image list attestation is present
- [ ] Verify the build provenance of the chart on ghcr.io and of the `.tgz` on the GitHub release with `gh attestation verify` (see the README). The dry run does not attest, so the first tag from `0.4.0` (a prerelease such as `0.4.0-rc.1` if there is one) is the first real check: record the result on #185. If a provenance step fails, re-run the failed job (`gh run rerun <run-id> --failed`). The chart is then already public and signed, but the GitHub release is not made yet. A re-run packs, pushes, signs and attests the chart again, so the tag may move to a new digest. That digest gets its own signature and attestations, so the verify commands still pass
- [ ] The GitHub release is marked as a prerelease, and its notes are the `CHANGELOG.md` section

## Minor and major releases

Before the tag:
- [ ] The e2e release matrix is green on the release PR's merge result, or by hand on the tagged commit if the base moved (see Prereleases)
- [ ] The `sbom` dry run is green: `gh workflow run release.yaml --ref main -f sbom=true`. Record its time (the step summary) in the release PR. The job limit is 120 minutes
- [ ] Copy the `REFERENCE:` lines of that dry run (the step summary) into the release's changelog section, under known limits. Each one is an SBOM over 16 MiB that gets a signed reference, not a full attestation (#278). A new name on that list needs a look: is the image new, or did an SBOM grow?
- [ ] `images.json` `unpublished` lists only images that have an entry in `hack/unpublished_images.py` with its own issue and an Advisor approval (today: #179). Read the `NOTE` lines in the `publish` job log: a `published now` note means its entry in `hack/unpublished_images.py` can go
- [ ] `MAINTENANCE.md` status line reviewed and its date updated

After the release:
- [ ] The `sbom` job is green and `sbom.tar.gz` is attached to the release. The job attaches the archive before it attests, so the archive can be attached while the job is red. The job is green only when every SBOM is attested in full or referenced. An SBOM over 16 MiB gets a signed reference (its sha256 and download URL), and the job uploads that file to the release before it attests (#278). If the `sbom` job fails on a tag, re-run the failed job (`gh run rerun <run-id> --failed`). The upload uses `--clobber`, so a re-run replaces the archive. Before a re-run, read the job log under each `FAIL sbom:` line: syft's exit code (137 means it was killed, often out of memory), its stderr tail and `df` of the temp disk
- [ ] cosign errors from Rekor or Fulcio (a 5xx or a timeout) are retried: 5 tries for each call, 10 to 80 s apart (#278). After 3 SBOMs fail in a row, the job stops attesting. Before a re-run, read the `cosign: giving up` lines, and each `FAIL attest:` line in the step summary: the file, its size in bytes and the last error. A 4xx error, such as 413, is not retried, and a re-run does not fix it. Not yet verified end to end: the retry against the real Rekor, the format of Fulcio errors, and the reference attestation against the real Rekor (the first real check is the next tag)
- [ ] `cosign verify-attestation --type cyclonedx` and `--type https://in-toto.io/attestation/reference/v0.1` on the chart pass (see the README). The count of attestations, cyclonedx plus reference, is the number of unique images in `images.json` (`modules`). A re-run skips the SBOMs that are already attested, so the count normally stays the same, except for references. syft writes a random serial number and a timestamp into each SBOM, so each re-run adds one reference and one `sbom-ref-*` asset for each SBOM over 16 MiB. The count can then exceed the unique image count. A release made before this fix (#278) may have duplicates from a re-run
- [ ] AKS manual test with the `aks-entra-external` scenario. It is a post-release check, not a gate for the tag; open an issue for a failure:
  - [ ] Fresh AKS cluster, existing ArgoCD, `helm install` of the released chart
  - [ ] Groups (#66): add a profile with `groups` and `auth.serviceAccountIssuers` from the AKS OIDC issuer (`docs/guides/aks.md` section 8). Log in with Entra ID as a member of that group and open Workspaces in the namespace
  - [ ] Create a workspace; run the sample pipeline; artifacts land in the external object store
  - [ ] Upgrade from the previous minor release: Applications return to Healthy without manual steps. On Kind, the `upgrade:root-app` scope of the release matrix tests this before the tag ([Upgrade test](../tests/e2e/README.md#upgrade-test-191))
  - [ ] Let's Encrypt staging issuance (#23): `tls.issuer: letsencrypt`, `acme.server: staging`, Azure DNS. The `Certificate` `keelson-tls` gets Ready, and `curl -k https://<domain>/` shows a certificate from the staging CA. CI can't test this: it has no public DNS
  - [ ] Let's Encrypt with Workload Identity (#150): `tls.acme.dns01.azureDNS.workloadIdentity` on a cluster with `--enable-workload-identity`. The controller pod has `AZURE_FEDERATED_TOKEN_FILE`, and the `Certificate` `keelson-tls` gets Ready. Not yet verified end to end
  - [ ] ArgoCD SSO (#215): follow `docs/guides/argocd-sso.md` with Entra ID; `argocd login <host> --sso`; a `platform-admins` member syncs the root Application; a `kubeflow-ops` member can sync `keelson/dex` but not delete it. When it passes, remove the "Not yet verified end to end" note from the guide

Other checks:
- [ ] `main` CI green: verify, the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`), upstream-watch shows no pending bump older than four weeks
- [ ] Support matrix updated (`docs/support-matrix.md`)
- [ ] Release notes: upstream version, breaking changes, migration notes
