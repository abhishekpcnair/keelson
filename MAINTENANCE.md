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

The maintainer reviews this line at every release and at least every 3 months.
If the date is older than 6 months, treat the project as unmaintained.

Keelson has one maintainer today. That is a real risk, and the rest of this page plans for it.

## Response targets

> These targets are **proposed, owner to confirm**. Until the owner confirms them, only the
> security acknowledgement time in [`SECURITY.md`](SECURITY.md) is a commitment.

| What | First response | Fix or decision |
|---|---|---|
| Security report (private) | 7 days | A fix or a plan within 30 days |
| Bug that breaks an install or upgrade | 14 days | Next patch release |
| Other bug or feature request | 30 days | Triaged into the [backlog](docs/backlog.md) or closed with a reason |
| New upstream Kubeflow release | — | Bump PR opened within 4 weeks |

These are targets, not guarantees. Keelson is a volunteer project with no paid support.

## How a release is cut

A release does not need the maintainer's laptop. It needs only:

1. Write access to this repository.
2. The steps in the [release checklist](docs/release-checklist.md).
3. A tag `vX.Y.Z` that matches `version` in `charts/keelson/Chart.yaml`.

Pushing the tag runs the `release` workflow. It packages the chart, signs it with keyless cosign
(GitHub OIDC, no stored key), pushes it to `ghcr.io/abhishekpcnair/charts/keelson` and attaches
the image list and SBOMs to the GitHub release. No secret lives outside GitHub Actions.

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
2. **Organisation.** Move the repository to a GitHub organisation with at least two owners.
   GitHub redirects the old repository URL.
3. **Fork.** If nobody takes over, a fork can publish under its own `ghcr.io/<owner>/charts/keelson`.
   Users then change the chart URL once. The old charts stay where they are.

Who can publish today: the repository owner only. This line changes when a co-maintainer joins.

If the maintainer goes silent for 6 months with no status update, anyone may fork and carry on
under the Apache-2.0 licence.
