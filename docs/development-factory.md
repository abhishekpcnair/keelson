# Development factory

This is how work moves from an idea to a release in this repo. Two kinds of worker take part: **the maintainer**, who owns decisions and approvals, and **Claude Code sessions**, which do the building. Every stage has a slash command, an output, and a gate it has to pass.

```
 intake ─▶ triage ─▶ plan ─▶ [approve] ─▶ implement ─▶ verify ─▶ review ─▶ [approve] ─▶ merge ─▶ release
   ▲                                                                                         │
   └──────────── upstream-watch (weekly bot) ◀── learn (CLAUDE.md lessons, ADRs) ◀───────────┘
```

## Roles

| Role | Who | Owns |
|---|---|---|
| Maintainer | @abhishekpcnair | Scope, approving plans, final review, releases |
| Builder | A Claude Code session | Plans, code, tests, docs, PR description |
| Reviewer | The `reviewer` subagent (fresh context) | An independent check against the design rules and the PR checklist |
| Scout | The `upstream-scout` subagent | Reading upstream changes and summarising their impact |
| Gatekeeper | GitHub Actions | Lint, schema, golden, rules, e2e |
| Intake bot | `upstream-watch.yaml` | Opening `upstream-bump` issues and the weekly image issue |

## Stages

### 0. Intake
- Every piece of work starts as a GitHub issue, opened from a template: `feature`, `bug` or `upstream-bump`.
- `upstream-watch.yaml` opens `upstream-bump` issues automatically when `kubeflow/manifests` gets a new release tag.
- Each week it also asks each registry for every pinned image (#211). When an image does not resolve, it opens one issue labelled `type/upstream` and `module/release`, comments on it each week, and closes it when every image resolves again.

### 1. Triage: `/triage <issue>`
- Classifies the issue (`type/*`, `module/*`, `size/S|M|L`), checks it against the goals and non-goals in the design doc, and proposes a milestone.
- **Gate:** an issue that conflicts with the design principles is labelled `needs-adr` and goes no further until an ADR has been accepted.

### 2. Plan: `/plan <issue>`
- The builder posts a plan as an issue comment, following `.claude/commands/plan.md`: files touched, values/schema changes, translation changes, golden scenarios affected, tests, docs, and risks.
- **Gate (human):** the maintainer adds the `plan-approved` label. No implementation starts without it.

### 3. Implement: `/implement <issue>`
- Branch: `<type>/<issue>-<slug>` (e.g. `feat/12-dex-entra-connector`).
- Rules: one issue per branch, roughly 400 changed lines at most (rendered golden output doesn't count), conventional commits.
- The change must include: code, a schema update, a golden scenario or an update to one, docs, and a `changes/<issue>.md` fragment.

### 4. Verify: `/verify`
- Runs `make verify`: `lint` (`helm lint`), `schema` (reject cases), `golden-check` (the golden diff), `kubeconform`, `rules` (`hack/check_rules.py`, plus `hack/check_downloads.py`: every `curl` download in CI and `hack/` retries and is checked against a pinned sha256), `kustomize-check`, `namespaces` (`hack/check_namespaces.py`), `health-check`, `schema-compat`, `golden-compat` and `error-codes` (`hack/check_error_codes.py`).
- The hack tools retry a `kustomize build` whose error names a remote resource (5 retries, 5 s apart, `hack/kustomize_run.py`); other build errors fail at once.
- Optionally runs `make e2e`: Kind plus ArgoCD sync plus smoke tests. This is required for module, auth or upstream-bump changes.
- **Gate:** every check is green locally before the branch is merged into the integration branch.

### 5. Review
- The `reviewer` subagent reviews the diff in a **fresh context** (it never sees the builder's reasoning) against `.claude/agents/reviewer.md`. Its findings go on the issue as a comment (or on the PR, when there is one).
- CI must pass on the milestone PR: the `verify` job is required; `e2e` is required on PRs labelled `needs-e2e`.
- **Gate (human):** the maintainer approves the milestone PR. A single issue merge into the integration branch needs the cold review and `make verify`, not a separate approval.

### 6. Merge
- An issue branch merges into its integration branch with `--no-ff` (see "Parallel work" below). The milestone PR then merges the integration branch into `main`.

### 7. Release: `/release <version>`
- Collects the `changes/*.md` fragments into `CHANGELOG.md` and bumps `Chart.yaml` (`version`, and `appVersion` if upstream changed). Merging the release PR makes the tag: the `tag-release` workflow tags the merge commit once its CI passes (#328).
- `release.yaml` packages the chart, pushes it to GHCR as OCI, signs it with cosign, attests SLSA build provenance and creates the GitHub release.
- **Gate:** the release PR merges only after every "Before the tag" box in `docs/release-checklist.md`. An agent may merge it, and the `tag-release` workflow tags it (owner decision, [2026-12-16](decisions/2026-12-16-agents-merge-and-tag.md); why: [How Keelson is built](how-keelson-is-built.md)).
- **Gate (human):** the AKS manual checklist (`docs/release-checklist.md`) has been completed for minor releases.

### 8. Learn
- When a reviewer finding or a CI failure happens twice, add a rule to `CLAUDE.md` → "Lessons", or a check to `hack/check_rules.py`.
- Decisions that bend a design principle become ADRs in `docs/adr/`. Add each new ADR, and each dated record in `docs/decisions/`, to `nav` in `mkdocs.yml`, or the strict docs build fails.

## Workflow rules
- Pin every `uses:` to a full commit SHA, with the tag as a comment: `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`. `make rules` (W1) fails on a tag, a branch, or a SHA without the tag comment. Dependabot updates the SHA and the comment.
- The one exception is `slsa-github-generator` (#243): its two generator workflows are pinned by an exact `@vX.Y.Z` tag, because `slsa-verifier` checks that tag. A bump of that tag (by Dependabot or by hand) must also update `SLSA_GENERATOR_SHA` in `release.yaml`, or the release dry run fails at the tag check. On a Dependabot or fork pull request, GitHub may instead refuse the workflow when the run starts, because the generators' jobs ask for `id-token: write`; this is not yet verified end to end.
- Grant no write scope at workflow level. Grant it on the job that needs it. A dry run (a pull request or a manual run) gets a read-only token.
- `scorecard.yaml` runs OpenSSF Scorecard weekly, on push to `main` and on branch-protection changes, and publishes the results.

## The upstream-bump loop (the reason this project exists)

1. The weekly bot finds a new `kubeflow/manifests` tag and opens an `upstream-bump` issue with the component table and the changed `example/kustomization.yaml` entries.
2. `/upstream-bump <tag>`:
   - The `upstream-scout` subagent reads the upstream release notes and the diff and produces an impact summary (renamed paths, removed overlays, new components, newly available upstream Helm charts).
   - The builder bumps `upstream.manifestsRef` and fixes module paths, then re-renders the golden scenarios and checks every patch (reapply, rewrite, or delete if it was fixed upstream).
   - Re-checks every comment marked `upstream-fact:` at the new tag (`git grep -n upstream-fact:`, #285).
   - Runs `make kind-cache-registries-check`, and `make kind-cache-registries` if the registry list of the local Kind image cache is stale (#251).
   - Runs `make e2e`.
3. A PR is opened with the impact summary, the golden diff and the e2e result.
4. **Target:** merged and released within four weeks of the upstream release, aiming for two (the same target as `MAINTENANCE.md` and #273).

The first rehearsal of this loop, with the time per step and what broke, is in [the bump drill](upstream-bump-drill.md).

## Parallel work, WIP limits and cadence
Several issues can be built at the same time. These rules keep that safe. They cover the maintainer's own milestone work. Pull requests from outside contributors are still squash-merged (see `CONTRIBUTING.md`).

- **One issue per branch.** Each issue gets its own branch, cut from the milestone's integration branch. Example: `feat/12-dex-entra-connector` from `integration/v0.4`.
- **One merge per issue.** A finished, reviewed branch is merged into the integration branch with `git merge --no-ff`, so each issue stays one visible merge commit.
- **One PR per release.** The integration branch reaches `main` through one milestone PR. That PR carries the full CI run and the maintainer's approval.
  The milestone PR is packaging only. The "one issue per PR" rule in `CLAUDE.md` still holds per issue branch: one branch, one cold review and one `--no-ff` merge per issue.
- **At most two untagged milestones.** Work can run on the next milestone while the current one waits for its tag, but not on a third.
- **WIP cap.** At most 3 chart-touching and 6 total issue branches or PRs wait for the maintainer at once (built and reviewed, but not merged). Further work queues: no new branch is cut until one of them merges.
- **Fast lane.** CI, harness, docs and test changes can keep their plan in the issue body instead of a separate plan comment. The issue still needs `plan-approved`, given the same way as in stage 2. Limits: about 150 lines and 5 files, and no change to rendered output. The issue, a cold review and `make verify` are still required. Issues in this lane carry the `fast-lane` label.
- **Deferred checks.** Only a check that cannot run on GitHub-hosted runners (for example Kind on WSL, or AKS) may be deferred. It is listed on #185 with the exact command and run when the machine is available. A check the CI e2e matrix can run is never deferred, and no stable tag ships with a deferred check.

Cadence:
- Suggested cadence: a weekend block for implement/verify; weeknights for triage, plan and review.
- Releases: a patch release whenever needed; a minor release per upstream release or per roadmap milestone.

## Using Claude Code well (Max plan)
- **One stage per session.** Start a new session (or `/clear`) between plan, implement and review, so each stage has a clean context and the reviewer stays independent.
- Upstream checkouts live in `.cache/upstream/<tag>` (gitignored, `make upstream-cache`). Search them with grep; don't paste them into the conversation.
- `CLAUDE.md` is the contract. Keep it short and current.
- Running Kind locally takes about 16 GB of RAM for a full install. Use `make e2e MODULES=core` to test a subset.

## Labels
`type/feature` `type/bug` `type/upstream-bump` `type/docs` `type/chore` · `module/<name>` · `size/S|M|L` · `plan-approved` · `fast-lane` · `needs-adr` · `needs-e2e` · `e2e-release` · `good first issue`

## Definition of done
- [ ] Linked issue with an approved plan
- [ ] `make verify` green; e2e green if required
- [ ] Schema, golden scenario, docs and change fragment updated
- [ ] Values reference regenerated (`make values-ref`) after any schema change or module file change
- [ ] Reviewer subagent findings addressed or answered
- [ ] No unpinned sources, no copied upstream templates, no forked images
- [ ] Maintainer approved
