# Choosing a Kubeflow installer

**As of 2026-12-25 for the Keelson cells, and 2026-11-30 for the other projects.** Facts about other projects change. Each cell links to its source, and the [Sources](#sources) list gives the date each source was checked.
If a cell is wrong or out of date, please open an issue.

This page compares Keelson with five other ways to install Kubeflow:

- upstream Kustomize (the Kubeflow Community Distribution),
- the upstream Helm charts in the same repository,
- deployKF,
- Charmed Kubeflow,
- TheCodingSheikh's `kubeflow` Helm chart.

Keelson is an independent project. It is not affiliated with the Kubeflow project, with deployKF, with Canonical or with TheCodingSheikh.
Keelson borrows ideas from deployKF and from TheCodingSheikh's chart, and credits them in [`NOTICE`](https://github.com/abhishekpcnair/keelson/blob/main/NOTICE).

"Not verified" in a cell means we could not confirm the fact from a source we could read. It does not mean the feature is missing.

## Short answer

- You want the reference install, and you are happy to run `kustomize` and `kubectl`: use **upstream Kustomize**.
- You want one supported product, with a vendor to call: look at **Charmed Kubeflow**, or at another [packaged distribution](https://www.kubeflow.org/docs/started/installing-kubeflow/) listed by the Kubeflow project.
- You already run ArgoCD, you want one `values.yaml` for the whole platform, and you can accept a young project with one maintainer: try **Keelson**.
- You run Flux, not ArgoCD: Keelson v0.6.0 adds Flux support, but it is experimental and covers only the default modules, profiles and TLS ([Flux setup][k-flux]).
- You want the thinnest possible ArgoCD wrapper with no configuration layer: look at **TheCodingSheikh's chart**, or write your own ApplicationSet.
- You run deployKF today: its last release is `v0.1.5` (2024-05-27), on Kubeflow 1.8 ([repo][d-repo]). See [deployKF#256][d-256] for its status.

## Keelson and the upstream options

| | Keelson | Upstream Kustomize | Upstream Helm charts |
|---|---|---|---|
| Kubeflow version | `26.10.0` ([values][k-values]) | `26.10.0`, tag commit dated 2026-11-06 ([tag][u-tag]) | The charts ship inside the `26.10.0` tag ([tree][u-tree]) |
| Delivery | One Helm chart renders ArgoCD Applications ([design §5][k-design-arch]) | `kustomize build` piped to `kubectl apply` ([README][u-readme]) | `helm install` per component. No umbrella chart at `26.10.0` ([tree][u-tree]) |
| ArgoCD required | Yes, or Flux from v0.6.0 (experimental, [Flux setup][k-flux]). Kind's bootstrap script installs it; elsewhere you bring your own ([ADR 0003][k-adr3]) | No ([README][u-readme]) | No ([dashboard chart][u-helm-dash]) |
| Config surface | One `values.yaml` with a JSON schema. You set intent: `domain`, `auth.connectors`, `profiles` ([values reference][k-ref]) | Your own Kustomize overlays and components ([README, "Upgrading and Extending"][u-upgrade]) | Helm values per chart ([pipelines chart][u-helm-kfp]) |
| Manifests | Wrapped. Applications point at upstream paths at a pinned tag, plus small patches that each carry a header ([ADR 0001][k-adr1]) | The source of truth ([dashboard chart][u-helm-dash]) | Generated from Kustomize. "Kustomize remains the source of truth" ([dashboard chart][u-helm-dash]) |
| Images | Upstream only. `hack/check_rules.py` fails the build on a non-upstream image ([rules][k-rules]) | Upstream | Upstream (same payloads as Kustomize) ([dashboard chart][u-helm-dash]) |
| Identity providers | Dex and oauth2-proxy. Connectors: OIDC, Microsoft Entra ID, GitHub; static users outside `environment: production` ([authentication][k-auth]) | Dex and oauth2-proxy. Any Dex connector, configured by hand ([README][u-readme]) | Dex and oauth2-proxy charts exist ([tree][u-tree]). Connector options not verified |
| Profiles as code | Yes, in `values.yaml` ([profiles][k-profiles]) | No profile list. The example installs one profile, `kubeflow-user-example-com` ([README][u-readme]) | Not verified |
| Group-based access | Partial. Groups grant Kubernetes RBAC and workload network access. Workspaces access for a group member does not work yet: the member gets `403` through the gateway ([#260][k-260]). The dashboard namespace list and Pipelines still need per-user bindings, because upstream does not read groups there at `26.10.0` ([profiles][k-profiles-groups], [#28][k-28]). The RBAC covers checks made with the Dex groups, not always `kubectl` ([profiles][k-profiles-groups]). The groups e2e test (`tests/e2e/groups.sh`) passes in the release matrix and asserts that `403` ([ledger][k-ledger]) | Per user by default. Group RoleBindings work for Workspaces only, added by hand. Upstream's dashboard, KFAM and Pipelines don't read groups at `26.10.0` ([#28][k-28]) | Same as Kustomize |
| Upgrades | A weekly job opens a bump issue; the `/upstream-bump` command makes the PR and runs e2e ([design §11][k-design-upgrades]). No upstream bump has shipped yet | Manual. The README gives "a rough description for advanced users" ([README][u-upgrade]) | The pipelines chart says some upgrades are "not yet verified" and the chart is a "Draft" ([pipelines chart][u-helm-kfp]) |
| Supply chain | The release workflow signs the chart with cosign and makes a CycloneDX SBOM per upstream image (attested, or a signed reference for an SBOM over 16 MiB). Releases from `v0.1.0` (2026-12-01) are signed. The SBOM archive is on `v0.1.0`, `v0.4.1`, `v0.4.2`, `v0.5.0`, `v0.5.1` and `v0.5.2`; `v0.2.0`, `v0.3.0` and `v0.4.0` have none, and only partial SBOM attestations; this will not be fixed ([#275](https://github.com/abhishekpcnair/keelson/issues/275)) ([design §13][k-design-release], [releases][k-releases]) | Not verified | Not verified |
| Maintenance | One maintainer. First releases on 2026-12-01: `v0.1.0`, `v0.2.0`, `v0.3.0` and `v0.4.0`; `v0.4.1` on 2026-12-02; `v0.4.2` on 2026-12-07; `v0.5.0` on 2026-12-16; `v0.5.1` on 2026-12-19; `v0.5.2` on 2026-12-24. Latest release `v0.6.0` (release commit 2026-12-25) ([tags][k-tags]) | Active. Two releases a year; each is supported for about six months, best effort ([README][u-readme]) | Active. Marked experimental or draft at `26.10.0` ([README][u-readme], [pipelines chart][u-helm-kfp]). Upstream closed the Helm proposal on 2026-10-31 with "the beta is available" ([#2730][u-2730]). When Keelson switches a module: [ADR 0010][k-adr10] |

Keelson's platform support: Kind is tested in CI. AKS has a manual checklist and is **not yet validated** ([support matrix][k-matrix]).
The last recorded Kind run of core, dashboard, Workspaces, Pipelines and profiles in the verification ledger passed on 2026-11-29 ([run][k-e2e-run]). This does not mean `main` is green today; check the [e2e workflow runs][k-e2e-runs].

## Keelson and the other distributions

| | Keelson | deployKF | Charmed Kubeflow | TheCodingSheikh's chart |
|---|---|---|---|---|
| Kubeflow version | `26.10.0` ([values][k-values]) | 1.8 (`v1.8.0` notebook images) ([values][d-values-nb]) | 1.11 ([bundle][c-bundle]) | 1.11, through the branch `v1.11-branch`, not a tag ([values][t-values]) |
| Delivery | Helm chart → ArgoCD Applications | A values file → a gomplate generator → ArgoCD Applications ([generator][d-gen], [README][d-readme]) | Juju charms (operators) ([bundle][c-bundle-yaml]) | Helm chart → one ArgoCD AppProject and one Application per upstream path ([template][t-app]) |
| ArgoCD required | Yes, or Flux from v0.6.0 (experimental) | Yes ([deployKF#110][d-110] asks to remove it) | No. Juju is required ([README][c-readme]) | Yes ([README][t-readme]) |
| Config surface | One `values.yaml`, intent-level, with a schema | One values file, intent-level ([values][d-values]) | Juju charm configuration ([bundle][c-bundle-yaml]) | Upstream paths and ArgoCD fields. No intent layer ([values][t-values]) |
| Manifests | Wrapped (pinned upstream paths) | Re-templated into the generator ([generator][d-gen]) | Re-packaged as charms ([bundle][c-bundle-yaml]) | Wrapped (upstream paths) ([template][t-app]) |
| Images | Upstream only | Some forked images: `ghcr.io/deploykf/dashboard`, a Pipelines fork `2.1.0-deploykf.0`, and Bitnami helper images ([dashboard][d-values-img], [Pipelines][d-values-kfp], [Bitnami][d-values-bitnami]) | Not verified | Upstream (the chart sets no images) ([template][t-app]) |
| Identity providers | Dex: OIDC, Entra ID, GitHub | Dex, any connector ([values][d-values-dex]) | Dex (`dex-auth` charm) and `oidc-gatekeeper` ([bundle][c-bundle-yaml]). Connector options not verified | Upstream Dex and oauth2-proxy overlays, as upstream ships them ([values][t-values]) |
| Profiles as code | Yes | Yes ([values][d-values-groups]) | Not verified | No |
| Group-based access | Partial, see above. Groups come from the identity provider's `groups` claim | Groups are lists of users declared in the values file ([values][d-values-groups]) | Not verified | No |
| Upgrades | Weekly bump issue, then a bump PR with e2e; none shipped yet | Manual port per Kubeflow release; stopped at 1.8 ([deployKF#256][d-256]) | Juju handles day-2 operations ([README][c-readme]). 1.11; upstream's latest is `26.10.0` | Change `kubeflowManifestsRepoBranch` ([values][t-values]) |
| Supply chain | Signed releases from `v0.1.0`; SBOM archives on `v0.1.0`, and on each release from `v0.4.1` to `v0.5.2` | Not verified | Not verified | Not verified |
| Commercial support | No | None found | Yes, from Canonical ([Kubeflow support page][kf-support]) | None found |
| Maintenance (last release or change) | One maintainer. Latest release `v0.6.0` (release commit 2026-12-25) | Last release `v0.1.5`, 2024-05-27, on Kubeflow 1.8. Not archived ([repo][d-repo]); see [deployKF#256][d-256] | Active. 1.11 bundle released 2026-04-15 ([commit][c-bundle]) | Chart last changed 2026-01-04 ([commit][t-commit]) |

## When not to pick Keelson

- **You run neither ArgoCD nor Flux, and don't want to.** Keelson renders objects for one of them and nothing else. Its Flux support is experimental ([Flux setup][k-flux]). Use upstream Kustomize or the upstream Helm charts.
- **You manage several clusters from one ArgoCD.** Multi-cluster is a non-goal ([design §3][k-design-goals]). deployKF supported it with an Application name prefix ([values][d-values-argocd]), but deployKF's last release is from 2024-05-27.
- **Your nodes are ARM64.** ARM64 is a non-goal for Keelson ([design §3][k-design-goals]). Upstream warns that some images may not exist for `linux/arm64` ([README][u-readme-arm]).
- **You need a commercially supported product.** Keelson has no vendor behind it. Look at Charmed Kubeflow or the other [packaged distributions](https://www.kubeflow.org/docs/started/installing-kubeflow/).
- **You can't depend on one maintainer.** Keelson has one maintainer today. If that maintainer stops, you keep a working install of plain upstream manifests, but no new releases.
- **You need modules beyond core today.** Keelson's stable set is core, the dashboard, Pipelines and Workspaces. Knative, KServe, Katib and Trainer (`v0.2.0`), and MLflow and Hub (`v0.3.0`) are opt-in and experimental. Their smoke tests pass on Kind in the release matrix; what those tests leave out is in the [ledger][k-ledger].
- **You need group-based access in the dashboard or in Pipelines.** Upstream does not read groups there at `26.10.0`. Keelson waits for upstream here ([#28][k-28]).
- **You need a platform other than Kind or AKS.** Only Kind is tested in CI. AKS is not yet validated. Anything else, such as EKS or GKE, is untested ([support matrix][k-matrix]).

## Sources

All sources were checked on 2026-11-30.
`github.com/kubeflow/manifests` now redirects to `github.com/kubeflow/community-distribution`; the links use the new name.
Links to other projects point at a fixed tag or commit, so they show what we read:

- Upstream: tag `26.10.0` ([tree][u-tree]).
- deployKF: tag `v0.1.5`, commit `5631e26`, 2024-05-27 ([repo][d-repo]).
- Charmed Kubeflow: `canonical/bundle-kubeflow` commit `8107887`, 2026-04-15 ([commit][c-bundle]).
- TheCodingSheikh's chart: `TheCodingSheikh/helm-charts` commit `ab09511`, 2026-01-04 ([commit][t-commit]).

The Kubeflow support page was read from the `kubeflow/website` source at commit `ecdbc7d` ([page][kf-support]).
Issues are linked as they were on 2026-11-30: deployKF#256 was opened on 2025-05-02 and had its last comment on 2026-01-27; upstream #2730 was closed on 2026-10-31.

[k-values]: https://github.com/abhishekpcnair/keelson/blob/main/charts/keelson/values.yaml
[k-design-arch]: design/0001-architecture.md#5-architecture
[k-design-goals]: design/0001-architecture.md#3-goals-and-non-goals
[k-design-upgrades]: design/0001-architecture.md#11-upgrades-and-tracking-upstream
[k-design-release]: design/0001-architecture.md#13-release-and-supply-chain
[k-adr1]: adr/0001-wrap-upstream-dont-copy.md
[k-adr3]: adr/0003-kind-bootstrap-installs-argocd.md
[k-adr10]: adr/0010-upstream-kubeflow-helm-charts.md
[k-flux]: flux.md
[k-ref]: reference/values.md
[k-auth]: configuration/authentication.md
[k-profiles]: configuration/profiles.md
[k-profiles-groups]: configuration/profiles.md#what-works-and-what-doesnt-v01
[k-rules]: https://github.com/abhishekpcnair/keelson/blob/main/hack/check_rules.py
[k-matrix]: support-matrix.md
[k-28]: https://github.com/abhishekpcnair/keelson/issues/28
[k-tags]: https://github.com/abhishekpcnair/keelson/tags
[k-releases]: https://github.com/abhishekpcnair/keelson/releases
[k-ledger]: verification.md
[k-260]: https://github.com/abhishekpcnair/keelson/issues/260
[k-e2e-run]: https://github.com/abhishekpcnair/keelson/actions/runs/46312079204
[k-e2e-runs]: https://github.com/abhishekpcnair/keelson/actions/workflows/e2e.yaml
[k-sbom-run]: https://github.com/abhishekpcnair/keelson/actions/runs/46511667061
[u-readme]: https://github.com/kubeflow/community-distribution/blob/26.10.0/README.md
[u-upgrade]: https://github.com/kubeflow/community-distribution/blob/26.10.0/README.md#upgrading-and-extending
[u-readme-arm]: https://github.com/kubeflow/community-distribution/blob/26.10.0/README.md#arm64--aarch64-note
[u-tag]: https://github.com/kubeflow/community-distribution/releases/tag/26.10.0
[u-tree]: https://github.com/kubeflow/community-distribution/tree/26.10.0
[u-helm-dash]: https://github.com/kubeflow/community-distribution/blob/26.10.0/applications/dashboard/helm/README.md
[u-helm-kfp]: https://github.com/kubeflow/community-distribution/blob/26.10.0/applications/pipeline/helm/README.md
[u-2730]: https://github.com/kubeflow/community-distribution/issues/2730
[kf-support]: https://github.com/kubeflow/website/blob/ecdbc7dd3f96331030fa20e007b622e6c153a237/content/en/docs/started/support.md#support-from-commercial-providers-in-the-kubeflow-ecosystem
[d-repo]: https://github.com/deployKF/deployKF/tree/v0.1.5
[d-readme]: https://github.com/deployKF/deployKF/blob/v0.1.5/README.md
[d-gen]: https://github.com/deployKF/deployKF/tree/v0.1.5/generator
[d-values-kfp]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L1787-L1788
[d-values-bitnami]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L1042-L1062
[d-values]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml
[d-values-argocd]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L6-L14
[d-values-dex]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L500-L505
[d-values-img]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L627
[d-values-nb]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L1492-L1497
[d-values-groups]: https://github.com/deployKF/deployKF/blob/v0.1.5/generator/default_values.yaml#L945-L975
[d-256]: https://github.com/deployKF/deployKF/issues/256
[d-110]: https://github.com/deployKF/deployKF/issues/110
[c-bundle]: https://github.com/canonical/bundle-kubeflow/commit/8107887543e75d9346c702091cd56719128af422
[c-bundle-yaml]: https://github.com/canonical/bundle-kubeflow/blob/8107887543e75d9346c702091cd56719128af422/releases/1.11/stable/bundle.yaml
[c-readme]: https://github.com/canonical/bundle-kubeflow/blob/8107887543e75d9346c702091cd56719128af422/README.md
[t-commit]: https://github.com/TheCodingSheikh/helm-charts/commit/ab09511eef872edf5458db4ce6747ebf3bca50c1
[t-readme]: https://github.com/TheCodingSheikh/helm-charts/blob/ab09511eef872edf5458db4ce6747ebf3bca50c1/charts/kubeflow/README.md
[t-values]: https://github.com/TheCodingSheikh/helm-charts/blob/ab09511eef872edf5458db4ce6747ebf3bca50c1/charts/kubeflow/values.yaml#L5-L6
[t-app]: https://github.com/TheCodingSheikh/helm-charts/blob/ab09511eef872edf5458db4ce6747ebf3bca50c1/charts/kubeflow/templates/application.yaml
