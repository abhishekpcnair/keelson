# Upstream bump drill (2026-12-01)

Keelson says it stays current with upstream Kubeflow. Until this drill, no bump had ever been done.
This page records a rehearsal of `/upstream-bump` (`.claude/commands/upstream-bump.md`): what was automatic, what was manual, what broke and how long each step took.
This page is the only thing merged from the drill. The re-pin and probe branches stayed local and were never pushed. The pin on `main` stays `26.10.0`.

## What was rehearsed

There is no upstream tag or release candidate newer than `26.10.0`. The newest tags in `kubeflow/manifests` are `26.10.0`, `26.10.0-rc1`, `26.03.1` and `26.03`.
So the drill had two parts, both on local branches cut from `integration/v0.4`:

1. **Synthetic re-pin** (the approved plan). Every checklist step was run with `26.10.0` as both the old and the new tag. This measures the fixed cost of the checklist when nothing changes upstream.
2. **Release-distance probe** (an addition). `upstream.manifestsRef` was set to `26.03.1`, the release before `26.10.0`, and the gates were run against it. This is a bump run backwards. It shows what the gates catch across one real upstream release.

Times are wall-clock times in a 4-CPU container that ran four other `make verify` jobs at the same time.
`make verify` took 13 minutes there. A second run on the same head, at a load average of about 2, took 11 minutes (644 s).
Script and `make` times were measured. Times for reading steps are the agent's elapsed time, rounded up, and a person may need longer.
`make e2e` (step 7) can't run in that container. It is **not yet verified end to end** for this drill.

## Time per step (synthetic re-pin)

| Step | What it does | Automatic? | Time |
|---|---|---|---|
| 1 | `make upstream-cache` for the old and new tag | yes | 3 s per tag |
| 2 | Scout: component table, `example/kustomization.yaml` diff, module paths, Helm chart status | manual (an agent reads files) | 5 min |
| 3 | Set `upstream.manifestsRef` and `Chart.yaml` `appVersion`, then `python3 hack/artifacthub_meta.py --write` (#204) | manual, 3 lines and one command | 1 min |
| 4 | Every module `source.path` exists at the new tag | manual; scripted in the drill (script in #282) | 1 s |
| 5 | Kind script: node image pin, `KIND_VERSION`, cluster config | manual (read and diff) | 5 min |
| 5a | Resources named in `ignoreDifferences` still exist | manual; scripted in the drill (script in #282) | 25 to 40 s |
| 5b | `hack/upstream_watch.py --tool-pins hack/kind-up.sh` | yes | 1 s |
| 5c | `docs/backlog.md` rows (#33, #141, #146, #179) | manual; #179 is also checked by `make kustomize-check` | 5 min |
| 5d | ML Metadata image tag | manual (skipped: still `1.14.0`) | 1 min |
| 5e | Trainer SDK pins, selector and webhooks | manual | 3 min |
| 5f | Client tool pins in `docs/guides/client-tools.md` | manual, needs PyPI for Kale | 5 min |
| 6 | `make golden` and review the diff | yes; review is manual | 6 s (no diff) |
| 7 | `make verify` | yes | 11 to 13 min (under load) |
| 7 | `make e2e` | yes | not run here |
| 8 | Open the PR with labels `type/upstream-bump` and `needs-e2e` | manual | not run (about 5 min) |

Total for the synthetic re-pin: about **30 minutes of checklist work plus one `make verify`**, before e2e.
A real bump also runs the whole e2e matrix in CI. In run 46709178801 on `integration/v0.4`, the release matrix ran 17 rows in parallel and took about 27 minutes wall clock. The `kserve` row was the longest.

## What broke across one real release (probe, 26.03.1 against 26.10.0)

| Gate or step | Result | Fix effort (estimate) |
|---|---|---|
| `make golden` | 386 changed lines in 27 scenarios. Every one is `targetRevision`. | review: 5 min |
| `make namespaces` | 2 failures: the `kserve-ui` path is missing; `kserve` writes to a namespace that `namespaces:` doesn't list | 15 min |
| `make kustomize-check` | 28 failures from 3 causes: the `workspace-kinds` samples ship one more object (`ServiceAccount/default-editor`) in all 26 scenarios that render it; the #179 image guard fires on the KServe kernel-cache agent; the `kserve-ui` path is missing | 30 to 60 min |
| `make rules`, `lint`, `schema` | pass | none |
| Step 4 (module paths) | 1 failure: `applications/kserve/kserve-ui` is missing | counted above |
| Step 5a (`ignoreDifferences` targets) | pass: all 18 named resources exist in the builds at `26.03.1` | none |
| Step 5e (Trainer) | 2 differences that no offline gate catches. Upstream's `pip install` line has no `kubeflow-trainer-api` pin. The `validator.trainer.kubeflow.org` configuration has 3 webhooks, not 4, so `WEBHOOK_COUNT` would be 8, not 9. The selector and the `trainer-webhook` NetworkPolicy are the same. Only `tests/e2e/trainer.sh` would fail (#285) | 10 min |
| `hack/kind-up.sh` node image | at `26.03.1` upstream wrote `KIND_NODE_IMAGE="..."` without the `${KIND_NODE_IMAGE:-...}` default. `kind-up.sh` only reads the second form, so it would stop with its "no pinned KIND_NODE_IMAGE line" error | 10 min |
| Restated profile labels | the upstream file is the same at both tags | none |

Every failure the gates found offline came with a clear message. The step 5e differences were found only by reading, as the checklist asks.
Failures that only show on a cluster are not covered, because e2e was not run. Examples: a renamed `ignoreDifferences` target, webhook or `caBundle` drift, and sync-wave ordering.

The upstream changes between the two tags were large: Notebooks v1 left the example, Workspaces joined it, the KServe UI moved to a new path and 12 components changed version.
An estimate for a bump of that size, before e2e: **3 to 5 hours** of work, plus about 30 minutes for the CI e2e matrix.
The release timeline in #273 asks for v0.6.0 (upstream `27.03`; now v0.7.0, see [ADR 0012](adr/0012-flux-engine.md) point 13) within 2 weeks of the upstream tag, with a hard limit of 4 weeks. The work fits well inside 2 weeks. The risk is finding a free day, not the size of the work.
`MAINTENANCE.md`, `docs/development-factory.md` and #273 give three different targets. #293 makes them agree.

## Re-stated dashboard links (gate for #216)

#216 would re-state upstream's dashboard menu (`applications/dashboard/overlays/istio/patches/configmap.yaml`, about 126 lines) and hide menu entries for disabled modules.
Between `26.03.1` and `26.10.0` that file changed in 24 lines, in 3 hunks:

- the Notebooks entry became Workspaces, and a new WorkspaceKinds entry was added;
- the TensorBoards and Volumes entries were removed;
- the "Create a new Notebook" quick link became "Open Workspaces";
- the Training Operator docs link became Trainer.

So a bump changes more than the file. The filter's map from menu link to module changes too, and so do its golden tests.

To time this, a throwaway toy was built at `26.03.1`, outside this repo. It had a copy of the file, a Helm template that drops menu and quick links whose module is off, a link-to-module map, two golden scenarios (filter off and on), a drift guard (`cmp` against upstream) and a guard that fails on any link with no map entry.
Then the bump to `26.10.0` was replayed on it:

1. The drift guard failed. The file was copied again from `26.10.0`.
2. The map guard failed on `/workspaces/` and `/workspaces/workspacekinds/`. In the map, the `/jupyter/`, `/tensorboards/` and `/volumes/` entries came out and 2 Workspaces entries went in. The quick-link map changed the same way.
3. Both golden scenarios were regenerated. The filter-off diff was exactly upstream's diff. The filter-on diff was the Trainer docs rename only.

The replay changed 4 files and took under a minute of agent time. A person who must decide which module serves each new entry may need 15 to 30 minutes.
The toy leaves out docs, the schema and an e2e check of the menu, and it does not catch a map entry that no link uses any more. With those added, the estimate is still **under an hour per bump**, so the #216 gate is met.
This is a toy measurement, not a timed re-state of the real feature.

## Manual steps that can be automated

Each of these has a follow-up issue:

- One `hack/bump_report.py <old> <new>` that prints steps 2, 4, 5, 5a, 5d, 5e and 5f as a report, and checks that a golden diff changes only `targetRevision` (#282).
- `make kustomize-check` builds what is in `.cache/render`. Run alone after a pin change, it checks the old render and passes. It should fail when the render's `targetRevision` differs from `upstream.manifestsRef` (#283).
- `hack/kind-up.sh` should read both forms of upstream's `KIND_NODE_IMAGE` line (#284).
- Facts written in comments "at 26.10.0" (templates, e2e scripts, health checks) are not in the checklist. A marker and a listing would let the bump find them (#285).

## Automated bump PR claim

Two documents say every upstream release produces an automated bump PR:

- the README on `integration/v0.4`: "every upstream release produces an automated bump PR with an end-to-end test";
- `docs/design/0001-architecture.md`, goal 8: "Every upstream release triggers an automated bump PR with a rendered diff and an e2e run".

Today the weekly `upstream-watch` workflow opens an **issue**, not a PR. The README rewrite in #193 (on `integration/launch`) already drops the sentence. #294 fixes the design doc. This drill edits neither.
