---
description: Prepare a release on the integration branch and open or update the milestone PR
argument-hint: <semver e.g. 0.1.0> [integration-branch]
---
Prepare release v$1 (arguments: `$ARGUMENTS`).

**Branch.** If a second argument is given (`$2`), use it. Otherwise use the current branch if it is `integration/*`. If the current branch is `main` (a patch release with no integration branch), keep the old flow: make steps 2-4 on a `release/v$1` branch and open the PR `release: v$1` to `main` instead of step 6, with the same `gh api repos/{owner}/{repo}/pulls` call and `-f head=release/v$1`. Otherwise stop and ask. Never derive the branch from the version number.

**Check out the branch first.** Integration branch: `git fetch origin && git switch <branch> && git pull --ff-only`. Main mode: `git fetch origin && git switch -c release/v$1 origin/main`, and push it in step 3 with `git push -u origin release/v$1`.

1. Check that the branch head is green. Take the SHA from `git rev-parse origin/<branch>` (main mode: `origin/main`), then `gh api repos/{owner}/{repo}/commits/<sha>/check-runs`. Green means every check run is `completed` with conclusion `success`, `skipped` or `neutral`.
2. Collect `changes/*.md` into a new `CHANGELOG.md` section for v$1 (grouped as Features / Fixes / Upstream / Docs), and delete the fragments.
3. Set `charts/keelson/Chart.yaml` `version: $1`, then run `python3 hack/artifacthub_meta.py --write` to regenerate its Artifact Hub block from the new CHANGELOG section (#204). Commit this as the release commit on the branch (`git commit -s`) and `git push` (main mode: `git push -u origin release/v$1`).
4. List every row of `docs/verification.md` (Kind tables and Release workflow table) that is not `verified`. If any exist, the version must be a `-beta.N` prerelease, and the CHANGELOG section lists those rows. Stop and tell the maintainer if $1 is a stable version.
5. For a minor or major release, remind the maintainer to complete `docs/release-checklist.md` (the AKS manual test).
6. Open the milestone PR `release: v$1 (milestone PR)` from the integration branch to `main`, listing the issues merged into it (`git log --merges --first-parent --oneline origin/main..origin/<branch>`). Open it with `gh api repos/{owner}/{repo}/pulls -f title='release: v$1 (milestone PR)' -f head=<branch> -f base=main -f body=...`. If a PR from that branch is already open (`gh api 'repos/{owner}/{repo}/pulls?state=open&head={owner}:<branch>'`), update its title and body instead with `gh api -X PATCH repos/{owner}/{repo}/pulls/<n> -f title=... -f body=...`; never open a second one. Use `gh api` REST here, not `gh pr create` or `gh pr edit`. This command does not merge or tag. The PR merges as a merge commit, not squashed, after every "Before the tag" box in `docs/release-checklist.md`. An agent may merge it (`docs/decisions/2026-12-16-agents-merge-and-tag.md`). The `tag-release` workflow then tags the merge commit `v$1` and starts `release.yaml` on the tag (`docs/release-checklist.md`, "Tag").
