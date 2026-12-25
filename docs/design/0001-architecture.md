# Design 0001: Keelson architecture

| | |
|---|---|
| Status | Draft, open for review |
| Author | @abhishekpcnair |
| Created | 2026-11-22 |
| Target upstream | Kubeflow Community Distribution **26.10.0** (`kubeflow/community-distribution`, formerly `kubeflow/manifests`, tag `26.10.0`; both URLs are accepted, #201) |
| Working name | `keelson` (rename in one place: see `PROJECT_NAME` in the `Makefile`) |

---

## 1. Summary

Keelson is a GitOps-first distribution of Kubeflow. You install **one Helm chart** with **one `values.yaml`**. The chart renders **ArgoCD Applications**, and those Applications deploy the **official upstream Kubeflow manifests** plus a small, reviewed set of patches. Keelson ships no copied templates and no forked images.

The main promise is **staying current**. Each new Kubeflow release opens a bump issue automatically, and the bump pull request carries a rendered diff and an end-to-end test on Kind. The target is to ship a supported Keelson release within four weeks of each upstream release.

## 2. Background

- **deployKF** (Apache-2.0) set the bar for user experience: one values file, ArgoCD-native delivery, bring-your-own dependencies, OIDC with any provider, and profiles defined as code. Its last release was v0.1.5 in May 2024, and it never got past Kubeflow 1.8. It re-templated every upstream component into gomplate (682 generator files) and kept forked images. That made each upgrade a manual port, and that is most likely why it stalled.
- **treebeardtech/kubeflow-bootstrap** (Apache-2.0, stalled since April 2024) showed the "Helm chart that emits ArgoCD Applications" pattern, with phased sync waves and Terraform/AKS examples.
- **TheCodingSheikh/helm-charts `kubeflow`** (Apache-2.0, maintained, on Kubeflow 1.11) has a minimal engine: it loops over a map of upstream paths and renders one Application per entry. It has no opinionated configuration layer.
- **Upstream 26.10** now includes Helm charts for most components, generated from Kustomize (`applications/*/helm`, `common/*/helm`). Kustomize is still the source of truth. At 26.10.0 upstream's README calls only the charts under `experimental/helm/` experimental; most others have no status line, and some say draft. [ADR 0010](../adr/0010-upstream-kubeflow-helm-charts.md) sets when a module switches.

Keelson combines the engine from the third project, the phasing from the second and the user experience from the first. It is designed to move onto upstream Helm charts as they mature.

## 3. Goals and non-goals

### Goals (v0.1)
1. One `helm install` plus ArgoCD gives a working multi-user Kubeflow on Kind and on AKS.
2. The config surface is one `values.yaml`, validated by `values.schema.json`.
3. Identity uses Dex and oauth2-proxy, with connectors for Entra ID, generic OIDC, GitHub and static test users. Group claims map to profiles. v0.1 caveat: groups grant Kubernetes RBAC, Workspaces and workload network access. The dashboard namespace list and Pipelines still need per-user bindings.
4. Profiles, and who belongs to them, are declared in values.
5. Profile namespaces get a Pod Security baseline and default labels from upstream's profile controller; `profileNamespaceLabels` adds labels. No Kyverno in v0.1 to v0.3 (§9, ADR 0006).
6. Core modules: dashboard and profiles, Pipelines, Workspaces (Notebooks v2), plus their dependencies (cert-manager, Istio, Knative only if needed).
7. Storage and database can be bundled (upstream defaults) or bring-your-own (MySQL in v0.1). Object storage stays bundled SeaweedFS: a copy to a remote store is planned (`storage.remoteSync`, #38, ADR 0007); a true external store waits for upstream (ADR 0007, option 1). PostgreSQL when upstream ships a cert-manager overlay (#40).
8. Every upstream release opens an upstream-bump issue within a week (the weekly `upstream-watch` workflow). The bump PR, made with `/upstream-bump`, carries the rendered diff and an e2e run.

### Non-goals (v0.1)
- KServe, Katib, Trainer, Spark, Hub/Model Registry (v0.2+)
- MLflow, Airflow (v0.3+ / v0.4+, add-on modules)
- Multi-cluster, ARM64
- Any forked component image

"Installing without ArgoCD" was a non-goal until [ADR 0012](../adr/0012-flux-engine.md). ArgoCD stays the default engine. Flux is planned for v0.6 as experimental.

## 4. Design principles

These are binding rules, and the factory enforces them (see `docs/development-factory.md`).

1. **Wrap, don't copy.** Every workload comes from an upstream source (a `kubeflow/manifests` path at a pinned tag, or an upstream Helm chart at a pinned version). Keelson contributes only Application objects, Kustomize patches and Helm values, plus Keelson-authored **configuration** resources that upstream doesn't ship (Profiles, RBAC, Istio and Kyverno policies, cert-manager issuers), rendered in component mode (ADR 0004). Never workloads or images.
2. **Upstream is the source of truth.** If a change can't be expressed as a small patch, open an upstream issue or PR first, and carry the patch only with a link to it.
3. **Pinned everything.** No `HEAD`, `master` or floating tags. CI fails on unpinned sources.
4. **Every patch has a reason.** Each patch file starts with a comment giving its purpose, the upstream issue link (if any) and the removal condition.
5. **Users configure intent, not mechanics.** Users set `domain`, `auth.connectors` and `profiles`. The chart translates these into patches. A per-module override is available for advanced users and marked as unsupported.
6. **Boring defaults.** Defaults match the upstream `example/kustomization.yaml`, except where a documented decision says otherwise (for example ADR 0008).
7. **Upgrades are routine.** Any feature that makes an upgrade harder needs an ADR.

## 5. Architecture

```
 values.yaml  (user intent: domain, auth, profiles, storage, modules)
     │
     ▼
┌───────────────────────── Keelson Helm chart ─────────────────────────┐
│ Layer 1  Opinionated values + values.schema.json                     │
│ Layer 2  Translation: intent → per-module kustomize patches / values │
│ Layer 3  Engine: module registry → ArgoCD AppProject + Applications  │
└──────────────────────────────────────────────────────────────────────┘
     │  renders
     ▼
 ArgoCD Applications (sync waves, retries, health checks)
     │  pull
     ▼
 github.com/kubeflow/manifests @ 26.10.0  (+ upstream Helm repos)
```

### 5.1 Layer 3: engine
- A **module registry** (`charts/keelson/modules/*.yaml`, loaded with `.Files.Glob`) declares, for each module: name, sync wave, source type (`kustomize` | `helm` | `keelson`), upstream path or chart (or, for `keelson`, the component this chart renders in component mode, ADR 0004), dependencies, and a default enabled state.
- One template iterates over the registry and renders an `Application` for each enabled module. A module with `instances` (ADR 0009) renders one `Application` per opted-in profile instead, named `<module>-<profile>`, in the profile namespace. A shared `defaultAppSpec` provides ServerSideApply, CreateNamespace, retries with backoff and automated sync. It also adds `Prune=false` to the CRDs, PVCs and Namespaces that a module's registry `keep` list names (ADR 0011). A per-module `appSpecOverride` is the escape hatch.
- An `AppProject` restricts source repos to an allowlist (the upstream repo set in `upstream.manifestsRepo`, which is `kubeflow/manifests` or its new name `kubeflow/community-distribution`, pinned Helm repos, and the user's own repo for patches).
- A `raw:` escape hatch lets users add arbitrary manifests. It is unsupported but available.

### 5.2 Layer 2: translation
Helpers in `templates/_translate_*.tpl` turn intent into inline `spec.source.kustomize.patches` (for Kustomize sources) or `helm.valuesObject` (for Helm sources). Examples:
- `domain` + `tls` → Istio Gateway hosts and HTTPS server, oauth2-proxy secure cookies, Dex connector `redirectURI`s (#6), Knative `config-domain`, KServe `ingressDomain` (#164). With connectors, the Dex issuer is `<domain URL>/dex`, so it matches the `redirectURI`; without them it stays in-cluster (#5, #257).
- `auth.connectors[]` → Dex `config.yaml` connectors
- `profiles[]` → `Profile` resources plus contributor RoleBindings (rendered into a `keelson-profiles` Application)
- `storage.remoteSync` → a sidecar on upstream's SeaweedFS that copies objects to a remote store (planned: #38, ADR 0007)

Translation logic is the only real code in the project. It is covered by golden tests (§12).

### 5.3 Layer 1: values API (sketch)

```yaml
upstream:
  manifestsRef: "26.10.0"          # single knob for the Kubeflow release
domain: kubeflow.example.com
platform: generic                  # generic | kind; selects platform-specific upstream overlays
tls:
  issuer: existing                  # none | existing | external | selfsigned | letsencrypt
  secretRef: { name: kubeflow-tls } # issuer=existing: kubernetes.io/tls Secret in istio-system
environment: production            # dev | production
auth:
  dex:
    connectors:
      - type: microsoft             # oidc | microsoft | github
        id: entra
        tenant: "<tenant-id>"       # microsoft; oidc takes issuer + groupsClaim, github takes orgs[]
        secretRef: { name: dex-entra, clientIDKey: clientID, clientSecretKey: clientSecret }
  staticUsers:                       # Kind/testing only; schema forbids it when environment=production
    enabled: false
profiles:
  - name: team-vision
    owner: alice@example.com
    contributors: [ bob@example.com ]
    viewers: [ carol@example.com ]
    groups: [ { name: ml-vision, role: edit } ]   # RBAC, Workspaces, workload access (#66)
storage:
  objectStore: bundled               # only value; remoteSync (planned: #38, ADR 0007) copies to a remote store
  remoteSync: { enabled: false, type: s3, bucket: "", secretRef: {} }   # planned (#38, ADR 0007)
database:
  mode: bundled                      # bundled | external
argocd:
  namespace: argocd
  project: keelson
modules:
  pipelines: { enabled: true }
  workspaces: { enabled: true }      # keys are module names (kebab-case)
workspaces:
  kinds: [jupyterlab]                # upstream sample WorkspaceKinds to install (#14)
advanced:
  modules: {}                        # per-module appSpecOverride / extra patches (unsupported)
```

## 6. Modules and sync waves (26.10 paths)

| Wave | Module | Upstream source (26.10.0) | v0.1 |
|---|---|---|---|
| -100 | cert-manager | `common/cert-manager/base` | ✓ |
| -90 | cert-manager-kubeflow | `common/cert-manager/overlays/kubeflow` (not included by base; ClusterIssuer needs the CRDs and webhook) | ✓ |
| -80 | istio-crds, istio-namespace, kubeflow-namespace | `common/istio/istio-crds/base`, `common/istio/istio-namespace/base`, `common/kubeflow-namespace/base` (istio writes `Sidecar`s into `kubeflow`) | ✓ |
| -70 | istio | `common/istio/istio-install/overlays/oauth2-proxy` | ✓ |
| -60 | oauth2-proxy | `common/oauth2-proxy/overlays/m2m-dex-only` (`m2m-dex-and-kind` on Kind) | ✓ |
| -60 | dex | `common/dex/overlays/oauth2-proxy` | ✓ |
| -55 | keelson-tls (Keelson-generated) | a cert-manager `Certificate` for `domain`, rendered from `tls.issuer` (ADR 0004); needs `cert-manager-kubeflow` and `istio-namespace`, and comes just before the Gateway | ✓ |
| -50 | kubeflow-roles, kubeflow-istio-resources | `common/kubeflow-roles/base`, `common/istio/kubeflow-istio-resources/base` | ✓ |
| 0 | dashboard (central dashboard, profile controller, PodDefaults) | `applications/dashboard/overlays/istio` | ✓ |
| 10 | profiles (Keelson-generated) | rendered from `profiles[]` | ✓ |
| 20 | pipelines | `applications/pipeline/overlays` | ✓ |
| 20 | workspaces | `applications/workspaces/overlays/istio` | ✓ |
| 25 | workspace-kinds | `applications/workspaces/upstream/controller/samples` (delete patches keep the kinds in `workspaces.kinds`) | ✓ |
| — | notebooks-v1 | not offered (Q5) | ✗ |
| 29 | cluster-local-gateway | `common/istio/cluster-local-gateway/base`; `overlays/m2m-auth` with `auth.clusterLocalGateway.requireJwt` (#172) | v0.2 (KServe), opt-in (ADR 0008) |
| 30 | knative-serving | `common/knative/knative-serving/overlays/gateways` (needs `cluster-local-gateway`) | v0.2 (KServe), opt-in (ADR 0008) |
| 40 | kserve | `applications/kserve/kserve` (needs `knative-serving`, `cluster-local-gateway`); a headed patch pins the ART explainer default tag (#223) | v0.2, opt-in (ADR 0008) |
| 40 | trainer | `applications/trainer/overlays` (bundled JobSet; needs `istio`) | v0.2, opt-in (ADR 0008) |
| 40 | katib | see `example/kustomization.yaml` | v0.2+ |
| 40 | spark-operator | `applications/spark/spark-operator/overlays/kubeflow` (Spark Operator 2.5.2; needs `kubeflow-namespace`, `kubeflow-roles`) | opt-in (ADR 0008), added under #206 |
| 45 | kserve-ui | `applications/kserve/kserve-ui` (needs `kserve`, `dashboard`) | v0.2, opt-in (ADR 0008) |
| 40 | model-registry (opt-in) | `applications/hub/overlays/model-registry`, moved to the profile `hub.modelRegistry.profile` by `source.kustomize.namespace` and four headed host patches; one instance | v0.3 |
| 40 | model-catalog (opt-in) | `applications/hub/overlays/model-catalog`; a headed patch drops the demo init container, whose `busybox` image has no tag | v0.3 |
| 50 | mlflow (opt-in per profile) | not in `kubeflow/manifests`: MLflow's own chart `ghcr.io/mlflow/charts/mlflow` `3.19.0` (ADR 0005); one Application `mlflow-<profile>` per profile with `mlflow.enabled` (ADR 0009) | v0.3 |
| 55 | keelson-mlflow (Keelson-generated) | one VirtualService `mlflow` per opted-in profile, on `kubeflow/kubeflow-gateway` | v0.3 |

Each path must be re-verified against the pinned tag by the `upstream-bump` workflow. Upstream paths do move between releases.

## 7. Module contract

Each module file (`charts/keelson/modules/<name>.yaml`) must declare:

```yaml
name: pipelines
wave: 20
source:
  type: kustomize                 # kustomize | helm | keelson
  path: applications/pipeline/overlays
  # component: profiles; values: [profiles]   # when type=keelson (ADR 0004)
  # helm: { repo: ..., chart: ..., version: X.Y.Z, digest: "sha256:..." }  # when type=helm (ADR 0005)
  # values: { ... }               # helm only: static valuesObject; no image key (R5)
  # platformPaths: { kind: <path> }  # optional; chosen by values `platform`
namespace: kubeflow               # Application destination namespace (not with instances)
# instances: { from: profiles, enabledBy: mlflow.enabled }  # optional: one Application per profile (ADR 0009)
namespaces: [kubeflow]            # every namespace the path writes to (AppProject allowlist)
dependsOn: [dashboard, istio]
defaultEnabled: true
stability: experimental           # experimental | ga (roadmap graduation rule); rendered in spec.info (#214)
docs: docs/modules/pipelines.md   # the module's user page, linked from spec.info (#214, rule M2)
translations: [domain, storage, database]   # which translation helpers apply
smokeTest: tests/e2e/pipelines.sh
# ignoreDifferences: [...]       # optional; fields another controller owns (adds RespectIgnoreDifferences=true)
# keep: [crds, pvcs]             # optional, kustomize only: kinds ArgoCD never prunes (crds, pvcs, namespaces; ADR 0011)
upstreamHelmChart: applications/pipeline/helm  # tracked; a switch follows ADR 0010
```

A translation helper may also return `namespace` (#162). The engine then moves the whole module there: destination, AppProject destinations, `source.kustomize.namespace`, and `CreateNamespace=false`. Only a `kustomize` module whose `namespaces` is exactly `[<namespace>]` may use it. Hub's `model-registry` is the only user.

A module is accepted only if it has a golden test scenario, a smoke test (or a documented reason it has none), and a docs page.

## 8. Identity

- The default is oauth2-proxy with Dex, because upstream tests that combination. Dex brokers to the user's IdP and is not used as a user database.
- Connectors come from values: Entra ID (`microsoft`), generic OIDC, GitHub, Google, LDAP. Client secrets are referenced through `secretRef` and never inlined.
- Profiles, owners, contributors and viewers come from `profiles[]` (#9). Contributor and viewer access uses KFAM's exact RoleBinding and AuthorizationPolicy shape, so the dashboard shows it.
- Group claims → profiles (`profiles[].groups`, #66, option a from #28). For each profile with groups, Keelson renders a group `RoleBinding` for each group, a namespace `RequestAuthentication` and an ALLOW `AuthorizationPolicy` on `request.auth.claims[groups]`. The `RequestAuthentication` lists the Dex issuer and the cluster's service-account issuers (`auth.serviceAccountIssuers`; Kind default from `platform`), or m2m tokens get 401. Namespaces without groups don't change. KFAM, the dashboard and Pipelines don't read groups at 26.10.0, so those still need `contributors` or `viewers` (goal 3 caveat). The upstream asks are in #28.
- Static users exist for Kind/CI only. The schema rejects them when `environment: production`, which also requires a connector.
- With `environment: production`, oauth2-proxy and Dex read their client and cookie secrets from Secrets that the user makes (`auth.oidcClient`, `auth.cookie`), not from upstream's public literals. Keelson never creates these Secrets.
- Connectors are added by replacing upstream's Dex `config.yaml` (the upstream-documented way). The re-stated upstream keys are checked against the pinned tag by `make kustomize-check`. With connectors, the issuer is the public `<domain URL>/dex` (#257): the gateway `dex-jwt` rule and oauth2-proxy expect it, and keys are still fetched in-cluster.
- A user-management GUI (Keycloak/Authentik) is an **optional future module** that sits behind Dex as one more connector. It is never the default.

## 9. Policy (no Kyverno in v0.1 to v0.3)

- **Pod Security baseline:** no policy engine. Upstream's `kubeflow-pss` overlay (dashboard module) labels every profile namespace `pod-security.kubernetes.io/enforce: baseline`, and Kubernetes Pod Security Admission enforces it. `tests/e2e/pss.sh` proves it. The CI `kind` job runs it after the core smoke tests. Values can't lower it.
- **Default labels:** upstream's profile controller sets them. `profileNamespaceLabels` adds labels through a patch on its `profiles-namespace-labels-data` ConfigMap (#11).
- **Secret copy:** none. KFP's profile controller creates each per-namespace object-store Secret through the store's IAM API. A remote copy of the bundled store is ADR 0007; it uses no policy engine. The user makes both copies of the Dex client Secret (ADR 0006).
- **No Kyverno in v0.1 to v0.3.** Keelson does not install Kyverno and has no `policy` values key; the schema rejects it. A new use after v0.3 needs a new plan (ADR 0006).

## 10. Storage and database
- **Bundled:** whatever upstream 26.10 bundles for Pipelines (SeaweedFS for objects, plus the bundled database). Clearly labelled not-for-production.
- **External database:** an external MySQL in v0.1 (PostgreSQL: see goal 7 and #40). TLS to MySQL waits for upstream: ML Metadata `1.14.0` can't check the server's host name (#146). Until then, Azure Database for MySQL is not a supported AKS path. Katib can use the same server, opt-in with `database.external.katib.enabled` (#167), with the same TLS limit.
- **Hub database:** the Hub modules can use an external PostgreSQL server, with credentials from a `secretRef` (`hub.<module>.database`, #169).
- **Object storage:** bundled SeaweedFS only. A copy to AWS S3 or Azure Blob with `storage.remoteSync` is planned (#38, ADR 0007); the local volume stays the primary copy.

## 11. Upgrades and tracking upstream
- `upstream.manifestsRef` is the single knob. Changing it should be the whole upgrade for users.
- `.github/workflows/upstream-watch.yaml` runs weekly. When `kubeflow/manifests` has a new release tag, it opens an `upstream-bump` issue containing the changed `example/kustomization.yaml` entries and the component version table.
- The same workflow asks each registry for every pinned image, each week (#211). It lists the release images (`hack/release-values.yaml`) and, in a separate section, the images only the Kind overlays use. Images pinned by digest are checked by their digest. When an image does not resolve, it opens one issue that names the image and its module, and comments on it each week. It closes the issue when every image resolves again. Not yet verified in a scheduled run.
- The `/upstream-bump` factory command then bumps the ref, re-renders the golden scenarios, verifies every module path still exists, refreshes or removes patches, and runs e2e.
- **Moving to upstream Helm charts:** for each module, track `upstreamHelmChart`. A module switches only when it meets criteria C1 to C7 of [ADR 0010](../adr/0010-upstream-kubeflow-helm-charts.md), one module per PR, and not before v1.0.0. Each `/upstream-bump` re-checks them.

## 12. Testing strategy

| Gate | Tool | Where |
|---|---|---|
| Chart lint | `helm lint` | pre-commit, CI |
| Schema | `values.schema.json` validated against every scenario's values | CI |
| Golden render | `helm template` per scenario in `tests/golden/<scenario>/` compared with the committed `expected.yaml` | CI (blocking) |
| Manifest validity | `kubeconform` on rendered output (with ArgoCD CRD schemas) | CI |
| Design rules | `hack/check_rules.py`: pinned revisions, source allowlist, sync wave on every Application, a reason header on every patch, no image in a patch (R5; one narrow exception today, the #223 `R5_PINNED_CONFIG` row; ADR 0007 amendment 2 adds a second one with #38), a verification ledger row for every docs page with an e2e debt note | CI (blocking) |
| E2E | Kind plus ArgoCD; sync to Healthy; smoke tests: log in through Dex, create a profile, start a workspace, run a sample pipeline | CI on `main` + nightly (opt-in, #147) + bump PRs |
| AKS | Manual checklist before each minor release | release |

## 13. Release and supply chain
- SemVer for the chart. `appVersion` = upstream Kubeflow release (e.g. `26.10.0`).
- Published as an OCI artifact to `ghcr.io/<org>/charts/keelson`, signed with cosign (keyless, GitHub OIDC).
- Build provenance, SLSA v1:
  - `0.4.x` is Build L2 (#203): `actions/attest-build-provenance` in the `publish` job attests the chart `.tgz` and the chart digest. Verify with `gh attestation verify`.
  - From `0.5.0`, Build L3 (#243). Two isolated jobs call `slsa-github-generator`: the generic generator for the `.tgz` (its provenance file is attached to the GitHub release) and the container generator for the chart digest on ghcr.io. The `publish` job's steps can't reach their signing identity. Verify with `slsa-verifier`. The L2 attestations are kept in `0.5.0`; dropping them is a later issue.
  - The generators are the only `uses:` pinned by tag, not by SHA: their README says they MUST be called by an exact `@vX.Y.Z` tag, because `slsa-verifier` checks it. W1 exempts only those two files at an exact tag. `publish` first checks with `git ls-remote` that the tag still points at the expected commit (`SLSA_GENERATOR_SHA`). GitHub resolves the tag when the run starts, so this check detects a moved tag; it cannot prevent it. It runs before anything is pushed, signed or released.
- Images referenced by the release:
  - Prereleases attach an image list (`images.txt`, `images.json`), attested with cosign to the chart digest, predicate type `https://abhishekpcnair.github.io/keelson/attestation/image-list/v1` (#229; `custom` up to `0.5.1`).
  - `0.1.0` and later: the `sbom` job makes a CycloneDX SBOM for each upstream image that any module can reference on `platform: generic` (`hack/release-values.yaml`), attests each to the chart digest and attaches `sbom.tar.gz` (#61). It scans each image by its `linux/amd64` digest, resolved at release time; `images.json` records the tag-to-digest map (#141). An image that upstream references but no registry serves is listed under `unpublished` and not scanned, only while its workload cannot schedule (`hack/unpublished_images.py`, #179). Images that a module names only in its config, env or args are listed from `hack/config_images.py` (#180, #222).
- A support policy: the current and previous upstream release, documented in `docs/support-matrix.md`.

## 14. Security
- No inline secrets in values. Secrets are referenced only through `secretRef` (compatible with External Secrets / Azure Key Vault CSI).
- The AppProject restricts allowed source repos and destination namespaces.
- Pod Security baseline by default for user namespaces. Upstream PSS components are used where available.
- `SECURITY.md` with a private reporting route.

## 15. Migration from deployKF
- `hack/deploykf-convert` (required by v0.2): converts the deployKF values that matter (domain, Dex connectors, profiles, external MySQL) into Keelson values, and lists what can't be converted. An external S3 store is reported, not converted, until #38.
- `docs/guides/from-deploykf.md`: covers a side-by-side install and data migration for the Pipelines database and artifacts. In-place migration is not supported.

## 16. Roadmap
- **v0.1:** core + auth + profiles + Pipelines + Workspaces, Kind + AKS docs
- **v0.2:** KServe (+ Knative), Katib, Trainer, deployKF converter
- **v0.3:** MLflow module (per-profile tracking servers, SSO through oauth2-proxy; #161, ADR 0009), Hub/Model Registry
- **v0.4 and later:** see [`docs/roadmap.md`](../roadmap.md) for the release train, its rules and the v1.0 definition. Release dates and scope moves are tracked in [issue #273](https://github.com/abhishekpcnair/keelson/issues/273).

## 17. Risks
| Risk | Mitigation |
|---|---|
| A single maintainer burns out | The factory automates bumps; scope is capped; recruit co-maintainers from deployKF users early |
| Upstream breaking changes (Dashboard v2, Workspaces) | Pinned refs; golden diffs make breakage visible; one module per PR |
| Upstream Helm charts change shape | Per-module switch; Kustomize fallback is kept for one release after each switch |
| Overlap with TheCodingSheikh chart | Reach out early; offer collaboration rather than competition |
| Positioning as the deployKF successor | Ask the deployKF maintainers before using that phrasing |

## 18. Open questions
- **Q1** Final project name (check GitHub org, domain, ArtifactHub and trademarks).
- ~~**Q2** ArgoCD: should v0.1 ship a bootstrap script that installs ArgoCD, or only document "bring your own ArgoCD"?~~ **Resolved:** a bootstrap script installs ArgoCD for Kind, dev and CI only; everywhere else is bring-your-own ArgoCD. See [ADR 0003](../adr/0003-kind-bootstrap-installs-argocd.md).
- ~~**Q3** Kyverno vs `ValidatingAdmissionPolicy` for the Pod Security baseline.~~ **Resolved for v0.1:** neither. Pod Security Admission, through upstream's labels (#11).
- **Q4** Production object store on Azure. Resolved by ADR 0007 (remote sync to Azure Blob). Not built yet: planned (#38).
- **Q5** *(resolved, #14)* Do not offer notebooks-v1 in v0.1, not even opt-in. Upstream removes it in Kubeflow 27.03 (`example/kustomization.yaml` at 26.10.0). Workspaces is the default.

## 19. Attribution
Design ideas, and possibly code under Apache-2.0 with attribution in `NOTICE`, come from deployKF, treebeardtech/kubeflow-bootstrap and TheCodingSheikh/helm-charts.
