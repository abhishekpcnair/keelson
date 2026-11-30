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

Keelson is an independent project. It is not affiliated with the Kubeflow project or with deployKF.

## Status

Checked on 2026-11-30 against the tags, releases and CI runs of this repository.

| Release line | State |
|---|---|
| `v0.1.0-alpha.1` | Tagged. The release run pushed the chart `0.1.0-alpha.1` to the public registry, then failed at signing. That chart is not signed and has no GitHub release. |
| `v0.1.0` | Prepared on `main` (`Chart.yaml` says `0.1.0`). Not tagged or published yet. The `e2e` workflow last passed on `main` at `e755d3e` ([run 46517177565](https://github.com/abhishekpcnair/keelson/actions/runs/46517177565)). The next runs, on `7193258`, failed while `make kind-up` pulled an image (HTTP 429 from `public.ecr.aws`). Check the e2e badge for the current state. |
| `v0.2` and later | In integration branches, not on `main`. They add opt-in KServe, Knative, Katib, Trainer, MLflow and Model Registry modules. Not yet verified end to end. |

Target upstream: Kubeflow Community Distribution **26.10.0**. Keelson is a working name; see open question Q1 in the [design doc](docs/design/0001-architecture.md).

## What you get

What the chart on `main` installs, and how far each part is tested. "CI e2e" means the `e2e` workflow installs it on Kind on every push to `main` and runs its smoke test.

| Area | Item | State |
|---|---|---|
| Modules | Core: cert-manager, Istio, oauth2-proxy, Dex, Kubeflow namespace, roles and Istio resources | CI e2e |
| Modules | Central dashboard and profile controller | CI e2e |
| Modules | Profiles from `profiles[]` (owner, contributors) | CI e2e |
| Modules | Profile viewers (`profiles[].viewers`) | Not yet verified end to end |
| Modules | Pipelines, with bundled MySQL and SeaweedFS | CI e2e (runs upstream's pipeline test) |
| Modules | Workspaces (Notebooks v2) and sample WorkspaceKinds | CI e2e |
| Modules | Pipelines on your own MySQL (`database.mode: external`) | Not yet verified end to end |
| Modules | Profile access for IdP groups (`profiles[].groups`) | Not yet verified end to end |
| Modules | TLS from cert-manager (`tls.issuer: selfsigned` or `letsencrypt`) | Not yet verified end to end |
| Identity | Dex static user, for Kind and development | CI e2e (logs in to the dashboard) |
| Identity | Dex `oidc` connector | CI on pull requests checks that Dex opens the connector. A login through a real IdP is not yet verified end to end. |
| Identity | Dex `microsoft` (Entra ID) and `github` (with GitHub Enterprise Server) connectors | Schema and render tests only. Not yet verified end to end. |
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
- How we build it: [`docs/development-factory.md`](docs/development-factory.md)
- Backlog: [`docs/backlog.md`](docs/backlog.md)
- Decisions: [`docs/adr/`](docs/adr/)
- Contributing: [`CONTRIBUTING.md`](CONTRIBUTING.md) · Security: [`SECURITY.md`](SECURITY.md) · [Code of Conduct](CODE_OF_CONDUCT.md)

## Install

> The chart `0.1.0` is not in the registry yet (see [Status](#status)). Until it is, `helm install` fails with `not found`.

You need a cluster that already runs ArgoCD. Install the signed chart from the OCI registry:

```sh
helm install keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.1.0
```

Check the signature before you install. Releases are signed with cosign, keyless, using the GitHub OIDC identity of the release workflow:

```sh
cosign verify ghcr.io/abhishekpcnair/charts/keelson:0.1.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v'
```

From `0.1.0`, each release also has a CycloneDX SBOM for each upstream image (`sbom.tar.gz` on the release, and attestations on the chart digest). Check the attestations:

```sh
cosign verify-attestation --type cyclonedx ghcr.io/abhishekpcnair/charts/keelson:0.1.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/abhishekpcnair/keelson/\.github/workflows/release\.yaml@refs/tags/v'
```

To try Keelson on a laptop, follow the [Kind quickstart](docs/quickstart-kind.md). For production on AKS, see the [AKS guide](docs/guides/aks.md). To work on Keelson, see [Local Kind cluster](CONTRIBUTING.md#local-kind-cluster). What each release is tested with is in the [support matrix](docs/support-matrix.md).

Licensed under [Apache-2.0](LICENSE).

Inspired by [deployKF](https://github.com/deployKF/deployKF), [kubeflow-bootstrap](https://github.com/treebeardtech/kubeflow-bootstrap) and [TheCodingSheikh's kubeflow chart](https://github.com/TheCodingSheikh/helm-charts/tree/main/charts/kubeflow). See [`NOTICE`](NOTICE).

Kubeflow is a trademark of The Linux Foundation. Keelson is not affiliated with the Kubeflow project.
