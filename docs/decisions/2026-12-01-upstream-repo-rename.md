# Upstream repo rename: accept both URLs (2026-12-01)

Issue: #201. Plan: [#201 comment](https://github.com/abhishekpcnair/keelson/issues/201#issuecomment-7319270287). Ruling: [#201 comment](https://github.com/abhishekpcnair/keelson/issues/201#issuecomment-7481042919).

## Context

Upstream renamed `github.com/kubeflow/manifests` to `github.com/kubeflow/community-distribution`. The old URL still works through GitHub's redirect. Evidence, checked on 2026-12-01:

| Fact | Where |
|---|---|
| Both URLs serve the same repository: the same `refs/tags/26.10.0` (`7e4c522f87d2…`) and the same `HEAD`. | `git ls-remote` on both URLs |
| The 26.10.0 tag names the new repo for itself: the README title and links, and CI jobs that run only `if: github.repository == 'kubeflow/community-distribution'`. | `README.md`, `.github/workflows/*.yaml` at `26.10.0` |
| No upstream kustomization uses a remote base on either URL. | `.cache/upstream/26.10.0` |
| The AppProject already takes its upstream entry from `upstream.manifestsRepo`. | `charts/keelson/templates/_engine.tpl`, `keelson.sourceRepos` |
| Only `hack/check_rules.py` compared the URL as a literal: R1 (`DEFAULT_ALLOWED`) and the R5 exception of #223 (`pinned_config_exempt`). | `hack/check_rules.py` |

## Decision

- `hack/check_rules.py` has one list, `UPSTREAM_REPOS`, with both URLs. R1 and the R5 exception use it. Matching stays exact: no `.git` suffix, no other case.
- `hack/upstream_watch.py` stops with a message when `upstream.manifestsRepo` is not in that list.
- The default stays `https://github.com/kubeflow/manifests`, so the default render does not change.
- The AppProject template does not change. It lists the URL the install uses, not both.
- The schema keeps accepting any URI. No `enum`: that would narrow the values API and break an install that uses a mirror.

## Consequences

- The next upstream bump switches the default to the new URL. In the same PR it updates the other mentions of the old URL: `Chart.yaml` `sources`, the `Makefile` `upstream-cache` clone URL, and `.github/workflows/upstream-watch.yaml` (the clone URL and the issue title).
- Binding rule 1 names `kubeflow/manifests` in two places: `CLAUDE.md` hard rule 1 and its copy in `docs/design/0001-architecture.md` §4 ("Wrap, don't copy"). Both get the new name in the owner's `CLAUDE.md` commit or, at the latest, in the bump PR.
- If upstream announces that the redirect ends sooner, a separate issue switches the default in a patch release.
- ArgoCD repo credentials: both repos are public. A credential template for `https://github.com/kubeflow` matches both URLs by prefix.
