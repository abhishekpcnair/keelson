# Release checklist

## Prereleases (alpha, beta)

Before the tag:
- [ ] `main` CI green: verify, and the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`)
- [ ] The `release` workflow dry run is green on the latest commit that touched it (it runs on pull requests, and with `gh workflow run release.yaml --ref main`)
- [ ] Support matrix is current (`docs/support-matrix.md`)

After the first push of a new package (one time only):
- [ ] On GitHub, set the `keelson` package on ghcr.io to **public** (the repository's Packages settings). A first push creates a private package, and anonymous `helm install` and the component Applications (ADR 0004) fail with 401 or 403 until it's public.

After every release:
- [ ] Pull the chart without logging in: `helm pull oci://ghcr.io/<owner>/charts/keelson --version <version>`
- [ ] Verify the signature with the GitHub OIDC identity (see the README), and check that the image list attestation is present
- [ ] The GitHub release is marked as a prerelease, and its notes are the `CHANGELOG.md` section

## Minor and major releases

Before the tag:
- [ ] The `sbom` dry run is green: `gh workflow run release.yaml --ref main -f sbom=true`. Record its time (the step summary) in the release PR. The job limit is 120 minutes. An image that fails in the parallel pass is retried once, alone. A `FAIL sbom:` line followed by a successful retry is not a failure; the job fails only on `some images failed after a retry`. Each `FAIL sbom:` line carries syft's error and the free space in TMPDIR at the end of that scan, and the log prints `df -h` before and after the scans (#221)
- [ ] `images.json` `unpublished` lists only images that have an entry in `hack/unpublished_images.py` with its own issue and an Advisor approval (today: #179). Read the `NOTE` lines in the `publish` job log: a `published now` note means its entry in `hack/unpublished_images.py` can go

After the release:
- [ ] The `sbom` job is green and `sbom.tar.gz` is attached to the release. If the `sbom` job fails on a tag, re-run the failed job (`gh run rerun <run-id> --failed`). The upload uses `--clobber`, so a re-run replaces the archive
- [ ] `cosign verify-attestation --type cyclonedx` on the chart passes (see the README). The count of attestations is the number of unique images in `images.json` (`modules`), or more after a re-run of the job. A re-run attests every SBOM again, so expect duplicate attestations of the same SBOMs

Other checks:
- [ ] `main` CI green: verify, the e2e run on `main` (the nightly run is opt-in: repository variable `NIGHTLY_E2E`), upstream-watch shows no pending bump older than four weeks
- [ ] Groups on Kind, by hand (CI does not run it): `make e2e MODULES=profiles && tests/e2e/groups.sh` passes. Check its `comma-caveat` line against `docs/configuration/profiles.md`
- [ ] AKS manual test with the `aks-entra-external` scenario:
  - [ ] Fresh AKS cluster, existing ArgoCD, `helm install` from the release candidate
  - [ ] Groups (#66): add a profile with `groups` and `auth.serviceAccountIssuers` from the AKS OIDC issuer (`docs/guides/aks.md` section 8). Log in with Entra ID as a member of that group and open Workspaces in the namespace
  - [ ] Create a workspace; run the sample pipeline; artifacts land in the external object store
  - [ ] Upgrade from the previous minor release: Applications return to Healthy without manual steps
  - [ ] Let's Encrypt staging issuance (#23): `tls.issuer: letsencrypt`, `acme.server: staging`, Azure DNS. The `Certificate` `keelson-tls` gets Ready, and `curl -k https://<domain>/` shows a certificate from the staging CA. CI can't test this: it has no public DNS
  - [ ] Let's Encrypt with Workload Identity (#150): `tls.acme.dns01.azureDNS.workloadIdentity` on a cluster with `--enable-workload-identity`. The controller pod has `AZURE_FEDERATED_TOKEN_FILE`, and the `Certificate` `keelson-tls` gets Ready. Not yet verified end to end
- [ ] Support matrix updated (`docs/support-matrix.md`)
- [ ] Release notes: upstream version, breaking changes, migration notes
