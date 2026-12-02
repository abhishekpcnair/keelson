---
description: Prepare a release PR
argument-hint: <semver e.g. 0.1.0>
---
Prepare release v$ARGUMENTS.

1. Check that `main` is green (`gh run list --branch main --limit 3`).
2. Collect `changes/*.md` into a new `CHANGELOG.md` section for v$ARGUMENTS (grouped as Features / Fixes / Upstream / Docs), and delete the fragments.
3. Set `charts/keelson/Chart.yaml` `version: $ARGUMENTS`.
4. List every row of `docs/verification.md` (Kind tables and Release workflow table) that is not `verified`. If any exist, the version must be a `-beta.N` prerelease, and the CHANGELOG section lists those rows. Stop and tell the maintainer if $ARGUMENTS is a stable version.
5. For a minor or major release, remind the maintainer to complete `docs/release-checklist.md` (the AKS manual test).
6. Open the PR `release: v$ARGUMENTS`. Don't merge it and don't tag. The human maintainer merges it with their own sign-off and creates the signed tag `v$ARGUMENTS` (`docs/release-checklist.md`, "Human sign-off" and "Tag"). The tag triggers `release.yaml`.
