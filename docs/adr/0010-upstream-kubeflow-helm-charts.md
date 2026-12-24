# ADR 0010: Upstream Kubeflow Helm charts: what Keelson adds, and when a module switches source

- Status: accepted
- Date: 2026-12-01
- Issue: #217

## Context
Kubeflow modules use Kustomize sources ([ADR 0002](0002-kustomize-sources-in-v0-1.md)). Each one records `upstreamHelmChart`. `CLAUDE.md` says no module switches to an upstream chart without an ADR. This is that ADR.

All facts below were read in `kubeflow/manifests` at tag `26.10.0` (commit `7e4c522`, 2026-11-06). Paths are relative to that tag. Object counts come from `helm template` (helm v4.3) and `kustomize build` (v5.8.1).

| # | Fact | Where |
|---|---|---|
| F1 | The tag has 24 charts: 21 under `applications/` and `common/`, 3 under `experimental/`. Every chart is version `0.1.x`, except katib `0.18.0`. | every `Chart.yaml` |
| F2 | Upstream's own text does not call the charts beta. The top-level README says "experimental Helm charts for selected components are available", and links to `experimental/helm/`. | `README.md:54` |
| F3 | Four chart READMEs still say draft: pipelines ("not administrator-ready"), kserve-ui, knative-serving and knative-eventing. The others have no status line. | `applications/pipeline/helm/README.md:3`, `applications/kserve/kserve-ui/helm/README.md:53`, `common/knative/knative-serving/helm/README.md:112`, `common/knative/knative-eventing/helm/README.md:79` |
| F4 | Most charts are payloads of the Kustomize build, loaded with `.Files.Get`. "Kustomize remains the source of truth." Their values are switches such as `scenario`, `crds.enabled` and `install.enabled`. 16 of the 21 charts use `.Files.Get` or a payload subchart. | `applications/pipeline/helm/README.md:12-21` |
| F5 | The payloads match the Kustomize build: pipelines 144 = 144 (`install.enabled=true`), katib 30 = 30, dashboard 39 = 39, kubeflow-roles 6 = 6. | built for #217 |
| F6 | Upstream CI compares each chart with Kustomize. Each chart has a `ci/comparison.yaml` that names the Kustomize paths, the values and the known differences of each scenario. | `tests/helm_kustomize_compare.py`, `<chart>/ci/comparison.yaml` |
| F7 | Two paths Keelson uses are not compared. oauth2-proxy is compared only for `overlays/m2m-dex-and-kind`; Keelson uses `overlays/m2m-dex-only`. `workspace-kinds` (`applications/workspaces/upstream/controller/samples`) is in no scenario. | `common/oauth2-proxy/helm/ci/comparison.yaml`, `applications/workspaces/helm/ci/comparison.yaml` |
| F8 | The dex, oauth2-proxy and hub charts take secrets as plain values. In an ArgoCD `valuesObject` they would sit in the Application, which breaks hard rule 6. | `common/dex/helm/values.yaml:48,52`, `common/oauth2-proxy/helm/values.yaml:7,9`, `applications/hub/helm/values.yaml:6` |
| F9 | The cert-manager and spark charts depend on remote charts (`charts.jetstack.io`, `kubeflow.github.io/spark-operator`). | `common/cert-manager/helm/Chart.yaml:17`, `applications/spark/spark-operator/helm/Chart.yaml:16` |
| F10 | The charts are tested with `helm install`, `helm upgrade` and `helm uninstall`. ArgoCD renders with `helm template` and keeps no Helm release. So: (a) `kubeflow-namespaces` calls `lookup` on Namespaces, which finds nothing under ArgoCD; (b) pipelines installs its CRDs first, then the rest; istio, kserve and knative-serving install in steps too; (c) `helm.sh/resource-policy: keep` and upstream's upgrade and rollback checks are about a Helm release. | `common/kubeflow-namespace/helm/templates/_helpers.tpl:8`, `applications/pipeline/helm/README.md:35`, `common/istio/helm/README.md:9`, `applications/kserve/kserve/helm/README.md:68`, `common/knative/knative-serving/helm/README.md:25` |
| F11 | Charts and Keelson modules don't map one to one. One istio chart (7 scenarios) covers 5 Keelson modules. Trainer is 3 charts (`helm-crds`, `helm`, `helm-runtimes`) and one Keelson module. The workspaces chart renders no `WorkspaceKind`, so module `workspace-kinds` has no chart content (`helm template` gives 0). | `common/istio/helm/ci/comparison.yaml`, `applications/trainer/helm/README.md:70-72`, `applications/workspaces/helm` |
| F12 | Issue #217 reports that upstream announced a Helm beta outside the tag. **Not verified**: it could not be read from the GitHub API here, and the tag's own text does not say it (F2, F3). | #217 |

Keelson facts:
- The engine takes a `helm` source only as a chart from a Helm or OCI repo ([ADR 0005](0005-helm-sources-for-non-kubeflow-charts.md); `charts/keelson/templates/_engine.tpl:65,310-317`). It has no source for a chart at a git path, such as `applications/katib/helm` in `kubeflow/manifests`.
- Translations reach a Helm source only as `helm.valuesObject` (design §5.2). ArgoCD applies no Kustomize patches to a Helm source.
- 10 Kubeflow modules have translations: cert-manager, dashboard, dex, oauth2-proxy, kubeflow-istio-resources, pipelines, workspace-kinds, model-catalog, model-registry and kserve.
- 14 `kustomize` modules list `keep` ([ADR 0011](0011-argocd-never-prunes-crds-and-pvcs.md)): ArgoCD never prunes their CRDs, PVCs or Namespaces. `keep` works only for `source.type: kustomize`; `helm` modules get no `Prune=false` (ADR 0011 point 6, `charts/keelson/modules/README.md:22`).
- Nothing in `hack/` or `templates/` reads `upstreamHelmChart`. It only tracks the chart.

## Decision

### 1. What Keelson adds
Keelson is not "a Helm chart for Kubeflow". An upstream chart installs one component, with `helm install`. Keelson adds:
- the ArgoCD layer: Applications, sync waves, `dependsOn`, the AppProject allowlist and health checks;
- intent values with a schema (`domain`, `auth.connectors`, `profiles`, `database` and more), translated into changes across modules;
- tested upgrades: `make schema-compat`, the upgrade check and golden diffs;
- a signed chart, SBOMs, provenance and the weekly image check;
- one e2e row per module.

The module source (a Kustomize path or a chart) is an implementation detail. A switch never changes user values. This keeps the consequence of ADR 0002.

Most charts at 26.10.0 are payloads of the Kustomize build (F4). A switch gains little until a chart exposes real values. That is why C3 exists, and why the candidates below have no translations.

### 2. Switch criteria
A Kubeflow module moves to an upstream chart only when **all** of C1 to C7 hold at the pinned tag. Each one is checked from the tag or from CI.

- **C1 Status.** Both hold:
  - (a) the chart's README, its `Chart.yaml` and the top-level README do not call it draft, experimental or beta;
  - (b) the top-level README, or the distribution's install instructions, name the chart as a way to install the component. Scenario or namespace notes inside a chart README do not count, such as "Only `platform` is supported" or "Fresh platform installation: the only supported path".

  A `0.x` chart with no such text fails C1. At 26.10.0 every chart fails (b) (F2).
- **C2 Coverage.** The module's exact `source.path` is in one scenario's `kustomize:` list in the chart's `ci/comparison.yaml`. Keelson uses that scenario's values. Each `knownDifferences` entry that touches a deployed resource is listed in the switch PR.
- **C3 Value parity.** Every translation on the module is expressible as chart values, so no Kustomize patch is needed. A module with no translations meets C3.
- **C4 Rule fit.**
  - No secret value is needed (hard rule 6, F8).
  - No new chart repo is needed, or it is added under ADR 0005 point 4 (F9).
  - No `HEAD`, `main`, `master` or `latest` (hard rule 3).
- **C5 ArgoCD fit.** The chart renders correctly with `helm template` and no cluster. It does not rely on `lookup`, hooks or an install in steps (F10). A module with `keep` ([ADR 0011](0011-argocd-never-prunes-crds-and-pvcs.md)) keeps `Prune=false` on the same objects after the switch.
- **C6 No drift.** Keelson's golden diff for the module is empty, or the PR explains every remaining line. `make kustomize-check` and `make namespaces` still pass. Two causes of drift are known:
  - Kustomize content-hash suffixes on ConfigMap and Secret names. A chart with `helmUsesKustomizeNameHashes: false` renders other names.
  - A chart that renders no Namespace where the Kustomize path does.

  A renamed or dropped object is drift. It is never "explained" without a C7 upgrade run that shows nothing was pruned or recreated.
- **C7 Proof.** The switch PR adds a `pending-owner-run` row to the [verification ledger](../verification.md) when it opens. It does not merge until that row is `verified`: the module's e2e row is green, and the upgrade check passes from the last release, on the Kustomize source, to the Helm source, with no resource recreated.

One module per PR. The Kustomize source stays available for one release after the switch (design §17, risk "Upstream Helm charts change shape").

### 3. Timing
No module switches before v1.0.0. This matches the roadmap. At 26.10.0 C1 fails for every chart.

Each `/upstream-bump` re-checks C1, C2 and C5 and updates the status table below. A switch never blocks or delays an upstream bump. If it would, the module stays on Kustomize.

### 4. Candidate order
This is a candidate list, not a commitment. It is re-made from the status table at each bump. A module not on the list may go first if it meets C1 to C7.

1. `kubeflow-roles`: 6 = 6 objects, no translations, covered.
2. `katib`: 30 = 30 objects, no translations, covered, no draft text. It has `keep: [crds, pvcs]` (point 5).
3. `dashboard`: 39 = 39 objects, covered. Its translation maps to `profileController.namespaceLabels`. Its ConfigMaps have no hash suffix in the chart (C6). It has `keep: [crds]` (point 5).
4. `trainer`: no translations, `keep: [crds]` (point 5). The three charts must first map onto one module, or the module splits (F11).

These stay on Kustomize until the named blocker clears (details in the table):
- the istio family and `kubeflow-namespace`: one chart for five modules, installs in steps, `lookup`;
- cert-manager and cert-manager-kubeflow: remote chart dependency;
- dex and oauth2-proxy: secret values; oauth2-proxy is not covered;
- pipelines: draft, CRDs first, `database` has no values;
- model-catalog and model-registry: database password value; the registry chart refuses any namespace but `kubeflow-user-example-com`;
- workspace-kinds: the chart does not render its WorkspaceKinds (F7, F11);
- knative-serving and kserve-ui: draft;
- kserve: installs in three revisions; the ART explainer is `latest` with no value to pin it;
- workspaces: `keep: [crds]` (point 5), and its README says migrating a Kustomize install is out of scope (C7).

Out of scope: `keelson-*` modules ([ADR 0004](0004-keelson-owned-resources.md)) and `mlflow` (ADR 0005, already Helm).

### 5. Engine prerequisite
The first switch needs a source for a chart at a git path. That is an engine change with its own issue and plan. It is a prerequisite, not a design here:
- The pin is the `kubeflow/manifests` tag. One `upstream.manifestsRef` still moves every module. The chart `version` is recorded, but it is not the pin. This restates ADR 0005 point 3 for this source.
- `hack/check_rules.py` R1, R2 and R5 cover the new source before any module uses it.
- The repo is `https://github.com/kubeflow/manifests`, which is already allowlisted.
- ADR 0011 `keep` coverage for helm sources. Today a `helm` module gets no `Prune=false`. A module with `keep` does not switch until the new source keeps that protection (C5).

Example: what ArgoCD would get for katib. Illustration; not built.

```yaml
# today (Kustomize)
source:
  repoURL: https://github.com/kubeflow/manifests
  targetRevision: 26.10.0
  path: applications/katib/upstream/installs/katib-with-kubeflow
# after a switch (upstream chart at the same tag)
source:
  repoURL: https://github.com/kubeflow/manifests
  targetRevision: 26.10.0
  path: applications/katib/helm
```

### 6. Rule text
The "drafts" bullet in `CLAUDE.md` is replaced. It now points here.

### Relation to earlier decisions
- **ADR 0002** keeps its decision. C1 to C7 replace its three switch conditions and the three in design §11.
- **ADR 0005** alternative D ("allow `helm` for Kubeflow components") stays rejected until a module meets C1 to C7. Point 1 now points here.
- **ADR 0011** keeps its decision. Its point 6 (no `keep` for `helm` modules) is why C5 and point 5 ask for `keep` coverage first.
- **Hard rule 1** does not change. Workloads still come only from `kubeflow/manifests` at a pinned tag.

## Status at 26.10.0
One row per Kubeflow module with an `upstreamHelmChart`. C6 and C7 are "not run" for every row. C1 is "no" for every row: neither the top-level README nor the install instructions name a chart as a way to install a component (`README.md:54` names only `experimental/helm/`).

References (paths at the tag):
- C1 draft text: [d1] `applications/pipeline/helm/README.md:3`, [d2] `applications/kserve/kserve-ui/helm/README.md:53`, [d3] `common/knative/knative-serving/helm/README.md:112`.
- C2: the chart's `ci/comparison.yaml`. The cell names the scenario.
- C3: [t0] no `translations` in `charts/keelson/modules/<module>.yaml`; [t1] `applications/dashboard/helm/values.yaml:68`; [t2] `common/istio/helm/values.yaml` has no Gateway host or TLS value; [t3] `applications/pipeline/helm/README.md:21`; [t4] `applications/hub/helm-catalog/values.yaml` has no value to drop the demo init container; [t5] `applications/hub/helm/templates/validate.yaml:5`; [t6] `applications/kserve/kserve/helm/values.yaml` has no value for the ART explainer image (Keelson's `kserve` translation pins it, #223).
- C4: [s0] no secret value in the chart's `values.yaml` and no remote dependency in its `Chart.yaml`; [s1] `common/cert-manager/helm/Chart.yaml:17`; [s2] `common/dex/helm/values.yaml:48,52`; [s3] `common/oauth2-proxy/helm/values.yaml:7,9`; [s4] `applications/hub/helm/values.yaml:6`, `applications/hub/helm-catalog/values.yaml:6`; [s5] `applications/kserve/kserve/helm/charts/kserve-payload/manifests/platform-resources.yaml:1203` ships `"defaultImageVersion": "latest"`.
- C5: [r0] rendered offline with the scenario's values, in the scenario's namespace, and no `lookup` or `helm.sh/hook` in the chart; [r1] `common/kubeflow-namespace/helm/templates/_helpers.tpl:8`; [r2] `applications/pipeline/helm/README.md:35`; [r3] `common/istio/helm/README.md:9`; [r4] `common/knative/knative-serving/helm/README.md:25`; [r5] `applications/kserve/kserve/helm/README.md:68`.
- Notes: [n1] `applications/workspaces/helm/README.md:125`; [n2] `applications/workspaces/helm/README.md:124` ("Fresh platform installation: the only supported path") is a namespace note, so it does not meet C1(b); [k] the module lists `keep` (ADR 0011), which a `helm` source does not cover yet (point 5).

| Module | Chart | C1 | C2 | C3 | C4 | C5 | Blocker besides C1 |
|---|---|---|---|---|---|---|---|
| cert-manager | `common/cert-manager/helm` | no | yes, `base` | not checked (subchart not in the cache) | no [s1] | not checked (needs the remote dependency) | C4: remote chart repo |
| cert-manager-kubeflow | `common/cert-manager/helm` | no | yes, `existing-cert-manager` | yes [t0] | no [s1] | not checked (needs the remote dependency) | C4: remote chart repo |
| cluster-local-gateway | `common/istio/helm` | no | yes, `cluster-local-gateway` | yes [t0] | yes [s0] | no [r3] | C5; one chart for five modules (F11) |
| dashboard | `applications/dashboard/helm` | no | yes, `platform` (2 known differences) | yes [t1] | yes [s0] | yes [r0] | C5: `keep` [k]; C6 name hashes |
| dex | `common/dex/helm` | no | yes, `oauth2-proxy` (3 known differences) | not checked | no [s2] | yes [r0] | C4: secret values |
| istio-crds | `common/istio/helm` | no | yes, `crds` | yes [t0] | yes [s0] | no [r3] | C5; one chart for five modules |
| istio-namespace | `common/istio/helm` | no | yes, `base` (with two other paths) | yes [t0] | yes [s0] | no [r3] | C5; one chart for five modules |
| istio | `common/istio/helm` | no | yes, `oauth2-proxy` (with two other paths) | yes [t0] | yes [s0] | no [r3] | C5; one chart for five modules |
| katib | `applications/katib/helm` | no | yes, `platform` | yes [t0] | yes [s0] | yes [r0] | C5: `keep` [k] |
| knative-serving | `common/knative/knative-serving/helm` | no [d3] | yes, `platform` (2 known differences) | yes [t0] | yes [s0] | no [r4] | C5: install in steps |
| kserve-ui | `applications/kserve/kserve-ui/helm` | no [d2] | yes, `platform` | yes [t0] | yes [s0] | yes [r0] | draft text |
| kserve | `applications/kserve/kserve/helm` | no | yes, `platform` | no [t6] | no [s5] | no [r5] | C3/C4: ART explainer `latest`; C5: install in three revisions, `keep` [k] |
| kubeflow-istio-resources | `common/istio/helm` | no | yes, `kubeflow-istio-resources` | no [t2] | yes [s0] | no [r3] | C3: `domain` |
| kubeflow-namespace | `common/kubeflow-namespace/helm` | no | yes, `platform-network-policies` | yes [t0] | yes [s0] | no [r1] | C5: `lookup` |
| kubeflow-roles | `common/kubeflow-roles/helm` | no | yes, `platform-cluster-roles` | yes [t0] | yes [s0] | yes [r0] | none found at C2 to C5 |
| model-catalog | `applications/hub/helm-catalog` | no | yes, `platform` | no [t4] | no [s4] | yes [r0] | C3: demo init container |
| model-registry | `applications/hub/helm` | no | yes, `platform` | no [t5] | no [s4] | yes [r0] | C3: namespace is fixed |
| oauth2-proxy | `common/oauth2-proxy/helm` | no | no (F7) | not checked | no [s3] | yes [r0] | C2: path not compared |
| pipelines | `applications/pipeline/helm` | no [d1] | yes, `platform-database` | no [t3] | yes [s0] | no [r2] | C3: `database`; C5: CRDs first |
| trainer | `applications/trainer/helm` (with `helm-crds`, `helm-runtimes`) | no | yes, `platform` in all three | yes [t0] | yes [s0] | yes [r0] | three charts for one module (F11); C5: `keep` [k] |
| workspace-kinds | `applications/workspaces/helm` | no | no (F7) | n/a | n/a | n/a | the chart does not render the module's WorkspaceKinds (F7, F11) |
| workspaces | `applications/workspaces/helm` | no [n2] | yes, `istio` | yes [t0] | yes [s0] | yes [r0] | C5: `keep` [k]; C7 [n1] |

## Consequences (including the effect on upstream bumps)
- No module changes source in v0.5, v0.6 or v1.0.0. The rendered output does not change with this ADR. Here v0.6 meant the `27.03` bump, which is now v0.7; see [ADR 0012](0012-flux-engine.md) point 13.
- `/upstream-bump` gets step 5i: re-check C1, C2 and C5, update the status table in the bump PR, and record a "Follow-ups (not built here)" comment on the bump issue when a module newly meets C1 to C5 (an issue once the no-new-issues rule is lifted). The bump PR never switches a module, and the step never blocks the bump.
- The first switch needs the engine change in point 5, with its own issue and plan. That work starts only when a module first meets C1 to C6; until then it is a follow-up comment, not an issue.
- Each switch PR adds a `pending-owner-run` row to the verification ledger when it opens. It does not merge until that row is `verified` with the module's e2e row and the upgrade check (C7).
- If upstream makes a chart the only install path, this ADR is revisited. Hard rule 1 still allows the chart, at the pinned tag.
