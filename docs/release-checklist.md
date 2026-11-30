# Release checklist

## Prereleases (alpha, beta)

Before the tag:
- [ ] `main` CI green: verify, and the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`)
- [ ] The e2e release matrix is green on the release PR's merge result, or by hand on the tagged commit if the base moved (`tests/e2e/README.md`, "Release matrix"). Add the `e2e-release` label to the release PR; it runs the default scopes of the release branch. If the base branch changed after that run, run the matrix again on the merged commit by hand, with the same scopes: `gh workflow run e2e.yaml --ref main -f scopes='<JSON list>'`. This is the release's e2e gate. `profiles:helm` includes `groups.sh`: check its `comma-caveat` line against `docs/configuration/profiles.md`
- [ ] The `release` workflow dry run is green on the latest commit that touched it (it runs on pull requests, and with `gh workflow run release.yaml --ref main`)
- [ ] Support matrix is current (`docs/support-matrix.md`)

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

After the release:
- [ ] The `sbom` job is green and `sbom.tar.gz` is attached to the release. If the `sbom` job fails on a tag, re-run the failed job (`gh run rerun <run-id> --failed`). The upload uses `--clobber`, so a re-run replaces the archive
- [ ] `cosign verify-attestation --type cyclonedx` on the chart passes (see the README). The count of attestations is the number of unique images in `images.json` (`modules`), or more after a re-run of the job. A re-run attests every SBOM again, so expect duplicate attestations of the same SBOMs
- [ ] AKS manual test with the `aks-entra-external` scenario. It is a post-release check, not a gate for the tag; open an issue for a failure:
  - [ ] Fresh AKS cluster, existing ArgoCD, `helm install` of the released chart
  - [ ] Groups (#66): add a profile with `groups` and `auth.serviceAccountIssuers` from the AKS OIDC issuer (`docs/guides/aks.md` section 8). Log in with Entra ID as a member of that group and open Workspaces in the namespace
  - [ ] Create a workspace; run the sample pipeline; artifacts land in the external object store
  - [ ] Upgrade from the previous minor release: Applications return to Healthy without manual steps
  - [ ] Let's Encrypt staging issuance (#23): `tls.issuer: letsencrypt`, `acme.server: staging`, Azure DNS. The `Certificate` `keelson-tls` gets Ready, and `curl -k https://<domain>/` shows a certificate from the staging CA. CI can't test this: it has no public DNS

Other checks:
- [ ] `main` CI green: verify, the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`), upstream-watch shows no pending bump older than four weeks
- [ ] Support matrix updated (`docs/support-matrix.md`)
- [ ] Release notes: upstream version, breaking changes, migration notes
