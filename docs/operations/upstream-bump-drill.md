# Upstream bump drill (2026-12-01)

Keelson says it stays current with upstream Kubeflow. Until this drill, no bump had ever been done.
This page records a rehearsal of `/upstream-bump` (`.claude/commands/upstream-bump.md`): what was automatic, what was manual, what broke and how long each step took.
Nothing from the drill branches is merged. The pin on `main` stays `26.10.0`.

## What was rehearsed

There is no upstream tag or release candidate newer than `26.10.0`. The newest tags in `kubeflow/manifests` are `26.10.0`, `26.10.0-rc1`, `26.03.1` and `26.03`.
So the drill had two parts, both on local branches cut from `integration/v0.4`:

1. **Synthetic re-pin** (the approved plan). Every checklist step was run with `26.10.0` as both the old and the new tag. This measures the fixed cost of the checklist when nothing changes upstream.
2. **Release-distance probe** (an addition). `upstream.manifestsRef` was set to `26.03.1`, the release before `26.10.0`, and the gates were run against it. This is a bump run backwards. It shows what the gates catch across one real upstream release.

Times are wall-clock times in a 4-CPU container that ran four other `make verify` jobs at the same time. On a quiet machine `make verify` takes about 3 to 4 minutes.
Script and `make` times were measured. Times for reading steps are the agent's elapsed time, rounded up, and a person may need longer.
`make e2e` (step 7) can't run in that container. It is **not yet verified end to end** for this drill.

## Time per step (synthetic re-pin)

| Step | What it does | Automatic? | Time |
|---|---|---|---|
| 1 | `make upstream-cache` for the old and new tag | yes | 3 s per tag |
| 2 | Scout: component table, `example/kustomization.yaml` diff, module paths, Helm chart status | manual (an agent reads files) | 5 min |
| 3 | Set `upstream.manifestsRef` and `Chart.yaml` `appVersion` | manual, 3 lines | 1 min |
| 4 | Every module `source.path` exists at the new tag | manual; scripted in the drill | 1 s |
| 5 | Kind script: node image pin, `KIND_VERSION`, cluster config | manual (read and diff) | 5 min |
| 5a | Resources named in `ignoreDifferences` still exist | manual; scripted in the drill | 40 s |
| 5b | `hack/upstream_watch.py --tool-pins hack/kind-up.sh` | yes | 1 s |
| 5c | `docs/backlog.md` rows (#33, #141, #146, #179) | manual; #179 is also checked by `make kustomize-check` | 5 min |
| 5d | ML Metadata image tag | manual (skipped: still `1.14.0`) | 1 min |
| 5e | Trainer SDK pins, selector and webhooks | manual | 3 min |
| 5f | Client tool pins in `docs/guides/client-tools.md` | manual, needs PyPI for Kale | 5 min |
| 6 | `make golden` and review the diff | yes; review is manual | 6 s (no diff) |
| 7 | `make verify` | yes | 13 min (under load) |
| 7 | `make e2e` | yes | not run here |

Total for the synthetic re-pin: about **30 minutes of checklist work plus one `make verify`**, before e2e.
CI measured about 16.5 minutes for the core e2e row on a 4-CPU runner. A real bump runs the whole matrix.

## What broke across one real release (probe, 26.03.1 against 26.10.0)

| Gate | Result | Fix effort (estimate) |
|---|---|---|
| `make golden` | 386 changed lines in 27 scenarios. Every one is `targetRevision`. | review: 5 min |
| `make namespaces` | 2 failures: the `kserve-ui` path is missing; `kserve` writes to a namespace that `namespaces:` doesn't list | 15 min |
| `make kustomize-check` | 28 failures from 3 causes: the `workspace-kinds` samples ship one more object (`ServiceAccount/default-editor`) in all 26 scenarios that render it; the #179 image guard fires on the KServe kernel-cache agent; the `kserve-ui` path is missing | 30 to 60 min |
| `make rules`, `lint`, `schema` | pass | none |
| `hack/kind-up.sh` node image | at `26.03.1` upstream wrote `KIND_NODE_IMAGE="..."` without the `${KIND_NODE_IMAGE:-...}` default. `kind-up.sh` only reads the second form, so it would stop with its "no pinned KIND_NODE_IMAGE line" error | 10 min |
| Restated profile labels | the upstream file is the same at both tags | none |

Every failure was caught by a gate with a clear message. None needed a cluster to find.
The upstream changes between the two tags were large: Notebooks v1 left the example, Workspaces joined it, the KServe UI moved to a new path and 12 components changed version.
An estimate for a bump of that size, before e2e: **3 to 5 hours** of work. That is well inside the 8-week target in `MAINTENANCE.md`.

## Re-stated dashboard links (gate for #216)

#216 would re-state upstream's dashboard menu (`applications/dashboard/overlays/istio/patches/configmap.yaml`, about 126 lines).
Between `26.03.1` and `26.10.0` that file changed in 24 lines (4 hunks: Notebooks became Workspaces, TensorBoards and Volumes left, Training Operator became Trainer).
With a `kustomize-check` drift guard like the one for the profile labels, re-stating it takes about 15 to 30 minutes per bump.
This is an estimate: the file does not exist yet, so no re-state was timed. It is under the one-hour limit.

## Manual steps that can be automated

Each of these has a follow-up issue:

- One `hack/bump_report.py <old> <new>` that prints steps 2, 4, 5, 5a, 5d, 5e and 5f as a report, and checks that a golden diff changes only `targetRevision` (#282).
- `make kustomize-check` builds what is in `.cache/render`. Run alone after a pin change, it checks the old render and passes. It should fail when the render's `targetRevision` differs from `upstream.manifestsRef` (#283).
- `hack/kind-up.sh` should read both forms of upstream's `KIND_NODE_IMAGE` line (#284).
- Facts written in comments "at 26.10.0" (templates, e2e scripts, health checks) are not in the checklist. A marker and a listing would let the bump find them (#285).

## README claim

The README on `integration/v0.4` says "every upstream release produces an automated bump PR with an end-to-end test".
Today the weekly `upstream-watch` workflow opens an **issue**, not a PR. The README rewrite in #193 (on `integration/launch`) already drops that sentence, so this drill does not edit the README.
