# Module registry

One YAML file per module, following the module contract in `docs/design/0001-architecture.md` §7.
Loaded by the engine (`templates/_engine.tpl`) with `.Files.Glob "modules/*.yaml"`.
Module files are data only. Put no template logic here.

Fields:
- `name`, `wave`, `defaultEnabled`, `dependsOn`
- `stability`: `experimental` or `ga` (#190). Docs only: the engine never reads it and never renders it. A new module starts `experimental`. A change to `ga` needs the graduation rule in `docs/roadmap.md` (Policies) and an Advisor approval. `make rules` (M1) fails on a missing field or any other value. `make values-ref` writes it into the values reference and `docs/modules/README.md`.
- `source.type`: `kustomize` (ADR 0002), `keelson` (ADR 0004) or `helm` (ADR 0005)
  - `helm`: `source.helm.{repo, chart, version, digest}` for a third-party chart that `kubeflow/manifests` does not ship. `repo` is an OCI repo without a scheme (`ghcr.io/mlflow/charts`) or an `https://` Helm repo, and must be in `CHART_REPOS` in `hack/check_rules.py`. `version` is an exact stable `X.Y.Z`. `digest` is the OCI manifest digest (for an `https://` repo: the sha256 of the chart archive, the `digest` in its `index.yaml`): `make chart-cache` fails when the pulled chart differs; it is not rendered. Optional `source.values`: a static map under the translation's values in `helm.valuesObject`. No `image` key, ever (R5). No `upstreamHelmChart` field.
  - `kustomize`: `source.path`, and optional `source.platformPaths` (keyed by `platform`)
  - `keelson`: `source.component` (renders `templates/components/<component>.yaml`) and `source.values` (the values keys copied into `helm.valuesObject`). If every one of those keys is empty, the module renders no Application. Optional `source.context`: more values keys (dotted paths allowed, for example `auth.serviceAccountIssuers`) copied into `helm.valuesObject`; they never make the module render an Application. Optional `source.namespacesFrom`: a values list whose items' `name`s are added to the AppProject destinations. Add the component name to the `component` enum in `values.schema.json`.
- `namespace`: the Application destination namespace (not with `instances`)
- `instances` (optional, ADR 0009): `{from: profiles, enabledBy: <dotted path>}`. One Application `<name>-<profile>` for each `profiles[]` item where the path is `true`, with destination namespace `<profile>` and no `CreateNamespace`. The module renders nothing with zero instances, so it may be `defaultEnabled: true`. A profile that opts in while the module is off fails the render. Translations get the item as `instance`.
- `namespaces`: every namespace the path writes to, which builds the AppProject allowlist (checked by `make namespaces`)
- `translations`: names of translation helpers (`templates/_translate_<name>.tpl`). The engine calls
  `keelson.translate.<name>` for each and appends the returned patches to `spec.source.kustomize.patches`
  (a `helm` module: merges the returned `values` into `helm.valuesObject`).
  Unknown names fail the render. Known: `domain`, `auth`, `workspaceKinds`, `profileNamespaceLabels`, `database`, `hub`, `mlflow`, `mlflowRoutes`, `kserve`. A helper can return `skip: true`; then the module renders no Application. A helper can return `namespace` (only `hub`, for `model-registry`, #162): the whole module moves there. The engine sets `namespace`, `namespaces: [<namespace>]` (so the destination and the AppProject follow), renders `source.kustomize.namespace`, and uses `CreateNamespace=false`. This is allowed only for a `kustomize` module whose `namespaces` is exactly `[<namespace>]`; two helpers that return different namespaces fail the render. A skipped `kustomize` module still counts as enabled for `dependsOn`. A skipped `keelson` component does not, and its own `dependsOn` is not checked (`keelson-tls` with `tls.issuer: none`).
- `smokeTest`, `upstreamHelmChart` (tracking only; a switch follows [ADR 0010](../../../docs/adr/0010-upstream-kubeflow-helm-charts.md))
- `keep` (optional, #166, #289): the kinds in the module's build that ArgoCD must never prune: any of `crds`, `pvcs` and `namespaces` (the Namespace kind; not the registry's `namespaces:` field). The engine adds one patch per listed kind (when `argocd.pruneProtection` turns it on) that sets `argocd.argoproj.io/sync-options: Prune=false` on every object of that kind. Only for `source.type: kustomize`. `make kustomize-check` fails when the build ships a CRD, a PVC or a Namespace whose kind is not listed, when a listed kind is missing from the build, when a later patch drops the annotation, and when upstream already sets `argocd.argoproj.io/sync-options` on one of them. Example: `keep: [crds, pvcs]`.
- `ignoreDifferences` (optional): ArgoCD `ignoreDifferences` entries for fields another controller owns, such as a cert-manager-injected `caBundle`. Each entry needs `kind` and a non-empty `jsonPointers`, `jqPathExpressions` or `managedFieldsManagers`. The engine adds `RespectIgnoreDifferences=true`, and overrides can't remove these entries. `make kustomize-check` checks that each entry names a resource in the built upstream overlay.

User docs: `docs/modules/README.md`.

Wave bands (see `docs/argocd.md`): `-100…-40` platform, `0` dashboard, `10` profiles, `20` apps, `29+` v0.2, `50` v0.3 (MLflow).
A module's `wave` must be strictly higher than the wave of every module in its `dependsOn`; the engine fails otherwise.
