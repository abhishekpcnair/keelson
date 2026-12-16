# How Keelson is built

Keelson is built with a lot of help from AI agents. This page says plainly what the agents do, what a human does, and what is checked by machines. The full process is in [`development-factory.md`](development-factory.md).

## Who does what

| Work | Who |
|---|---|
| Plans, code, tests, docs and pull request text | Drafted by AI agents (Claude Code sessions) |
| First review of each pull request | A separate AI reviewer agent, in a fresh context that never sees the builder's reasoning |
| Approving a plan (`plan-approved` label) | A human maintainer, or an advisor agent under a written delegation (see below) |
| Merging a pull request into `main` | A human maintainer, or an agent once CI passes and the reviewer agent approves (owner decision, [2026-12-16](decisions/2026-12-16-agents-merge-and-tag.md)) |
| Tagging and publishing a release | The `tag-release` workflow, when a release pull request is merged and its CI passed (#328). A maintainer can still push a signed tag by hand |
| Filing issues on upstream projects, licensing, public posts | A human maintainer only |

The maintainers are listed in [`MAINTAINERS.md`](https://github.com/abhishekpcnair/keelson/blob/main/MAINTAINERS.md). Decisions follow [`GOVERNANCE.md`](https://github.com/abhishekpcnair/keelson/blob/main/GOVERNANCE.md).

## Delegated decisions

For some stretches of work the maintainer delegates plan approvals and design calls to an advisor agent. Each delegation is recorded in [`docs/decisions/`](https://github.com/abhishekpcnair/keelson/tree/main/docs/decisions). Each decision is recorded there or on the affected issue. Example: [`2026-11-29-advisor-run-to-v0.3.md`](decisions/2026-11-29-advisor-run-to-v0.3.md). The maintainer can reverse any of them. Until 2026-12-16 tags were never delegated; see [`2026-12-16-agents-merge-and-tag.md`](decisions/2026-12-16-agents-merge-and-tag.md).

## Sign-off

Every commit carries a DCO `Signed-off-by` line (`git commit -s`). A sign-off by an agent certifies nothing: an agent can't take legal responsibility for a change. Since 2026-12-16 the owner takes responsibility for agent merges and release tags through a standing decision ([`2026-12-16-agents-merge-and-tag.md`](decisions/2026-12-16-agents-merge-and-tag.md)), not by signing off each release merge and tag.

[`release-checklist.md`](release-checklist.md) has the exact steps.

## What machines check

Agents make mistakes, so most rules are checked by code, not by trust:
- `make verify` runs on every pull request: `helm lint`, schema reject cases, the golden snapshot diff, `kubeconform`, the hard rules (`hack/check_rules.py`), a `kustomize build` of every patched module against the pinned upstream, the namespace lists, the ArgoCD health scripts and the values reference.
- Golden snapshots (`tests/golden/`) show every change to rendered output in the pull request diff.
- End-to-end tests (`tests/e2e/`) install Keelson on Kind with ArgoCD and run smoke tests. The release matrix in the `e2e` workflow is the e2e gate for a release.

## What is not yet proven

The agents' sessions can't run Kind, so a change can merge before its end-to-end test has run. When that happens:
- its docs say that no end-to-end run has passed yet, and the [verification ledger](verification.md) gets a row for it;
- the commands for the missing run are posted on the issue for the maintainer;
- the release checklist does not let a release out until the e2e release matrix is green.

The [verification ledger](verification.md) has one row per claim, with its last green run ([#194](https://github.com/abhishekpcnair/keelson/issues/194)). `make verify` fails when a page has such a note and no ledger row names it.

## Contributing with AI

You may use AI tools too. The rules are the same for everyone: one issue per pull request, `make verify` green, and you are responsible for every line you submit. See [`CONTRIBUTING.md`](https://github.com/abhishekpcnair/keelson/blob/main/CONTRIBUTING.md).
