---
description: Prepare a release on the integration branch and open or update the milestone PR
argument-hint: <semver e.g. 0.1.0> [integration-branch]
---
Prepare release v$1 (arguments: `$ARGUMENTS`).

**Branch.** If a second argument is given (`$2`), use it. Otherwise use the current branch if it is `integration/*`. If the current branch is `main` (a patch release with no integration branch), keep the old flow: make steps 2-3 on a `release/v$1` branch and open the PR `release: v$1` to `main` instead of step 5. Otherwise stop and ask. Never derive the branch from the version number.

1. Check that the branch head is green (`gh api repos/{owner}/{repo}/commits/<head-sha>/check-runs`).
2. Collect `changes/*.md` into a new `CHANGELOG.md` section for v$1 (grouped as Features / Fixes / Upstream / Docs), and delete the fragments.
3. Set `charts/keelson/Chart.yaml` `version: $1`. Commit this as the release commit on the branch (`git commit -s`) and `git push`.
4. For a minor or major release, remind the maintainer to complete `docs/release-checklist.md` (the AKS manual test).
5. Open the milestone PR `release: v$1 (milestone PR)` from the integration branch to `main`, listing the issues merged into it. If a PR from that branch is already open (`gh api 'repos/{owner}/{repo}/pulls?state=open&head={owner}:<branch>'`), update its title and body instead; never open a second one. The maintainer merges it as a merge commit, not squashed. Then the maintainer tags `v$1`, and that triggers `release.yaml`. This command does not merge or tag.
