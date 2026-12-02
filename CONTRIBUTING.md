# Contributing to Keelson

Thanks for helping. Keelson is a small project with strict rules, so please read this page before you open a pull request.

Also read [`GOVERNANCE.md`](GOVERNANCE.md) (how decisions are made), [`MAINTAINERS.md`](MAINTAINERS.md) (who reviews) and [How Keelson is built](docs/how-keelson-is-built.md) (what AI agents do here and what a human signs off).

## Your first PR in 30 minutes
You don't need Kind or a cluster for a docs or test change. `make verify` runs without a cluster. It needs network access for the tool downloads and the pinned upstream fetch.

1. Pick an issue labelled `good first issue`, or open one for the typo or gap you found.
2. Docs and test changes get `plan-approved` quickly. A one-line plan on the issue is enough: which files you will change, and why.
3. Install the tools in [Local setup](#local-setup): `helm` v4, `kubeconform`, the pinned `kustomize`, `python3` with `pyyaml`, `jq` and the `argocd` CLI v3.6.2.
4. Fork, clone, and run the gates:

   ```sh
   make upstream-cache   # shallow clone of the pinned kubeflow/manifests into .cache/upstream/ (gitignored)
   make verify           # about 5 minutes; if kustomize-check times out on a GitHub fetch, run it again
   ```

5. Make your change, add `changes/<issue>.md` (one line, for example `docs: fix the Dex example in the AKS guide (#123)`), and run `make verify` again.
6. Commit with `git commit -s` and open a pull request with `Closes #<issue>`.

## Before you start
- Read the [architecture](docs/design/0001-architecture.md), especially §3 (goals and non-goals) and §4 (principles).
- Every change starts as a GitHub issue opened from a template: feature, bug or upstream-bump.
- Implementation starts only after the issue has the `plan-approved` label. This avoids wasted work.
- One issue per pull request. Keep it under about 400 changed lines (rendered golden output doesn't count).

## Hard rules
These come from [`CLAUDE.md`](CLAUDE.md) and are checked by `hack/check_rules.py`:
1. Wrap, don't copy. Never vendor upstream Kubeflow manifests into this repo.
2. No forked images.
3. Pin every source and image. No `HEAD`, `main`, `master` or `latest`.
4. Every patch file starts with `# purpose:`, `# upstream:` and `# remove-when:`.
5. No inline secrets. Use `secretRef`.

## Local setup
You need `helm`, `kubeconform`, the pinned `kustomize` (for `make verify`), `python3` with `pyyaml`, `jq` (`make rules` runs `hack/test_sbom.sh`), and (for e2e) `kind`, `kubectl` and Docker.

`make verify` also runs `make health-check`, which needs the `argocd` CLI at **v3.6.3**. That is `ARGOCD_VERSION` in `hack/kind-up.sh`, and CI uses the same pin. Use one of these:
- Set `ARGOCD=/path/to/argocd`.
- Put the binary at `.cache/bin/argocd` (gitignored).

Download it from the `v3.6.3` release on GitHub and check it against the release's `cli_checksums.txt`.

```sh
make upstream-cache      # clone the pinned kubeflow/manifests into .cache/upstream/
make verify              # lint, schema, golden-check, kubeconform, rules, kustomize-check, namespaces, health-check, schema-compat, golden-compat, error-codes (must pass)
make e2e MODULES=core    # Kind + ArgoCD smoke test
```

## Local Kind cluster
`make kind-up` creates a Kind cluster named `keelson` and installs a pinned ArgoCD. It uses the same shape as upstream Kubeflow CI: one control-plane node, two workers, and the service-account-issuer patch. The node image comes from the pinned upstream test script, so `make kind-up` runs `make upstream-cache` first. You can run it again safely; it skips the cluster if it exists.

```sh
make kind-up             # cluster + ArgoCD; kubectl context is kind-keelson
make e2e MODULES=core    # install Keelson, wait for Healthy, run smoke tests (tests/e2e/README.md)
make kind-down           # delete the cluster
```

Plan for RAM. A full Kubeflow install needs about 16 GB for Docker. `MODULES=core` needs less. The script needs `kind` v0.33.0 or newer (the version upstream pins for 26.10.0), `kubectl` and Docker (or Podman, with `KIND_EXPERIMENTAL_PROVIDER=podman`). An older kind fails at the start with a clear message. It does not download tools or use `sudo`. On Linux it warns if your inotify limits are lower than upstream recommends.

If you remove a values key, narrow its type or enum, or change a default, add a row to [`docs/deprecations.md`](docs/deprecations.md). `make verify` runs `make schema-compat`, which compares the schema and defaults with the last release tag and fails without that row. `make golden-compat` also renders each golden `values.yaml` from the last release with the current chart, and fails if one no longer renders.

## Docs site
The pages in `docs/` also build into a site with mkdocs-material. `mkdocs.yml` sets the nav. A new page needs a nav entry, or the strict build fails. The versions are pinned with hashes in `requirements-docs.txt`; change `requirements-docs.in` and run `make docs-requirements` to re-pin.

```sh
make docs                # strict build into site/ (a broken link fails)
make docs-serve          # preview on http://127.0.0.1:8000
```

CI builds the site on every pull request that touches the docs. Pushes to `main` deploy it to GitHub Pages.

If you change rendered output, run `make golden` and **read the diff** before you commit it.

## Pull requests
- Use [Conventional Commits](https://www.conventionalcommits.org/) in titles: `feat:`, `fix:`, `docs:`, `chore(upstream):`.
- Fill in the pull request template. Link the issue with `Closes #<n>`.
- Add a change fragment, `changes/<issue>.md` (see [`changes/README.md`](changes/README.md)).
- Update the schema, golden scenario and docs in the same PR as the code.
- PRs are squash-merged. The PR title becomes the commit message. The maintainer's own milestone work uses integration branches and `--no-ff` merges instead (see [`docs/development-factory.md`](docs/development-factory.md)).

## Tell us you installed Keelson
Installs by other people are how we measure progress. If you installed Keelson, open an issue with the "I installed Keelson" template. A report that worked will become a "Community-verified" row in the verification ledger. How to report is in [`ADOPTERS.md`](ADOPTERS.md#report-an-install). To list your organisation as an adopter, add your own row to [`ADOPTERS.md`](ADOPTERS.md) by pull request.

## Sign-off (DCO)
We use the [Developer Certificate of Origin](https://developercertificate.org/). Sign each commit with `git commit -s`. This certifies that you have the right to submit the change under the project license.

## AI-assisted contributions
AI-assisted changes are welcome. They follow the same rules and the same review. You are responsible for every line you submit. The maintainer's own workflow is described in [`docs/development-factory.md`](docs/development-factory.md), and what that means for sign-off in [How Keelson is built](docs/how-keelson-is-built.md).

## License
By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).

## Code of conduct
This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
