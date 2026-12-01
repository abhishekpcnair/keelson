---
description: Independent review of an issue branch or a PR by the reviewer subagent
argument-hint: <issue-or-pr-number> [base-branch]
---
Review #$1 (arguments: `$ARGUMENTS`). Don't pass on your own opinion of the change.

First check whether #$1 is a PR: `gh api repos/{owner}/{repo}/issues/$1 --jq '.pull_request != null'`.

**PR.** Use the `reviewer` subagent to review PR #$1. Give it only the PR number. When it returns, post its findings as one PR comment with `gh pr comment $1`.

**Issue.**
1. Find its branch: `git ls-remote --heads origin '*/$1-*'`. If there is not exactly one match, list what you found, stop and ask.
2. Work out the base. If a second argument is given (`$2`), that is the base. Otherwise the base is `integration/<milestone title>`, with the title used exactly, if that branch is on `origin`. Otherwise stop and ask. Never guess a near match, and never fall back to `main`.
3. Use the `reviewer` subagent. Give it only the issue number, the branch and the base.
4. Post its findings as one issue comment (`gh api repos/{owner}/{repo}/issues/$1/comments -f body=...`).
5. End the comment with the next step. If nothing is blocking, that is `git switch <base> && git pull --ff-only && git merge --no-ff origin/<branch> && git push`. Print it; this command does not merge.

In both cases, group the findings as **Blocking / Should fix / Nits**. Don't fix anything in this session.
