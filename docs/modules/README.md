# Modules

A module is one upstream Kubeflow component. Each module becomes one ArgoCD `Application`.
Modules are defined in `charts/keelson/modules/<name>.yaml`.

## Turn a module on or off

Use the module name as the key:

```yaml
modules:
  kubeflow-roles:
    enabled: false
```

If you don't set a key, the module's `defaultEnabled` applies.

Rendering fails if you name a module that doesn't exist. It also fails if you turn off a module
that another enabled module needs (`dependsOn`):

```
module dex depends on istio, which is disabled
```

## Platform

Set `platform: kind` on Kind clusters. Some modules switch to a Kind-specific upstream overlay.
The default is `generic`.

## What every Application gets

- The pinned source: `upstream.manifestsRepo` at `upstream.manifestsRef`.
  Keelson components (`keelson-profiles`, `keelson-tls`, `keelson-mlflow`) use this chart instead,
  and third-party chart modules (`mlflow`) their pinned chart; see below.
- A sync wave from the module file.
- Automated sync with prune and self-heal, `ServerSideApply`, `CreateNamespace`, and retries with backoff.
  Prune skips the CRDs, PVCs and Namespaces of kustomize modules (`Prune=false`, [What ArgoCD never prunes](../argocd.md#what-argocd-never-prunes)).
  `model-registry` gets `CreateNamespace=false`: it goes into a profile namespace, which the profile controller owns ([hub.md](hub.md)).
- The AppProject `argocd.project`. It allows only `upstream.manifestsRepo` plus `argocd.extraSourceRepos`,
  and only the namespaces that enabled modules write to.
- Three `spec.info` rows, which the ArgoCD UI shows on the Application (#214): **Docs** (the module's page),
  **Troubleshooting** ([An Application is not Healthy](../troubleshooting/applications.md)) and **Stability**.
  The links point at the release tag of the installed chart, for example
  `https://github.com/abhishekpcnair/keelson/blob/v<version>/docs/modules/pipelines.md`, so the page matches your version.
  They work for released charts from v0.5.1 on. A chart from a git checkout or an e2e build links to a tag that may
  not exist (e2e root-app installs show a prerelease version). The rows in the ArgoCD UI are not yet verified end to end.

## Fields other controllers own

Some modules tell ArgoCD to ignore fields that a controller writes at runtime, so the
Application stays Synced. For example, `istio` ignores the `caBundle` and `failurePolicy`
that istiod sets on its validating webhook. Aggregated ClusterRoles such as `kubeflow-admin`
ignore `.rules`, which the RBAC controller fills in.

Each `ignoreDifferences` entry, in a module file or in `appSpecOverride`, must have a `kind` and name
at least one field: `jsonPointers`, `jqPathExpressions` or `managedFieldsManagers`. Rendering fails otherwise.

The `istio` HPAs need a metrics-server. Without one, the `istio` Application shows Degraded.
`make kind-up` installs one; managed clusters such as AKS already have one.

## Keelson components

Some features need resources that upstream doesn't ship, for example `Profile`s from
`profiles[]`. A **component** module renders them (ADR 0004). Its Application points back at
this chart, at the same pinned version, with `component: <name>` and a copy of the values it needs:

```yaml
source:
  repoURL: ghcr.io/abhishekpcnair/charts
  chart: keelson
  targetRevision: "0.1.0"
  helm:
    valuesObject:
      component: profiles
      profiles: [{name: team-vision, owner: alice@example.com}]
```

- The default `keelson.selfSource` works only for a published release. Set it for a git checkout,
  a fork, a mirror or an air-gapped registry. `targetRevision` must be an exact version:
  ArgoCD treats anything else as a range, and it can't pin a Helm OCI chart by digest.
- A private registry needs an ArgoCD repository Secret (`type: helm`, `enableOCI: "true"`).
  Keelson never renders it.
- Under Flux, name the Secrets of a private registry or a private mirror in `gitops.flux.selfSource` and `gitops.flux.upstream`
  ([Private mirror and private registry](../flux.md#private-mirror-and-private-registry)). Not yet verified end to end.
- A component gets `SkipDryRunOnMissingResource` and no `CreateNamespace`.
- `appSpecOverride.source` is rejected for a component.
- `component` is internal. Never set it.

| Module | Wave | Renders | Needs |
|---|---|---|---|
| `keelson-tls` | -55 | with `tls.issuer: selfsigned` or `letsencrypt`: a cert-manager `Certificate` for `domain`, plus an ACME `ClusterIssuer` for `letsencrypt` ([domain-and-tls.md](../configuration/domain-and-tls.md)) | `cert-manager-kubeflow`, `istio-namespace` |
| `keelson-profiles` | 10 | a `Profile` per `profiles[]` entry ([profiles.md](../configuration/profiles.md)) | `dashboard` |
| `keelson-mlflow` | 55 | an Istio `VirtualService` per profile with `mlflow.enabled` ([mlflow.md](mlflow.md)) | `mlflow`, `kubeflow-istio-resources` |

## Third-party charts

A few modules install software that `kubeflow/manifests` does not ship, from that project's own Helm chart (ADR 0005). The chart and its version are pinned in the module file, and the Application uses the chart's default images. Keelson sets values through a translation; you can't pass chart values yourself.

| Module | Chart | Applications |
|---|---|---|
| `mlflow` | `ghcr.io/mlflow/charts/mlflow` `3.19.0` | one `mlflow-<profile>` per profile with `mlflow.enabled` (ADR 0009, [mlflow.md](mlflow.md)) |

- `appSpecOverride.source` is rejected for a chart module.
- A per-profile module gets no `CreateNamespace`: the profile controller owns the namespace.

## Add-on modules (opt-in)

Add-on modules (modules added after v0.1 that upstream's example enables) are off by default ([ADR 0008](../adr/0008-add-on-modules-are-opt-in.md)).
Turn one on with `modules.<name>.enabled: true`, and turn on the modules it needs too.

| Module | Wave | Needs | Page |
|---|---|---|---|
| `cluster-local-gateway` | 29 | `istio` | [knative.md](knative.md) |
| `knative-serving` | 30 | `istio`, `cert-manager-kubeflow`, `kubeflow-istio-resources`, `cluster-local-gateway` | [knative.md](knative.md) |
| `kserve` | 40 | `knative-serving`, `cluster-local-gateway`, `cert-manager-kubeflow` | [kserve.md](kserve.md) |
| `kserve-ui` | 45 | `kserve`, `dashboard` | [kserve.md](kserve.md) |

## Stability

Each module has a stability level in its module file:

```yaml
stability: experimental
```

- `experimental`: the module and its values keys may change in any minor release. Upgrade notes say what changed.
- `ga`: the module meets the graduation rule in the [roadmap](../roadmap.md#policies-adopted-now). From v1.0, its keys change only after a deprecation window.

Before v1.0, every module is `experimental`. The roadmap plans GA at v1.0, once each meets the graduation rule, for core, auth, the dashboard, profiles, Pipelines and Workspaces. KServe with Knative, Katib and Trainer become GA only if each one meets the rule. See the [v1.0 table](../roadmap.md#v10-definition).

Keelson renders the level as the **Stability** row of the module's Application (`spec.info`), so changing it changes the rendered Application.
You can't override it. `make rules` (rule M1) fails if a module file has no level or another value.
This table is generated from the module files (`make values-ref`). Default is the module's state when you don't set `modules.<name>.enabled`.
Some Keelson components are on but render nothing until their values are set (`profiles`, `tls.issuer`, `profiles[].mlflow`).

<!-- BEGIN module-stability: generated by hack/gen_values_ref.py -->
| Module | Default | Stability |
|---|---|---|
| `cert-manager` | on | `experimental` |
| `cert-manager-kubeflow` | on | `experimental` |
| `cluster-local-gateway` | off | `experimental` |
| `dashboard` | on | `experimental` |
| `dex` | on | `experimental` |
| `istio` | on | `experimental` |
| `istio-crds` | on | `experimental` |
| `istio-namespace` | on | `experimental` |
| `katib` | off | `experimental` |
| `keelson-mlflow` | on | `experimental` |
| `keelson-profiles` | on | `experimental` |
| `keelson-tls` | on | `experimental` |
| `knative-serving` | off | `experimental` |
| `kserve` | off | `experimental` |
| `kserve-ui` | off | `experimental` |
| `kubeflow-istio-resources` | on | `experimental` |
| `kubeflow-namespace` | on | `experimental` |
| `kubeflow-roles` | on | `experimental` |
| `mlflow` | per profile | `experimental` |
| `model-catalog` | off | `experimental` |
| `model-registry` | off | `experimental` |
| `oauth2-proxy` | on | `experimental` |
| `pipelines` | on | `experimental` |
| `spark-operator` | off | `experimental` |
| `trainer` | off | `experimental` |
| `workspace-kinds` | on | `experimental` |
| `workspaces` | on | `experimental` |
<!-- END module-stability -->

## Modules that work under Flux

With `gitops.engine: flux` (experimental), a kustomize module becomes a Flux Kustomization, and a Keelson component becomes HelmReleases.
Turning on a module that is not ported fails the render and names the module.
These lists are generated from the module files (`make values-ref`). A module works under Flux when its file has a `flux:` key.

<!-- BEGIN module-flux: generated by hack/gen_values_ref.py -->
| Works under Flux | Modules |
|---|---|
| Yes | `cert-manager`, `cert-manager-kubeflow`, `dashboard`, `dex`, `istio`, `istio-crds`, `istio-namespace`, `keelson-profiles`, `keelson-tls`, `kubeflow-istio-resources`, `kubeflow-namespace`, `kubeflow-roles`, `oauth2-proxy`, `pipelines`, `workspace-kinds`, `workspaces` |
| Not yet | `cluster-local-gateway`, `katib`, `keelson-mlflow`, `knative-serving`, `kserve`, `kserve-ui`, `mlflow`, `model-catalog`, `model-registry`, `spark-operator`, `trainer` |
<!-- END module-flux -->

So a profile with `mlflow.enabled: true` fails the render under Flux.

## Turning a module off leaves its resources running

Applications have no `resources-finalizer.argocd.argoproj.io`. When you disable a module,
ArgoCD deletes the Application but keeps what it deployed. This is on purpose: deleting CRDs
or namespaces by accident would delete user data. To remove a module's resources, delete them
yourself.

Flux does the same: every Kustomization has `deletionPolicy: Orphan`. The one exception is access from `profiles[]` ([Uninstall under Flux](../uninstall.md#under-flux)).

## Override an Application spec (unsupported)

`advanced.modules.<name>.appSpecOverride` is deep-merged over the generated `spec`:

```yaml
advanced:
  modules:
    dex:
      appSpecOverride:
        syncPolicy:
          automated:
            prune: false
```

This is an escape hatch. We don't support it, and it may break on upgrade.

`syncPolicy.syncOptions` in an override merge into the engine defaults by key (the text before `=`).
An entry with the same key replaces the default. A new key is added at the end. Each entry must be `Key=Value`.

```yaml
syncOptions: [CreateNamespace=false, PruneLast=true]
# result: [ServerSideApply=true, CreateNamespace=false, PruneLast=true]
```

You can't remove a default option. Set the opposite value instead, for example `CreateNamespace=false`.
`RespectIgnoreDifferences=true` stays on for modules with `ignoreDifferences`, from the module file or from your override.

`info` in an override merges into the generated rows by `name`, the same way. A row with the same name replaces the
generated one; a new name is added at the end. Each row needs a non-empty `name` and `value`. `Stability` can't be overridden.
Names are compared trimmed and without case, so a look-alike such as `docs`, a second `stability` or a duplicate name fails.

```yaml
info: [{name: Docs, value: https://docs.example.com/kubeflow/dashboard}, {name: Owner, value: platform-team}]
# result: Docs (yours), Troubleshooting, Stability, Owner
```

The override is an allow-list, so sources stay pinned and inside the AppProject:
- At the top level you may set only `syncPolicy`, `ignoreDifferences`, `info`,
  `revisionHistoryLimit` and `source`.
- Inside `source` you may set only `path` and `kustomize`.
- Inside `source.kustomize` you may set only `patches`, `commonLabels`, `commonAnnotations`,
  `namePrefix`, `nameSuffix` and `replicas`. Each patch takes `patch` (an inline string),
  `target` and `options`. Your patches are added after the patches Keelson generates from
  `domain` and `tls`; they don't replace them.
- A patch may not change an image, in YAML, JSON or JSON6902 form (no forked images).
- Allowed keys may not be `null`. For example, `syncPolicy: null` would turn off automated sync.

Anything else fails at render time. That includes newer ArgoCD fields such as `sourceHydrator`,
and Kustomize fields that load remote content, such as `components`.
`project`, `source.repoURL`, `source.targetRevision` and `destination.server` always come from values.
The engine checks every override, also the override of a disabled module.

## Smoke tests

Each module file has a `smokeTest` field. It is either a script path or `none` with a comment that gives the reason:

```yaml
smokeTest: tests/e2e/auth-redirect.sh
```

`make e2e` runs the smoke tests of the enabled modules after every Application is Healthy. Scripts can use the helpers in `tests/e2e/lib.sh`. See [tests/e2e/README.md](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/README.md).

## Add a module

1. Find the path in `.cache/upstream/<tag>` (`make upstream-cache`).
2. Add `charts/keelson/modules/<name>.yaml` with every field from the contract (design §7).
   List every namespace the path writes to in `namespaces`. Use `make namespaces` to check.
   Set `stability: experimental`. A new module always starts as experimental.
   Set `docs:` to the module's page under `docs/` (rule M2).
3. Add or update a golden scenario, a smoke test, and a docs page (add it to `nav` in `mkdocs.yml`).
4. Run `make values-ref` to update the generated module tables.

Core modules are described in [core.md](core.md). The dashboard is described in [dashboard.md](dashboard.md). Workspaces are described in [workspaces.md](workspaces.md). Pipelines is described in [pipelines.md](pipelines.md). Knative Serving is described in [knative.md](knative.md). KServe is described in [kserve.md](kserve.md). Katib is described in [katib.md](katib.md). Trainer is described in [trainer.md](trainer.md). Spark Operator is described in [spark.md](spark.md). The opt-in Hub modules (`model-catalog`, `model-registry`) are described in [hub.md](hub.md). MLflow is described in [mlflow.md](mlflow.md).
