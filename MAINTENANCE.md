# Maintenance

This page says how well Keelson is looked after, and what happens if that changes.
Several Kubeflow distributions went silent instead of saying they had stopped.
Keelson will say so.

## Status

**Status: active.** Last reviewed: 2026-12-01.

The status is one of these:

- **active**: new features, upstream bumps and fixes.
- **maintenance-only**: upstream bumps and security fixes only. No new features.
- **end-of-life**: no more releases. See [End of life](#end-of-life).

The maintainer reviews this line at every release (an item in the
[release checklist](docs/release-checklist.md)) and at least every 3 months.
If the date is older than 6 months, treat the project as unmaintained.

Keelson has one maintainer today. That is a real risk, and the rest of this page plans for it.

## Response targets

| What | First response | Fix or decision |
|---|---|---|
| Security report (private) | 7 days | A fix or a plan within 30 days |
| Bug that breaks an install or upgrade | 30 days | Next patch release |
| Other bug or feature request | 60 days | Triaged into the [backlog](docs/backlog.md) or closed with a reason |
| New upstream Kubeflow release | n/a | A release within 4 weeks of the upstream tag (aim: 2 weeks) |

These are targets, not guarantees. Keelson is a volunteer project with no paid support.

## How a release is cut

A release does not need the maintainer's laptop. It needs only:

1. Write access to this repository.
2. The steps in the [release checklist](docs/release-checklist.md).
3. A `## vX.Y.Z` section in `CHANGELOG.md`, built from the `changes/*.md` fragments
   (see [`.claude/commands/release.md`](.claude/commands/release.md)). The `release` workflow
   takes the release notes from it and fails if it is missing.
4. A tag `vX.Y.Z` that matches `version` in `charts/keelson/Chart.yaml`.

One time only, after the first push of a new package: someone with admin rights on the package
sets the `keelson` package on ghcr.io to public (see the release checklist).

The `tag-release` workflow tags a merged release commit once its CI passes, and starts the `release` workflow on the tag (#328). A tag pushed by hand runs it too. It packages the chart, signs it with keyless cosign
(GitHub OIDC, no stored key), pushes it to `ghcr.io/abhishekpcnair/charts/keelson` and attaches
the image list, and for minor and major releases the SBOM archive, to the GitHub release. The SBOM
archive comes from a separate job, which can fail and need a re-run. That job attests each SBOM to the
chart, or a signed reference for an SBOM over 16 MiB. No secret lives outside GitHub Actions.

Limit today: only the repository owner has write access, and the chart package lives under the
owner's GitHub account. Until a second person gets write access, nobody else can publish to that
path. See [Hand-off plan](#hand-off-plan).

## End of life

If Keelson stops, the maintainer promises to:

1. Announce it **at least 3 months ahead**, in a pinned GitHub issue, in the README and on this page.
2. Point to a successor or a fork, if one exists, and to the plain upstream
   [Kubeflow manifests](https://github.com/kubeflow/manifests) otherwise.
3. Keep making security fixes for the last release during those 3 months.
4. Archive the repository at the end, and keep the published charts and tags in place.

Because Keelson only wraps pinned upstream manifests, your clusters keep running after end of life.
You lose upstream bumps, not your installation.

## Hand-off plan

The maintainer will hand over in this order:

1. **Co-maintainer.** Give write access to a regular contributor, so two people can review and tag.
2. **Organization.** Move the repository to a GitHub organization with at least two owners.
   GitHub redirects the old repository URL, but not the chart path.
3. **Fork.** If nobody takes over, a fork can publish under its own `ghcr.io/<owner>/charts/keelson`.
   The old charts stay where they are.

Steps 2 and 3 move the chart to `ghcr.io/<new-owner>/charts/keelson`. Before the first release
there, update `keelson.selfSource.repoURL` in `charts/keelson/values.yaml` (the `release` workflow
fails if it does not match the new owner) and the cosign identity in the README. Users change
the chart URL, any `selfSource` override, and their `cosign verify` command once.

Who can publish today: see the limit in [How a release is cut](#how-a-release-is-cut).

If the maintainer goes silent for 6 months with no status update, anyone may fork and carry on
under the Apache-2.0 license.
