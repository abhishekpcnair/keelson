---
description: Implement an approved plan on an issue branch
argument-hint: <issue-number> [base-branch]
---
Implement issue #$1 (arguments: `$ARGUMENTS`).

**Base branch.** Work it out once and use it below:
- (a) If a second argument is given (`$2`), that is the base.
- (b) Otherwise read the milestone title (`gh api repos/{owner}/{repo}/issues/$1 --jq .milestone.title`). Empty output means no milestone: go to (c). The base is `integration/<title>`, with the title used exactly, if `git ls-remote --heads origin integration/<title>` finds it. Example: milestone `v0.4` gives `integration/v0.4`.
- (c) Otherwise (no milestone, or no such branch) stop and ask. Never guess a near match, and never fall back to `main`.

**Steps.**

1. Check that the issue has the `plan-approved` label (`gh issue view $1 --json labels`). If it doesn't, stop and say so.
2. Read the approved plan comment. Follow it. If you need to deviate, stop and explain why, rather than improvising.
3. Run `git fetch origin` and create a branch `<type>/$1-<slug>` from `origin/<base>`.
4. Make the change, following every hard rule in `CLAUDE.md`. Include: the schema update, the golden scenario (`make golden`, then read the diff and confirm it matches the plan), docs, and `changes/$1.md`.
5. Run `make verify`. Fix failures properly; never edit expected output just to make a test pass.
6. If the plan says `needs-e2e`, run `make e2e`. If it cannot run here, it runs in CI on the milestone PR. Only a check CI cannot run (Kind on WSL, AKS) is a deferred check: list it on #185 with the exact command.
7. Commit with conventional commits (`git commit -s`), then `git push -u origin <branch>`. Do not open a PR. Post one issue comment (`gh api repos/{owner}/{repo}/issues/$1/comments -f body=...`) with these fields, in this order: branch, head SHA, base, `make verify` result, deferred checks (or "none"). End it with "No PR."
   **PR mode:** only when the base is `main` (a fix outside a milestone), open the PR instead with `gh pr create`, filling in `.github/pull_request_template.md` and linking it with "Closes #$1". The status comment then ends with the PR link, not "No PR."
8. Say in one line that the next step is `/review $1 <base>` in a **new session** (in PR mode: `/review <pr-number>`).
