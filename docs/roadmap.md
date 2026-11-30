# Roadmap: v0.4 to v1.0

This is the release train after `v0.3.0`. It replaces the `v0.4+` line in [design §16](design/0001-architecture.md).
Scope per release is a candidate list. An issue still needs `plan-approved` before anyone builds it.
Dates are targets, not promises. Upstream dates are upstream's.

## Upstream facts this plan rests on

| Fact | Source | Effect on the plan |
|---|---|---|
| Kubeflow ships two base releases a year (`YY.03`, `YY.10`), before KubeCon Europe and North America, with optional patch releases | `README.md` at `26.10.0` | The next base release is `27.03`. No date is announced yet. `26.10.1` may come first |
| Component versions are set by the distribution tag (at `26.10.0`: Pipelines 2.18.0, KServe v0.21.0, Katib v0.19.0, Trainer v2.4.0) | same | Keelson never bumps one component alone. Component plans reach us only through a tag |
| Notebooks v1 is removed in `27.03` | `example/kustomization.yaml` at `26.10.0` | No work. Keelson never offered it (Q5) |
| Upstream Helm charts are drafts | `applications/*/helm` | No switch before v1.0. Re-check at each bump. A switch needs an ADR |
| Kubernetes maintains its three newest minors | Kubernetes version skew policy | Test the version upstream CI uses, plus the AKS default |
| ArgoCD patches its three newest minors | ArgoCD release process | Test the pinned minor now, and the two newest minors from v0.5 |

## Release train

| Release | Theme | Target | `appVersion` |
|---|---|---|---|
| v0.4 | Proof and day-2 safety | 3 weeks after the `v0.3.0` tag (about January 2027) | 26.10.x |
| v0.5 | Production add-ons | 3 weeks after v0.4 (about February 2027) | 26.10.x |
| v0.6 | First upstream bump. Nothing else | Within 4 weeks of the `27.03.0` tag (expected spring 2027) | 27.03.x |
| v1.0 | Stability promise | `1.0.0-rc.1` 2 weeks after v0.6; `1.0.0` 2 weeks after the last rc with no blocker | 27.03.x |

Feature releases run every 2 to 3 weeks. Bug-fix releases (`x.y.Z`) ship when needed.
If `27.03.0` lands before v0.5 ships, the bump takes the next free minor number and the others move down one.
If `26.10.1` lands first, it ships as a patch release of the current minor with `/upstream-bump`. That is the rehearsal for v0.6.

### v0.4: proof and day-2 safety

Features have run ahead of proof. This release closes the gap and builds the gates that later releases need.

| Scope | Issue |
|---|---|
| e2e release matrix on GitHub-hosted runners | #183 |
| Deferred WSL and AKS checks; Kind bootstrap fixes | #185, #182, #184, #145, #181 |
| Protect CRDs and PVCs from prune | #166, #170 |
| Knative domain translation | #164 |
| Remote sync and the AKS production guide, if they miss v0.2 | #38, #42 |
| README install path; converter package split | #174, #176 |
| Upgrade test in CI (see Policies) | new |
| Schema compatibility check (see Policies) | new |
| `stability` field in the module registry, shown in the values reference and module docs | new |
| Upgrade guide and uninstall guide | new |
| Launch-track items from the growth roadmap that touch docs only | new |

Exit criteria: every module's smoke test is green in the release matrix. The upgrade test passes from `v0.3.0`. The #73 e2e hand-off list is empty. AKS is validated once and the support matrix says so.

### v0.5: production add-ons

| Scope | Issue |
|---|---|
| Hub and Katib production databases through `secretRef` | #169, #167 |
| Machine-to-machine JWT on `cluster-local-gateway`; per-user Model Registry access | #172, #173 |
| Spark Operator module (opt-in, `applications/spark/spark-operator`) | new |
| Kyverno: decide by ADR whether it returns after v0.3. No build without the ADR | #114 |
| Two ArgoCD minors in the release matrix | new |
| Backup and restore guide, tested for the Pipelines database and artifacts | new |
| Threat model and troubleshooting guide | new |
| Project name decided (Q1). A rename after v1.0 breaks the chart URL | owner |

Exit criteria: each new key has a golden scenario, a reject case and a docs page. The upgrade test passes from v0.4. No add-on enabled by default (ADR 0008).

### v0.6: first upstream bump

One issue: `/upstream-bump 27.03.x`, opened by `upstream-watch` when the tag lands. No feature merges into this release.

| Step | Detail |
|---|---|
| Bump | `upstream.manifestsRef`, module paths, golden diffs, every patch re-applied, rewritten or deleted |
| Re-check blocked items | #40 (PostgreSQL overlay), #146 (MySQL TLS), Profile conditions (#33), draft Helm charts |
| Branch | Cut `release-0.5` first. It carries fixes for the `26.10` line |
| Docs | Support matrix, upgrade notes from upstream's `26.10 -> 27.03` section |

Exit criteria: the release ships within 4 weeks of the upstream tag. The full matrix is green on `27.03`. The upgrade test passes from v0.5 on a cluster with every GA module on. No patch re-states an upstream object.

### v1.0: stability promise

| Scope | Issue |
|---|---|
| Freeze the values schema; remove keys deprecated in v0.5 or earlier | new |
| Graduate modules to GA (see the table below) | new |
| Full AKS checklist on the release candidate | new |
| Docs audit against the list below; design doc status set to `accepted` | new |
| `SECURITY.md` response targets; OpenSSF Scorecard in CI | new |

Exit criteria: the v1.0 definition below holds, and one release candidate has been public for 2 weeks with no open blocker.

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
| EKS, GKE | Not supported. A community guide may exist, marked experimental. GKE needs upstream's own overlay |
| Kubernetes | The version upstream CI tests at the pinned tag, plus the AKS default at release time |
| ArgoCD | The two newest minors |
| Kubeflow | Current and previous base release. The previous one gets critical and security fixes only |
| Still non-goals | ARM64, multi-cluster, installs without ArgoCD, Airflow, Keycloak or Authentik |

**Security posture**
- Chart signed with cosign. One SBOM per image, scanned by digest, attested to the chart.
- No inline secrets; the schema rejects them. The AppProject allowlists sources and namespaces.
- Pod Security baseline on profile namespaces. No forked images, so image CVEs are reported upstream and fixed by a bump.
- A published threat model. `SECURITY.md` names a private route and a response target.

**Docs completeness**: Kind quickstart, AKS guide, one page per module, generated values reference, upgrade guide with notes per release, uninstall, backup and restore, troubleshooting, deployKF migration, threat model, support matrix. No page says "not yet verified end to end" for a GA feature.

**GA and experimental at v1.0**

| GA | Experimental |
|---|---|
| Core: cert-manager, Istio, oauth2-proxy, Dex | MLflow per-profile servers |
| Auth connectors: Entra ID, OIDC, GitHub | Hub Model Catalog and Model Registry (one instance) |
| Dashboard, profiles as code, group bindings | `storage.remoteSync` |
| Pipelines with bundled storage or external MySQL | Spark Operator |
| Workspaces | deployKF converter (best effort tool) |
| KServe with Knative, Katib, Trainer, if each meets the graduation rule | Per-module overrides (unsupported), EKS and GKE guides |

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
| Graduation to GA | All of: smoke test green in two releases in a row; survived one upstream bump; covered by the upgrade test; full docs page with limits and uninstall; no open data-loss or security bug; upstream calls the component stable at the pinned tag. Graduation happens in a minor release |
| LTS | None before v1.0. From v1.0, the support matrix above. Revisit when there is a second maintainer |
| Proof | A release PR merges only after the earlier tag exists and its e2e list is green. No more than two untagged milestones may stack |

## Parallel work plan

There is no limit on parallel agents. Each issue keeps its own branch, cold review and `--no-ff` merge into `integration/v0.N`.
The limits are proof (e2e runs) and owner-only steps (tags, AKS, upstream filings), not build capacity.

| Release | Can run at once | Must run in order |
|---|---|---|
| v0.4 | #166, #170, #164, #174, #176, #181, #182 with #184, #145, the docs guides, the `stability` field, the schema check | #183, then the upgrade test, then #185 and the exit run |
| v0.5 | #169, #167, #172, #173, Spark, the Kyverno ADR, the three guides | #183 before the two-minor ArgoCD matrix. The converter split (#176) before any converter feature |
| v0.6 | Patch repair per module, once the bump commit exists | Cut `release-0.5`, bump, repair, full matrix, upgrade test |
| v1.0 | Docs audit, security items, AKS checklist | Schema freeze, then graduation, then rc, then a 2-week soak |

v0.4 and v0.5 can be built at the same time on their integration branches. v0.6 work cannot start before the upstream tag.

**Critical path to v1.0**

1. The owner tags `v0.1.0`, `v0.2.0` and `v0.3.0` after their e2e lists pass.
2. #183: e2e on hosted runners, so proof no longer waits for one laptop.
3. The upgrade test and the schema check (v0.4).
4. AKS validated once (v0.4).
5. Project name decided (v0.5).
6. Upstream tags `27.03.0`. This date is outside our control.
7. v0.6 ships within 4 weeks, with the upgrade test green.
8. Schema freeze, graduation, `1.0.0-rc.1`, 2-week soak, `1.0.0`.

If `27.03.0` is late, v1.0 waits. Keelson does not promise stability before it has shipped one bump.
