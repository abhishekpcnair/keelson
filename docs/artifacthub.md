# Artifact Hub listing

Keelson's chart carries the metadata that [Artifact Hub](https://artifacthub.io) reads (#204). The chart is not listed yet: registration waits for the owner (see "Owner steps" below).

"Signed" and "Verified Publisher" are not yet verified end to end. What Artifact Hub does with this metadata was read from its source code and docs, not run.

## What is in the chart

`hack/artifacthub_meta.py --write` generates `icon` and these `artifacthub.io/*` annotations in `charts/keelson/Chart.yaml`, below a marker comment. Never edit that block by hand.

| Field | Source |
|---|---|
| `artifacthub.io/license` | `Apache-2.0`. `--check` fails if `LICENSE` is not Apache 2.0. |
| `artifacthub.io/category` | `ai-machine-learning` |
| `artifacthub.io/prerelease` | `"true"` when `version` has a `-` (for example `0.6.0-beta.1`) |
| `artifacthub.io/links` | The docs and support matrix at the `v<version>` tag, and the upstream manifests at `appVersion` (from `upstream.manifestsRepo` in `values.yaml`) |
| `artifacthub.io/changes` | The `## v<version>` section of `CHANGELOG.md`: Features become `added`, Fixes `fixed`, Upstream and Docs `changed`. A trailing `(#N)` becomes the link. |
| `icon` | `docs/assets/logo.svg` at the `v<version>` tag |

The intro paragraph and the `Known issues`, `Known limits`, `Not yet verified`, `Not in this release` and `Moved to v<x>` groups are left out. Any other `###` heading fails `make verify` with its name, so add it to the script first.

`make artifacthub-check` (part of `make verify`) runs the unit tests and `--check`. `--check` makes no network call. It fails on a stale block, an email address, a link to `main`, `master`, `HEAD` or `latest`, a linked file that does not exist, and a `repositoryID` that is not a UUID.

Left out on purpose: `artifacthub.io/images` (Keelson deploys no image of its own, and Artifact Hub would show upstream CVEs as Keelson's), a signature annotation (`signKey` is for `.prov` keys; Artifact Hub finds a cosign signature by itself), and `owners` (they need an email address).

## Repository metadata

`charts/artifacthub-repo.yml` sits outside the chart folder, so `helm package` does not ship it. The release workflow pushes it with `oras` as the `artifacthub.io` tag of `oci://ghcr.io/abhishekpcnair/charts/keelson`:

- A dry run (a pull request or a manual run on a branch) pushes it to the job's local registry and checks both Artifact Hub media types.
- A tag pushes it to ghcr.io only when the file has a `repositoryID`. Until then the log says `NOTE: no repositoryID yet, Artifact Hub metadata not pushed (#204)`.

## Owner steps

Q1 (the project name) gates registration and `repositoryID`, not the chart metadata. A rename after registration breaks the listing.

1. Decide Q1, and record it on #73 or in `docs/decisions/`.
2. Sign in to artifacthub.io. In Control Panel, Repositories, Add: kind "Helm charts", URL `oci://ghcr.io/abhishekpcnair/charts/keelson`, name per Q1.
3. Copy the repository ID from its card. A one-line PR sets `repositoryID` in `charts/artifacthub-repo.yml`. The ID is public, not a secret.
4. The next tag pushes the metadata. Artifact Hub shows Verified Publisher after its next processing run.
5. "Official" status is not available: Artifact Hub does not grant it for software that someone else owns (Kubeflow).

## Renaming the repository

The owner and repository path appear once, as `REPO` in `hack/artifacthub_meta.py`. To rename: change `REPO`, run `python3 hack/artifacthub_meta.py --write`, and expect a new Artifact Hub listing.

## After a tag

```sh
helm show chart oci://ghcr.io/abhishekpcnair/charts/keelson --version <version> | grep artifacthub.io
helm pull oci://ghcr.io/abhishekpcnair/charts/keelson --version <version>
# after registration and a tag with a repositoryID:
oras manifest fetch ghcr.io/abhishekpcnair/charts/keelson:artifacthub.io | jq '.config.mediaType, .layers[0].mediaType'
```
