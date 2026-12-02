<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-wordmark-dark.svg">
    <img alt="Keelson" src="docs/assets/logo-wordmark-light.svg" width="360">
  </picture>
</p>

# Keelson

**GitOps-first Kubeflow.** One Helm chart and one `values.yaml` render ArgoCD Applications that deploy the **official, pinned** Kubeflow manifests. Keelson ships no forked templates and no forked images, and it stays current: every upstream release produces an automated bump PR with an end-to-end test.

> Status: design phase. Target upstream: Kubeflow Community Distribution **26.10.0**.
> Working name; see open question Q1 in the design doc.

- Design: [`docs/design/0001-architecture.md`](docs/design/0001-architecture.md)
- How we build it: [`docs/development-factory.md`](docs/development-factory.md)
- Roadmap to v1.0: [`docs/roadmap.md`](docs/roadmap.md)
- Backlog: [`docs/backlog.md`](docs/backlog.md)
- Decisions: [`docs/adr/`](docs/adr/)
- Contributing: [`CONTRIBUTING.md`](CONTRIBUTING.md) · Security: [`SECURITY.md`](SECURITY.md) · Maintenance status: [`MAINTENANCE.md`](MAINTENANCE.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Adopters](ADOPTERS.md)

## Install

> The commands below work once the maintainer has tagged and published `v0.4.1`. Until then, use the latest published release.

You need a cluster that already runs ArgoCD. Install the signed chart from the OCI registry:

```sh
helm install keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.4.1
```

Check the signature before you install. Releases are signed with cosign, keyless, using the GitHub OIDC identity of the release workflow:

```sh
cosign verify ghcr.io/abhishekpcnair/charts/keelson:0.4.1 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v'
```

From `0.1.0`, each release also has a CycloneDX SBOM for each upstream image (`sbom.tar.gz` on the release, and attestations on the chart digest). Check the attestations:

```sh
cosign verify-attestation --type cyclonedx ghcr.io/abhishekpcnair/charts/keelson:0.4.1 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v'
```

An SBOM over 16 MiB is not attested in full, because the public transparency log refuses an entry that large. For such an SBOM, the release attests a signed reference: the file's sha256 and its download URL. The file is on the release (`sbom-ref-<name>.<sha256 prefix>.cdx.json`) and in `sbom.tar.gz`. Today that is the SBOM of `lmsysorg/sglang:v0.5.14`. This starts with the release after `0.4.1` and is not yet verified end to end. Check the reference and the file (with the same identity flags):

```sh
cosign verify-attestation --type https://in-toto.io/attestation/reference/v0.1 ghcr.io/abhishekpcnair/charts/keelson:<version> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v' \
  | jq -r '(.payload // .dsseEnvelope.payload) | @base64d | fromjson | .predicate.references[]
      | "\(.digest.sha256)  \(.downloadLocation | split("/") | last)"' > sbom-ref.sha256
gh release download v<version> -R abhishekpcnair/keelson -p 'sbom-ref-*'
sha256sum -c sbom-ref.sha256
```

Every line should print `OK`. A re-run of the `sbom` job scans again and adds a new reference and file, so there can be more than one; the newest file is the one in `sbom.tar.gz`.

From `0.4.0`, releases also carry build provenance: SLSA v1 provenance, Build L2. It is not L3: the release workflow builds and signs in the same job. There are two provenance attestations, one for the chart archive on the GitHub release and one for the chart digest on ghcr.io. `gh attestation verify` reads them from GitHub, so log in with `gh auth login` first. Check the chart on ghcr.io (use `0.4.0` or later):

```sh
gh attestation verify oci://ghcr.io/abhishekpcnair/charts/keelson:<version> \
  --repo abhishekpcnair/keelson \
  --signer-workflow abhishekpcnair/keelson/.github/workflows/release.yaml
```

For the archive on the GitHub release, download it and pass the file in place of the `oci://` reference: `gh release download v<version> -R abhishekpcnair/keelson -p 'keelson-*.tgz'`, then `gh attestation verify keelson-<version>.tgz` with the same flags. Without a GitHub login, add `--bundle-from-oci` to the `oci://` command: it reads the provenance from ghcr.io, not from the GitHub API. These commands are not yet checked on a tagged release.

To try Keelson on a laptop, follow the [Kind quickstart](docs/quickstart-kind.md). For production on AKS, see the [AKS guide](docs/guides/aks.md). To work on Keelson, see [Local Kind cluster](CONTRIBUTING.md#local-kind-cluster). What each release is tested with is in the [support matrix](docs/support-matrix.md). To move to a newer release, see [Upgrade](docs/upgrade.md); to remove Keelson, see [Uninstall](docs/uninstall.md). To back up and restore your data, see [Backup and restore](docs/operations/backup-restore.md). If a command prints an error code such as `KSN-001`, see [Error codes](docs/troubleshooting/codes.md). Moving from deployKF? [`hack/deploykf-convert`](docs/guides/from-deploykf.md) converts your domain, Dex connectors, profiles and external MySQL settings.

Licensed under [Apache-2.0](LICENSE).

Inspired by [deployKF](https://github.com/deployKF/deployKF), [kubeflow-bootstrap](https://github.com/treebeardtech/kubeflow-bootstrap) and [TheCodingSheikh's kubeflow chart](https://github.com/TheCodingSheikh/helm-charts/tree/main/charts/kubeflow). See [`NOTICE`](NOTICE).

Kubeflow is a trademark of The Linux Foundation. Keelson is not affiliated with the Kubeflow project.
