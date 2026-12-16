# Governance

Keelson is a small project with one maintainer today. This page says how decisions are made, how to become a maintainer, and what happens when a maintainer is away. The maintainers are listed in [`MAINTAINERS.md`](MAINTAINERS.md).

## Principles

- The design doc and its hard rules come first. Read [`docs/design/0001-architecture.md`](docs/design/0001-architecture.md) and [`CLAUDE.md`](CLAUDE.md).
- Work happens in public, on GitHub issues and pull requests.
- A human maintainer is accountable for every merge and every release, whoever or whatever drafted the change.

## How decisions are made

**Day-to-day changes use lazy consensus.** A plan posted on an issue is accepted when a maintainer, or an advisor agent under a recorded delegation, adds the `plan-approved` label and nobody raises a blocking objection on the issue. A pull request merges when a maintainer merges it with CI green. Silence is not a veto, but an objection on the issue must be answered before the work moves on.

**Changes that bend a design principle need an ADR.** Write it in [`docs/adr/`](docs/adr/) from the [template](docs/adr/0000-template.md) and open a pull request. An ADR pull request stays open for at least a week. It is accepted when a maintainer merges it with `Status: accepted`. The issue is labelled `needs-adr` until then. Example: [ADR 0005](docs/adr/0005-helm-sources-for-non-kubeflow-charts.md) allows upstream Helm charts for components that are not Kubeflow's own.

**Delegated decisions are recorded.** The maintainer can delegate a set of decisions for a fixed task, for example to an advisor agent. Each delegation is written down in [`docs/decisions/`](docs/decisions/). Each decision under it is recorded there or on the issue it affects. The maintainer can reverse any of them. Some actions are never delegated: tagging a release, licensing, publishing posts under the maintainer's name, and filing issues on upstream projects.

**When maintainers disagree,** they discuss it on the issue. If they still disagree after a week, the lead maintainer decides and writes down why on the issue.

## Becoming a maintainer

We want more maintainers. A single maintainer is the top risk in the design doc (§17).

1. Contribute for a while: pull requests, reviews of other people's pull requests, triage, or upstream bumps. A rough guide is five merged pull requests over two months, including at least one upstream bump or module change.
2. Ask on an issue, or a maintainer asks you.
3. The existing maintainers agree by lazy consensus on a pull request that adds you to `MAINTAINERS.md` and `.github/CODEOWNERS`.

A maintainer can step down at any time with a pull request that moves them to an "Emeritus" section. A maintainer who has not reviewed or merged anything for six months is asked whether they want to stay.

## When a maintainer is unavailable

- Nothing merges to `main` or is released without a human maintainer. Agents and bots don't fill the gap. Agents may merge into `integration/*` branches, but those reach `main` only through a pull request a maintainer merges.
- Pull requests and issues wait. CI and the weekly upstream check keep running, so the backlog stays visible.
- A maintainer who expects to be away for more than two weeks says so on a pinned issue.
- Security reports still go through [`SECURITY.md`](SECURITY.md). It has the response times.
- If the project has had no maintainer activity for 90 days, treat it as unmaintained. Keelson is Apache-2.0, so anyone may fork it. Please give the fork a different name. Because Keelson only wraps pinned upstream manifests, a user can also move to upstream's own install method at the same Kubeflow tag.

## Changing this document

Changes to this page follow the ADR rule: a pull request, open for at least a week, merged by a maintainer.
