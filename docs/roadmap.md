# Roadmap: v0.4 to v1.0

**Release dates:** the dates for v0.4, launch and v0.5 now follow [issue #273](https://github.com/abhishekpcnair/keelson/issues/273) (owner, 2026-12-01). Dates are fixed and scope moves.

**Wedge:** the most trustworthy way to run the current upstream Kubeflow release under ArgoCD: every module claim has a public green e2e row, and the first upstream bump ships within 4 weeks of its tag. ArgoCD stays the default engine; Flux is experimental ([ADR 0012](adr/0012-flux-engine.md)).

This is the release train after `v0.3.0`. It replaces the `v0.4+` line in [design §16](design/0001-architecture.md).
Scope per release is a candidate list. An issue still needs `plan-approved` before anyone builds it.
Release dates follow [issue #273](https://github.com/abhishekpcnair/keelson/issues/273): dates are fixed and scope moves. Anything outside the wedge waits in [Candidates, on demand](#candidates-on-demand).

## Upstream facts this plan rests on

| Fact | Source | Effect on the plan |
|---|---|---|
| Kubeflow ships two base releases a year (`YY.03`, `YY.10`), before KubeCon Europe and North America, with optional patch releases | `README.md` at `26.10.0` | The next base release is `27.03`. No date is announced yet. `26.10.1` may come first |
| Component versions are set by the distribution tag (at `26.10.0`: Pipelines 2.18.0, KServe v0.21.0, Katib v0.19.0, Trainer v2.4.0) | same | Keelson never bumps one component alone. Component plans reach us only through a tag |
| Notebooks v1 is removed in `27.03` | `example/kustomization.yaml` at `26.10.0` | No work. Keelson never offered it (Q5) |
| Upstream Helm charts are drafts | `applications/*/helm` | No switch before v1.0. Re-check at each bump. Switch criteria: [ADR 0010](adr/0010-upstream-kubeflow-helm-charts.md) |
| Kubernetes maintains its three newest minors | Kubernetes version skew policy | Test the version upstream CI uses, plus the AKS default |
| ArgoCD patches its three newest minors | ArgoCD release process | Test the pinned minor now, and the two newest minors from v0.5 |

## Release train

| Release | Theme | Target | `appVersion` |
|---|---|---|---|
| v0.4 | Proof and day-2 safety | 3 weeks after the `v0.3.0` tag (about January 2027) | 26.10.x |
| v0.5 | Production add-ons | 2026-12-15 at the latest ([#273](https://github.com/abhishekpcnair/keelson/issues/273)); release commit made 2026-12-08 | 26.10.x |
| v0.6 | Flux engine (experimental) | Before the `27.03.0` tag; release commit made 2026-12-25 | 26.10.x |
| v0.7 | First upstream bump. Nothing else | Within 4 weeks of the `27.03.0` tag (expected spring 2027) | 27.03.x |
| v1.0 | Stability promise | `1.0.0-rc.1` 2 weeks after v0.7; `1.0.0` 2 weeks after the last rc with no blocker | 27.03.x |

Feature releases run every 2 to 3 weeks. Bug-fix releases (`x.y.Z`) ship when needed. If `27.03.0` is tagged before Flux is ready, the bump takes the next number and Flux follows. The two never share a release.
If `26.10.1` lands first, it ships as a patch release of the current minor with `/upstream-bump`. That is the rehearsal for v0.7.

### v0.4: proof and day-2 safety

Features have run ahead of proof. This release closes the gap and builds the gates that later releases need.
The `stability` field (#190) goes first: it may ship in v0.2, else it is the first PR after it.

| Scope | Issue |
|---|---|
| `stability` field in the module registry, shown in the values reference and module docs | #190 |
| e2e release matrix on GitHub-hosted runners | #183 |
| Bump drill: `/upstream-bump` on a throwaway branch, never merged; publish the hours and breakages | #209 |
| `upstream-watch`: weekly check that every pinned image still resolves | #211 |
| CI: retries and checksums for tool downloads | #208 |
| SLSA build provenance for the chart | #203 |
| Deferred WSL and AKS checks; Kind bootstrap fixes | #185, #182, #184, #145, #181 |
| Protect CRDs, PVCs and Namespaces from prune | #166, #170, #289 |
| Knative domain translation | #164 |
| Remote sync: deferred after its proof gate failed; a second gate runs on the SeaweedFS version of upstream `27.03` (ADR 0007) | #38 |
| Upgrade test in CI; schema compatibility check (see Policies) | #191, #186 |
| Upgrade guide and uninstall guide | #187 |

Exit criteria: every module's smoke test is green in the release matrix. The upgrade test passes from `v0.3.0`. The bump drill is recorded. The #73 e2e hand-off list is empty. AKS is validated once and the support matrix says so.

### v0.5: production add-ons

| Scope | Issue |
|---|---|
| Hub and Katib production databases through `secretRef` | #169, #167 |
| Kind lite profile for 8 to 12 GB machines, after `make demo` is measured | #205 |
| Two ArgoCD minors in the release matrix | new |
| Backup and restore guide, tested for the Pipelines database and artifacts | #189 |
| Threat model and troubleshooting guide | new |
| Project name decided (Q1). A rename after v1.0 breaks the chart URL | owner |

Exit criteria: each new key has a golden scenario, a reject case and a docs page. The upgrade test passes from v0.4. No add-on enabled by default (ADR 0008).

### v0.6: Flux engine (experimental)

One value, `gitops.engine: argocd | flux`, picks the engine at install time. The default is `argocd`, and its output does not change. The tracking issue is #369. The decision and the acceptance list are in [ADR 0012](adr/0012-flux-engine.md).

| Scope | Detail |
|---|---|
| Modules | The 14 default kustomize modules, `keelson-profiles` and `keelson-tls`. Any other module fails the render under Flux |
| Installs | Fresh installs with `helm install` only. No move from ArgoCD |
| Versions | The pinned Flux minor only |

Exit criteria: the acceptance list in ADR 0012 point 14.

### v0.7: first upstream bump

One issue: `/upstream-bump 27.03.x`, opened by `upstream-watch` when the tag lands. No feature merges into this release.

| Step | Detail |
|---|---|
| Bump | `upstream.manifestsRef`, module paths, golden diffs, every patch re-applied, rewritten or deleted |
| Re-check blocked items | #40 (PostgreSQL overlay), #146 (MySQL TLS), Profile conditions (#33), draft Helm charts |
| Branch | Cut `release-0.6` first. It carries fixes for the `26.10` line |
| Docs | Support matrix, upgrade notes from upstream's `26.10 -> 27.03` section |

Exit criteria: the release ships within 4 weeks of the upstream tag. The full matrix is green on `27.03`. The upgrade test passes from v0.6 on a cluster with every GA module on. No patch re-states an upstream object.

### v1.0: stability promise

| Scope | Issue |
|---|---|
| Freeze the values schema; remove keys deprecated in v0.5 or earlier | new |
| Graduate modules to GA (see the table below) | new |
| Full AKS checklist on the release candidate | new |
| Docs audit against the list below; design doc status set to `accepted` | new |
| `SECURITY.md` response targets; OpenSSF Scorecard in CI | new |

Exit criteria: the v1.0 definition below holds, and one release candidate has been public for 2 weeks with no open blocker.

## Candidates, on demand

These are not scheduled. One enters a release only on real demand: three separate user requests, or a co-maintainer who owns it. It then needs its own issue and `plan-approved`.

| Candidate | Issue |
|---|---|
| Ray, observability, multi-cluster, GPU intent | none yet |
| EKS and GKE guides | none yet |
| From the deployKF research: LDAP connector; `profiles[].resourceQuota` with a LimitRange; dashboard links; air-gapped and mirror guide; placement and resources intent ADR; bring-your-own Istio and cert-manager check; 200-profile scale test | none yet |
| deployKF converter extensions. Frozen until a user files an issue with a real values file (S5); the package split is done (#176) | #176 |

## v1.0 definition

**Stability promises**
- A values file that is valid in `1.x` stays valid, with the same meaning, in every later `1.y` for GA keys.
- Upgrades from the previous minor, and from the last minor on the previous upstream release, are tested in CI.
- A GA key is removed only in a major release, after the deprecation window.
- One exception: upstream removes a component. The bump PR and the upgrade notes say so.

**Support matrix**

| Item | v1.0 |
|---|---|
| Kind | Supported, tested in CI on each PR to `main` and each release |
| AKS | Supported, manual checklist on each minor release |
| EKS, GKE | Not supported. A guide is a candidate on demand. GKE needs upstream's own overlay |
| Kubernetes | The version upstream CI tests at the pinned tag, plus the AKS default at release time |
| ArgoCD | The two newest minors |
| Kubeflow | Current and previous base release. The previous one gets critical and security fixes only |
| Still non-goals | ARM64, Airflow, Keycloak or Authentik |

**Security posture**
- Chart signed with cosign. One SBOM per image, scanned by digest, attested to the chart, or a signed reference for an SBOM over 16 MiB.
- No inline secrets; the schema rejects them. The AppProject allowlists sources and namespaces.
- Pod Security baseline on profile namespaces. No forked images, so image CVEs are reported upstream and fixed by a bump.
- A published threat model. `SECURITY.md` names a private route and a response target.

**Docs completeness**: Kind quickstart, AKS guide, one page per module, generated values reference, upgrade guide with notes per release, uninstall, backup and restore, troubleshooting, deployKF migration, threat model, support matrix. No page marks a GA feature as unverified end to end.

**GA and experimental at v1.0**

| GA | Experimental |
|---|---|
| Core: cert-manager, Istio, oauth2-proxy, Dex | MLflow per-profile servers |
| Auth connectors: Entra ID, OIDC, GitHub | Hub Model Catalog and Model Registry (one instance) |
| Dashboard, profiles as code, group bindings | `storage.remoteSync` |
| Pipelines with bundled storage or external MySQL | deployKF converter (best effort tool) |
| Workspaces; KServe with Knative, Katib, Trainer, if each meets the graduation rule | Per-module overrides (unsupported) |
| | Flux engine (`gitops.engine: flux`, [ADR 0012](adr/0012-flux-engine.md)) |

MLflow, `model-registry` and the deployKF converter are outside the "current within 4 weeks" promise.

## Policies (adopted now)

| Policy | Rule |
|---|---|
| Patch release `x.y.Z` | Fixes and upstream patch bumps only. No key removed, no default changed, no new Application by default |
| Minor release | New modules and keys. An upstream base bump is always a minor |
| Before v1.0 | A minor may break values, but only with an "Upgrade notes" entry and, where possible, one minor of deprecation |
| Schema changes | Adding a key is a minor change. A rename keeps the old key as an alias for the window. A changed default or a tighter check counts as breaking |
| Schema check | `make verify` fails when a key is removed or a default changes without a `deprecations` entry. Each released golden `values.yaml` must still render |
| Upgrade test | On each release PR and bump PR: install the last release, run the smoke tests, upgrade, sync to Healthy, run them again. Fail if a PVC or CRD is deleted, or an Application disappears without an upgrade note |
| Deprecation window | Before v1.0: one minor release. From v1.0: two minors or one upstream base release, whichever is longer. Announced in the changelog, the values reference and the chart notes |
| Experimental label | Set by `stability: experimental` in the module registry. Experimental keys may change in any minor |
| Add-ons start experimental | Every v0.2 and v0.3 add-on (KServe, Knative, Katib, Trainer, MLflow, Hub) ships `experimental` until its e2e row is green (S4) |
| Kill rule | An experimental module that needs a Keelson-authored workload, or blocks an upstream bump for more than a week, is removed, not repaired (S4) |
| Graduation to GA | All of: smoke test green in two releases in a row; survived one upstream bump; covered by the upgrade test; full docs page with limits and uninstall; no open data-loss or security bug; upstream calls the component stable at the pinned tag. Graduation happens in a minor release |
| LTS | None before v1.0. From v1.0, the support matrix above. Revisit when there is a second maintainer |
| Proof | A release PR merges only after the earlier tag exists and its e2e list is green. No more than two untagged milestones may stack. A module without a green row ships only in a `-beta.N` tag |
| WIP cap | At most 3 chart PRs and 6 PRs in total open. Further work queues (S7) |
| Launch | Two stages (S8). Soft launch at `v0.1.0`: Kubeflow Slack, the manifests working group, LinkedIn. Show HN and Reddit wait for a stable `v0.2.0` with green rows, a fixed README, an anonymous `helm pull` from a clean machine, and three installs by people other than the owner |
| Metrics | Verified installs by outsiders, green ledger rows, days behind upstream. Stars are recorded, not targeted (S10) |

## Critical path to v1.0

Each issue keeps its own branch, cold review and `--no-ff` merge into `integration/v0.N`, within the WIP cap.
The limits are proof (e2e runs) and owner-only steps (tags, AKS, upstream filings), not build capacity.

1. The owner tags `v0.1.0`, `v0.2.0` and `v0.3.0` after their e2e lists pass.
2. #183: e2e on hosted runners, so proof no longer waits for one laptop.
3. #190, then the bump drill (#209), the upgrade test (#191) and the schema check (#186), all in v0.4.
4. AKS validated once (v0.4).
5. Project name decided (v0.5).
6. v0.6 ships the Flux engine. If step 7 comes first, the bump goes first and Flux follows.
7. Upstream tags `27.03.0`. This date is outside our control.
8. v0.7 ships within 4 weeks, with the upgrade test green.
9. Schema freeze, graduation, `1.0.0-rc.1`, 2-week soak, `1.0.0`.

If `27.03.0` is late, v1.0 waits. Keelson does not promise stability before it has shipped one bump.
