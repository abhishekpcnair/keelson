# Agents merge pull requests and tag releases (2026-12-16)

The owner gave this decision in a Claude Code session on 2026-12-16. An agent recorded it here and on #73. The owner can reverse it at any time, by a pull request that deletes this file and restores the rows below.

## What changed

- **Merging.** An agent may merge any pull request into `main`, release pull requests included, once CI passes and the reviewer agent approves. A release pull request also needs the e2e release matrix and the `sbom` dry run from the [release checklist](../release-checklist.md) first.
- **Tagging.** The [`tag-release`](https://github.com/abhishekpcnair/keelson/blob/main/.github/workflows/tag-release.yaml) workflow creates the release tag (#328). It tags only a release commit on `main`: one whose Chart.yaml version differs from its parent's, whose version has no tag yet, whose CHANGELOG.md has that version's section, and whose `ci` and `e2e` runs passed. It then starts the `release` workflow on the tag.
- **Plan approvals.** The owner approved the plans of #328, #322, #321, #327, #242, #236, #216, #172 and #204. An agent added the labels.
- **Post-release checks.** Agents run the checks that can be scripted. The AKS manual checks stay open on #185 and are not a gate.

## Why

Agent sessions can't push tags: their sandbox refuses it. Every release waited for a human tag push, and `v0.5.0` stayed untagged for eight days after its merge. The owner wants the project to keep moving without them.

## What stays the same

- The release checklist's "Before the tag" boxes. The merge of the release pull request now stands for them.
- The supply chain: the chart is signed with cosign, and has SLSA provenance and SBOMs. The tag is an annotated tag by `github-actions[bot]`, not a GPG-signed tag.
- A human can still create a signed tag by hand. A tag push publishes as before.
