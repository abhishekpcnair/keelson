<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-wordmark-dark.svg">
    <img alt="Keelson" src="docs/assets/logo-wordmark-light.svg" width="360">
  </picture>
</p>

# Keelson

[![ci](https://github.com/abhishekpcnair/keelson/actions/workflows/ci.yaml/badge.svg?branch=main)](https://github.com/abhishekpcnair/keelson/actions/workflows/ci.yaml)
[![e2e](https://github.com/abhishekpcnair/keelson/actions/workflows/e2e.yaml/badge.svg?branch=main)](https://github.com/abhishekpcnair/keelson/actions/workflows/e2e.yaml)
[![latest tag](https://img.shields.io/github/v/tag/abhishekpcnair/keelson?sort=semver&label=latest%20tag)](https://github.com/abhishekpcnair/keelson/tags)
[![license](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Kubeflow](https://img.shields.io/badge/Kubeflow-26.10.0-blue)](https://github.com/kubeflow/manifests/tree/26.10.0)

**GitOps-first Kubeflow.** Keelson deploys the official Kubeflow manifests at a pinned release, with no forked templates and no forked images.
You write one `values.yaml`, and a JSON schema checks it before anything is rendered.
One Helm chart turns it into ArgoCD Applications, and ArgoCD installs and keeps Kubeflow in sync.
Flux can do this job instead. That is experimental and comes with `v0.6.0`: see [Flux setup](docs/flux.md).

Keelson is an independent project. It is not affiliated with the Kubeflow project or with deployKF.

## Status

Checked on 2026-12-25 against the tags, releases and CI runs of this repository.

| Release line | State |
|---|---|
| `v0.1.0-alpha.1` | Tagged. The release run pushed the chart `0.1.0-alpha.1` to the public registry, then failed at signing. That chart is not signed and has no GitHub release. |
| `v0.1.0` | Released: signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.1.0). |
| `v0.2.0` | Released: signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.2.0). Adds opt-in Knative, KServe, Katib and Trainer modules. Known limit, will not be fixed (#275): no `sbom.tar.gz`, and only some of its SBOMs are attested. Use `v0.4.1` or later. |
| `v0.3.0` | Released: signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.3.0). Adds an MLflow server per profile and the Hub modules (Model Registry and Model Catalog). The `e2e` workflow passed on `main` at `bb7d641` ([run 46671527325](https://github.com/abhishekpcnair/keelson/actions/runs/46671527325)). Check the e2e badge for the current state. Known limit, will not be fixed (#275): no `sbom.tar.gz`, and only some of its SBOMs are attested. Use `v0.4.1` or later. |
| `v0.4.0` | Released 2026-12-01 (tag on `70db251`). Adds upgrade and uninstall guides with an upgrade test, `KSN` error codes and SLSA build provenance. Known limit, will not be fixed (#275): no `sbom.tar.gz`, and only some of its SBOMs are attested ([run 46761926365](https://github.com/abhishekpcnair/keelson/actions/runs/46761926365)). Use `v0.4.1` or later. |
| `v0.4.1` | Released 2026-12-02 (tag on `5f0b7df`): signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.4.1). Adds `make status`, the Workspace image pre-pull in `make kind-up`, and cosign retries in the release workflow. Its `sbom` job attached `sbom.tar.gz`, then failed in the attest step ([run 46775367687](https://github.com/abhishekpcnair/keelson/actions/runs/46775367687), #278). |
| `v0.4.2` | Released 2026-12-07 (tag on `9a28f16`): signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.4.2). The launch release: adds `make doctor` and `make demo`, the docs site, governance docs and the [verification ledger](docs/verification.md). The chart is the same as `v0.4.1` apart from its version. Its `sbom` job passed and attached `sbom.tar.gz` ([run 47841327749](https://github.com/abhishekpcnair/keelson/actions/runs/47841327749), #278). |
| `v0.5.0` | Released 2026-12-16 (tag on `5615e02`): signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.5.0). Adds external databases for Katib and the Hub, prune protection, a Kind lite profile, an opt-in MLflow link from Pipelines and SLSA Build L3 provenance. What it was tested with, the known issues, and what is not yet verified, are in the [changelog](CHANGELOG.md#v050) and the ledger. |
| `v0.5.1` | Released 2026-12-19 (tag on `c1b8f0f`): signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.5.1). Adds an opt-in JWT check at `cluster-local-gateway`, opt-in dashboard menu links, ArgoCD Info rows on every Application and Artifact Hub metadata. What it was tested with and what is not yet verified are in the [changelog](CHANGELOG.md#v051) and the ledger. |
| `v0.5.2` | Released 2026-12-24 (tag on `4126a96`): signed chart and [GitHub release](https://github.com/abhishekpcnair/keelson/releases/tag/v0.5.2). Adds an opt-in, experimental Spark Operator module, MLflow 3.19.0 with a one-way database migration ([back up first](docs/upgrade.md#v051-to-v052)), a new predicate type for the image-list attestation, and a page on recovering from a failed upgrade. The release run attached the chart archive, the image list, `sbom.tar.gz`, one SBOM reference file and the L3 provenance file ([run 51598415391](https://github.com/abhishekpcnair/keelson/actions/runs/51598415391)). What it was tested with and what is not yet verified are in the [changelog](CHANGELOG.md#v052) and the ledger. |
| `v0.6.0` | Release commit made 2026-12-25 (tag pending). Adds Flux as a second GitOps engine, **experimental**: the default modules, profiles and TLS, tested on Kind only ([Flux setup](docs/flux.md)). Nothing changes for ArgoCD users. What it was tested with and what is not yet verified are in the [changelog](CHANGELOG.md#v060) and the ledger. |

Target upstream: Kubeflow Community Distribution **26.10.0**. Keelson is a working name; see open question Q1 in the [design doc](docs/design/0001-architecture.md).

## What you get

What the chart on `main` (`0.6.0`) installs, and how far each part is tested. "CI e2e" means the `e2e` workflow installs it on Kind on every push to `main` and runs its smoke test.

| Area | Item | State |
|---|---|---|
| Modules | Core: cert-manager, Istio, oauth2-proxy, Dex, Kubeflow namespace, roles and Istio resources | CI e2e |
| Modules | Central dashboard and profile controller | CI e2e |
| Modules | Profiles from `profiles[]` (owner, contributors) | CI e2e |
| Modules | Profile viewers (`profiles[].viewers`) | Not yet verified end to end |
| Modules | Pipelines, with bundled MySQL and SeaweedFS | CI e2e (runs upstream's pipeline test) |
| Modules | Workspaces (Notebooks v2) and sample WorkspaceKinds | CI e2e |
| Modules | Pipelines on your own MySQL (`database.mode: external`) | Release e2e matrix on Kind, by `helm install` |
| Modules | Profile access for IdP groups (`profiles[].groups`) | Release e2e matrix on Kind checks the RBAC and the workload network access. Workspaces access for a group member does not work yet ([#260](https://github.com/abhishekpcnair/keelson/issues/260)), so it is not yet verified end to end |
| Modules | TLS from cert-manager (`tls.issuer: selfsigned` or `letsencrypt`) | `selfsigned`: release e2e matrix on Kind. `letsencrypt`: not yet verified end to end |
| Modules | Opt-in Knative, KServe, Katib and Trainer (`v0.2.0`) | Release e2e matrix on Kind, by `helm install` and through the root Application |
| Modules | Opt-in MLflow per profile and Hub (`v0.3.0`) | Release e2e matrix on Kind, by `helm install` and through the root Application. See the [verification ledger](docs/verification.md) |
| Modules | Opt-in Spark Operator (`v0.5.2`), experimental | Manual CI e2e run on Kind, by `helm install` and through the root Application ([run 50518532289](https://github.com/abhishekpcnair/keelson/actions/runs/50518532289)) |
| Identity | Dex static user, for Kind and development | CI e2e (logs in to the dashboard) |
| Identity | Dex `oidc` connector | CI on pull requests checks that Dex opens the connector. A login through a real IdP is not yet verified end to end. |
| Identity | Dex `microsoft` (Entra ID) and `github` (with GitHub Enterprise Server) connectors | Schema and render tests only. Not yet verified end to end. |
| Engine | Flux in place of ArgoCD (`gitops.engine: flux`, `v0.6.0`), experimental: the default modules, profiles and self-signed TLS. From `v0.6.2` also the opt-in Knative Serving modules. The other opt-in modules fail the render | CI e2e on Kind, by `helm install`: profiles and TLS on every push to `main`, the core modules on pull requests that change Flux files. See [Flux setup](docs/flux.md#what-is-proven) |
| Platform | Kind (`platform: kind`) | CI e2e |
| Platform | AKS | [Guide](docs/guides/aks.md) only. Not yet validated. |
| Platform | Other clusters (`platform: generic`) | Renders. Untested. |

The [support matrix](docs/support-matrix.md) lists the tested Kubernetes, ArgoCD and Helm versions.

## Try it on Kind

You need Docker, `kind`, `kubectl`, `helm`, `make` and `python3`, and about 16 GB of RAM and 35 GB of free disk for Docker. The [Kind quickstart](docs/quickstart-kind.md) lists the versions.

On Linux (and WSL), first raise the inotify limits, or `make kind-up` stops:

```sh
sudo sysctl -w fs.inotify.max_user_instances=2280 fs.inotify.max_user_watches=1255360
```

Then:

```sh
git clone https://github.com/abhishekpcnair/keelson.git && cd keelson
make kind-up
E2E_INSTALL=root-app KEEP=1 make e2e MODULES=core
```

The last command installs Keelson through a root Application, waits until every Application is Healthy and runs the smoke tests.
It then keeps the gateway open on `http://localhost:8080`. Log in as `user@example.com` with password `12341234` (Kind only).

In CI, `make kind-up` and `make e2e` take about 16 minutes for the `profiles` scope ([run 46517177565](https://github.com/abhishekpcnair/keelson/actions/runs/46517177565)) on a runner with 16 GB RAM and 4 CPUs. `core` is a subset of that scope.
Time on a laptop is not yet measured.
The [Kind quickstart](docs/quickstart-kind.md) explains each step. `make kind-down` deletes the cluster.

## Learn more

- Design: [`docs/design/0001-architecture.md`](docs/design/0001-architecture.md)
- How we build it: [How Keelson is built](docs/how-keelson-is-built.md) (AI agents draft, a human maintainer signs off) and the [development factory](docs/development-factory.md)
- Roadmap to v1.0: [`docs/roadmap.md`](docs/roadmap.md)
- Governance: [`GOVERNANCE.md`](GOVERNANCE.md) · Maintainers: [`MAINTAINERS.md`](MAINTAINERS.md)
- Backlog: [`docs/backlog.md`](docs/backlog.md)
- Decisions: [`docs/adr/`](docs/adr/)
- Contributing: [`CONTRIBUTING.md`](CONTRIBUTING.md) · Security: [`SECURITY.md`](SECURITY.md) · Maintenance status: [`MAINTENANCE.md`](MAINTENANCE.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Adopters](ADOPTERS.md)

## Install

You need a cluster that already runs ArgoCD. (For Flux, experimental, follow [Flux setup](docs/flux.md) instead.) Install the signed chart from the OCI registry:

> The commands below work once `v0.6.0` is tagged and published. Until then, use `0.5.2`.

```sh
helm install keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.6.0
```

Check the signature before you install. Releases are signed with cosign, keyless, using the GitHub OIDC identity of the release workflow:

```sh
cosign verify ghcr.io/abhishekpcnair/charts/keelson:0.6.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v'
```

From `0.1.0`, each release except three also has a CycloneDX SBOM for each upstream image (`sbom.tar.gz` on the release, and attestations on the chart digest).

`v0.2.0`, `v0.3.0` and `v0.4.0` are the exception. Their `sbom` job failed in the attest step, on an SBOM that is too large for the public transparency log. They have no `sbom.tar.gz`, and the check below shows only the SBOMs that were attested before the failure (about 35 of 80 to 85, some more than once after re-runs). This will not be fixed: a later run would have to sign with another identity than the one this page checks. The signature, the image list and (from `0.4.0`) the build provenance of these charts are complete. Their images are the same as in `v0.4.1`: the `images.json` of `v0.3.0`, `v0.4.0` and `v0.4.1` is the same file, and every image digest of `v0.2.0` is in it. So the SBOM of each image is in the `sbom.tar.gz` of `v0.4.1`. Compare the lists yourself. For `v0.3.0` and `v0.4.0`, the two files are the same:

```sh
gh release download v0.4.1 -R abhishekpcnair/keelson -p images.json -O new.json
gh release download v0.3.0 -R abhishekpcnair/keelson -p images.json -O old.json
cmp old.json new.json && echo same
```

The `v0.2.0` file is shorter, so `cmp` reports a difference. Check that every image and every digest in it is in the `v0.4.1` file. This prints `true`:

```sh
gh release download v0.2.0 -R abhishekpcnair/keelson -p images.json -O old-0.2.0.json
jq -e --slurpfile n new.json '([.modules[][]] - [$n[0].modules[][]] == []) and ((.digests | to_entries) - ($n[0].digests | to_entries) == [])' old-0.2.0.json
```

For a complete, attested set, use `v0.4.1` or later. On `v0.4.1`, one SBOM (`lmsysorg/sglang:v0.5.14`) is in the archive but not attested (#278).

Check the attestations:

```sh
cosign verify-attestation --type cyclonedx ghcr.io/abhishekpcnair/charts/keelson:0.6.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v'
```

An SBOM over 16 MiB is not attested in full, because the public transparency log refuses an entry that large. For such an SBOM, the release attests a signed reference: the file's sha256 and its download URL. The file is on the release (`sbom-ref-<name>.<sha256 prefix>.cdx.json`) and in `sbom.tar.gz`. Today that is the SBOM of `lmsysorg/sglang:v0.5.14`. This starts with `0.4.2`. Check the reference and the file (with the same identity flags):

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

Each release also attests its image list (`images.json`) to the chart digest. Check it and print the list (with the same identity flags). The predicate type depends on the release; [the image-list attestation page](https://abhishekpcnair.github.io/keelson/attestation/image-list/v1) describes it.

After `0.5.1`, the type is Keelson's own, and the predicate is the list itself:

```sh
cosign verify-attestation --type https://abhishekpcnair.github.io/keelson/attestation/image-list/v1 ghcr.io/abhishekpcnair/charts/keelson:<version> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v' \
  | jq '(.payload // .dsseEnvelope.payload) | @base64d | fromjson | .predicate' > attested.json
gh release download v<version> -R abhishekpcnair/keelson -p images.json -O released.json
diff <(jq -S . attested.json) <(jq -S . released.json) && echo same
```

Up to `0.5.1`, the type is `custom`, and cosign wraps the list as a string:

```sh
cosign verify-attestation --type custom ghcr.io/abhishekpcnair/charts/keelson:<version> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v' \
  | jq -r '(.payload // .dsseEnvelope.payload) | @base64d | fromjson | .predicate.Data | fromjson' > attested.json
gh release download v<version> -R abhishekpcnair/keelson -p images.json -O released.json
diff <(jq -S . attested.json) <(jq -S . released.json) && echo same
```

Each should print `same`. A release has only one of the two types, so the other command finds no attestation.

Releases carry SLSA v1 build provenance as follows:

| Releases | Provenance |
|---|---|
| `0.1.0` to `0.3.x` | none (cosign signature and SBOMs only) |
| `0.4.x` | SLSA v1, Build L2 (`gh attestation verify`) |
| from `0.5.0` | SLSA v1, Build L3 (`slsa-verifier`); the L2 attestations are also kept |

From `0.4.0`, each provenance level covers two subjects: the chart archive on the GitHub release and the chart digest on ghcr.io. From `0.5.0`, the L3 archive provenance is the release asset `keelson-<version>.tgz.intoto.jsonl`.

The L3 provenance is made in separate jobs by [`slsa-github-generator`](https://github.com/slsa-framework/slsa-github-generator). The release job's steps can't reach its signing identity. Check it with [`slsa-verifier`](https://github.com/slsa-framework/slsa-verifier) `v2.7.1`. For the archive on the GitHub release:

```sh
go install github.com/slsa-framework/slsa-verifier/v2/cli/slsa-verifier@v2.7.1
gh release download v<version> -R abhishekpcnair/keelson -p 'keelson-<version>.tgz*'
slsa-verifier verify-artifact keelson-<version>.tgz \
  --provenance-path keelson-<version>.tgz.intoto.jsonl \
  --source-uri github.com/abhishekpcnair/keelson --source-tag v<version>
```

For the chart on ghcr.io, verify its digest:

```sh
digest=$(helm pull oci://ghcr.io/abhishekpcnair/charts/keelson --version <version> 2>&1 | awk '/^Digest:/{print $2}')
slsa-verifier verify-image "ghcr.io/abhishekpcnair/charts/keelson@${digest}" \
  --source-uri github.com/abhishekpcnair/keelson --source-tag v<version>
```

The L2 provenance is made in the release job itself by `actions/attest-build-provenance`. `gh attestation verify` reads it from GitHub, so log in with `gh auth login` first. Check the chart on ghcr.io (use `0.4.0` or later):

```sh
gh attestation verify oci://ghcr.io/abhishekpcnair/charts/keelson:<version> \
  --repo abhishekpcnair/keelson \
  --signer-workflow abhishekpcnair/keelson/.github/workflows/release.yaml
```

For the archive on the GitHub release, download it and pass the file in place of the `oci://` reference: `gh release download v<version> -R abhishekpcnair/keelson -p 'keelson-*.tgz'`, then `gh attestation verify keelson-<version>.tgz` with the same flags. To read the provenance from ghcr.io and not from the GitHub API, add `--bundle-from-oci` to the `oci://` command. `gh` still asks for a login (seen with `gh` `2.89.0`), and the command took about 2 minutes in our check.

To try Keelson on a laptop, follow the [Kind quickstart](docs/quickstart-kind.md). For production on AKS, see the [AKS guide](docs/guides/aks.md). To work on Keelson, see [Local Kind cluster](CONTRIBUTING.md#local-kind-cluster). What each release is tested with is in the [support matrix](docs/support-matrix.md), and what each e2e run has proven is in the [verification ledger](docs/verification.md). To move to a newer release, see [Upgrade](docs/upgrade.md), and [Recover from a failed upgrade](docs/operations/failed-upgrade.md) if a controller does not come up after it; to remove Keelson, see [Uninstall](docs/uninstall.md). To back up and restore your data, see [Backup and restore](docs/operations/backup-restore.md). If a command prints an error code such as `KSN-001`, see [Error codes](docs/troubleshooting/codes.md). Moving from deployKF? [`hack/deploykf-convert`](docs/guides/from-deploykf.md) converts your domain, Dex connectors, profiles and external MySQL settings.

How does Keelson differ from upstream Kustomize, deployKF or Charmed Kubeflow? See [Choosing a Kubeflow installer](docs/comparison.md), including when not to pick Keelson.

Licensed under [Apache-2.0](LICENSE).

Inspired by [deployKF](https://github.com/deployKF/deployKF), [kubeflow-bootstrap](https://github.com/treebeardtech/kubeflow-bootstrap) and [TheCodingSheikh's kubeflow chart](https://github.com/TheCodingSheikh/helm-charts/tree/main/charts/kubeflow). See [`NOTICE`](NOTICE).

Kubeflow is a trademark of The Linux Foundation. Keelson is not affiliated with the Kubeflow project.
