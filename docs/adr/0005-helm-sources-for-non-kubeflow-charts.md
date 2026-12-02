# ADR 0005: Allow Helm sources for non-Kubeflow upstream charts

- Status: accepted
- Date: 2026-11-23
- Amended 2026-11-29 (#114): Kyverno is not used. The `helm` engine work moves to v0.3. See Amendments.

## Context
ADR 0002 says every v0.1 module uses `source.type: kustomize`. The engine accepts no other type on `main`.

Hard rule 1 allows two sources for workloads: `kubeflow/manifests` at a pinned tag, or an upstream Helm chart at a pinned version.

An optional Kyverno install (#67) needs a Helm source. Kyverno is not in `kubeflow/manifests`. Its upstream project publishes it as a Helm chart.

| Item | Value (checked 2026-11-23) |
|---|---|
| Chart repo | `https://kyverno.github.io/kyverno` |
| Chart `3.9.2` | Kyverno `v1.19.2` |
| Chart `3.10.0` | Kyverno `v1.20.0` |

ADR 0002 gives a reason for Kustomize: the Helm charts in `kubeflow/manifests` are drafts. That reason does not apply to a stable chart that an upstream project publishes for its own use.

## Decision
Keelson allows `source.type: helm` for **upstream charts that are not Kubeflow components**. Kubeflow components stay on Kustomize.

1. **Scope.**
   - A Kubeflow component is a workload that `kubeflow/manifests` ships, including its Helm charts. It uses Kustomize (ADR 0002 stays for it).
   - A chart for a component that `kubeflow/manifests` also ships stays on Kustomize. Reason: the Kubeflow release tests that version.
   - A Kubeflow module moves to an upstream Kubeflow chart only under [ADR 0011](0011-upstream-kubeflow-helm-charts.md) (C1 to C7).
   - A non-Kubeflow upstream chart is a chart that an upstream project publishes, for software that `kubeflow/manifests` does not ship. The first one was planned to be Kyverno (#67). Kyverno is not used (see Amendments).
2. **Module fields.** A `helm` module uses the contract in design §7:
   ```yaml
   source:
     type: helm
     helm: { repo: https://kyverno.github.io/kyverno, chart: kyverno, version: 3.9.2 }
   ```
   A module may add a static `values` map. The engine renders it as `helm.valuesObject`. A `helm` module has no `upstreamHelmChart` field. That field is for Kubeflow modules.
3. **Exact stable version.** `version` is an exact SemVer version. It has no range, no `*`, and no prerelease suffix (for example `-rc.1`). `check_rules.py` R2 must check this for a `helm` source (hard rule 3). The code comes with #9 or with #67. A `keelson` source (ADR 0004) is different: its version may be a prerelease, because the alpha release is `0.1.0-alpha.1` and e2e pushes `0.0.0-e2e.<run>`.
4. **Allowlisted repo.** `hack/check_rules.py` gets a constant list of chart repos for R1. A module file cannot add a repo. A new repo needs a change to that constant, and a new row in the table below. The engine adds a repo to the AppProject `sourceRepos` only when a module that uses it is enabled.

   | Repo | Chart | First use |
   |---|---|---|
   | `https://kyverno.github.io/kyverno` | `kyverno` | not used (#114, ADR 0006) |
   | `ghcr.io/mlflow/charts` | `mlflow` | #161 |
5. **No image changes.** `helm.valuesObject` may hold no `image` key. `check_rules.py` R5 must fail on any `image` key in it, so Keelson cannot change a registry, a repository or a tag (hard rule 2).
6. **Version tracking.** `/upstream-bump` does not see these charts, because they are not in `kubeflow/manifests`. The first PR that adds a `helm` module also extends `hack/upstream_watch.py` to report a newer stable chart version for each `helm` module. No `helm` module merges without it. #62 does the same for the pins in `hack/kind-up.sh`.
7. **No copy.** Keelson wraps the chart. It does not copy chart templates (hard rule 1). A `helm` module needs no `NOTICE` entry for the chart.

### Relation to earlier decisions
- **ADR 0002** applies to Kubeflow modules. Its text "every v0.1 module" means every Kubeflow module. This ADR adds a line to ADR 0002 that points here.
- **ADR 0001 and design principle 1** do not change. Hard rule 1 already allows upstream Helm charts at pinned versions.
- **ADR 0004** adds a different source type, `keelson`, for Keelson-authored resources. A `helm` source and a `keelson` source both render an ArgoCD Helm source. R1 and R5 must check both in the same way. R2 needs an exact SemVer version for both. A `helm` source must also be a stable version (no prerelease). A `keelson` source may be a prerelease.

### Alternatives considered
- **B. Kustomize from the Kyverno git repository.** Rejected: hard rule 1 allows Kubeflow manifests or upstream Helm charts. A git path of another project is neither. It also adds a git repo to the allowlist.
- **C. Remove the install.** Users install Kyverno themselves, and `policy.kyverno.install` goes away. Rejected: no engine change, but a user without Kyverno then gets no optional install. The approved plan for #67 keeps `install: false` for users who have Kyverno.
- **D. Allow `helm` for Kubeflow components too.** Rejected: ADR 0002 keeps Kubeflow components on Kustomize while their charts are drafts.

## Consequences (including the effect on upstream bumps)
- The engine change lands with #67, in its first PR. It accepts `helm` with the fields above, and `check_rules.py` R1, R2 and R5 check chart sources (the code for R1 and R2 may come from #9 first).
- Design §5.1 and §7 are updated in that PR. They already list `helm` as a source type.
- A Kubeflow bump does not change `helm` modules. A chart bump is a normal change to the module file, found by `hack/upstream_watch.py`.
- The Kyverno chart versions in CI follow #67: `3.9.2` and `3.10.0`.
- A later non-Kubeflow chart needs one new row in the table in point 4, and a reason in its issue.

## Amendments
- **2026-11-29, #114:** Kyverno is not used.
  - Keelson does not install Kyverno through v0.3 ([ADR 0006](0006-kyverno-copies-the-oidc-client-secret.md)). #67 (the object-store Secret copy) is not planned; see [ADR 0007](0007-external-object-store.md). The Kyverno row in point 4 is kept only as a record. `check_rules.py` gets no Kyverno repo.
  - The Kyverno facts in Context and the chart versions in Consequences are history. They are not a plan.
  - The `helm` engine work moves to v0.3. It lands in the first PR that adds a `helm` module, with R1, R2 and R5 for chart sources and the `hack/upstream_watch.py` chart check (point 6). That PR adds its own row to the table in point 4.
  - This ADR stays accepted. Its rules apply unchanged to that first `helm` module.

## Amendment 2026-11-29 (#161): MLflow, OCI charts
Decided by the Advisor under the owner's delegation (advisor decision 2026-11-29, item 10).

- **First chart in use.** Kyverno is not used (amendment above), so `CHART_REPOS` does not list it. The first chart in use is MLflow.
- **Point 1.** `kubeflow/manifests` 26.10.0 ships no MLflow server, so MLflow's own chart is a non-Kubeflow upstream chart. If a later Kubeflow release ships an MLflow server, MLflow moves to Kustomize (ADR 0002).
- **Point 2, OCI form.** An OCI chart is written without the `oci://` scheme, as in ADR 0004 point 7. The engine renders `repo` as `repoURL`:
  ```yaml
  source:
    type: helm
    helm: { repo: ghcr.io/mlflow/charts, chart: mlflow, version: 3.18.0, digest: "sha256:…" }
  ```
  `digest` is the OCI manifest digest of that version. The engine checks its form and does not render it (ArgoCD has no digest field for a Helm source). `make chart-cache` pulls the chart and fails if the digest differs, because an OCI tag can move.
- **Point 3.** The stable-only rule applies. `check_rules.py` R2 needs `X.Y.Z` for every third-party chart source.
- **Point 4.** `CHART_REPOS` in `hack/check_rules.py` is the constant list. R1 fails on a third-party chart that is not in it.
- **Point 5.** R5 also rejects these keys anywhere in a third-party `valuesObject`: `extraContainers`, `extraInitContainers`, `imagePullSecrets`, `podAnnotations`, `podLabels`, `cluster_rbac`, `namespace_rbac`, `ingress` and `extraVolumes`. They are other ways to run another image, drop the Istio sidecar or widen access. `make helm-check` renders each chart Application offline and checks that the only image is the chart's default.
- **Point 6.** Done: `hack/upstream_watch.py --charts charts/keelson/modules` reports a newer stable version, with its digest, and the `upstream-watch` workflow opens an issue.
- Per-profile instances of a chart module are ADR 0009.
