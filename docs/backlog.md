# Seed backlog (create these as GitHub issues, in order)

Each issue goes through the factory: `/triage` → `/plan` → approve → `/implement` → `/review`.

| # | Title | Size | Notes |
|---|---|---|---|
| 1 | Engine: module registry → AppProject + Applications | M | Loop over `modules/*.yaml` (§7), shared `defaultAppSpec`, AppProject allowlist, first golden scenario `kind-core` with cert-manager, Istio, oauth2-proxy, Dex, namespace and roles |
| 2 | Sync waves + ArgoCD health checks for Kubeflow CRs | S | Document the resource customisations users add to argocd-cm |
| 3 | Bootstrap script: Kind cluster + ArgoCD | S | Decide open question Q2 |
| 4 | E2E harness: install, wait for Healthy, Dex login smoke test | M | Fill in `tests/e2e/run.sh` |
| 5 | Translation: `domain` + TLS issuer | M | Gateway hosts, oauth2-proxy redirect, Dex issuer |
| 6 | Translation: Dex connectors (Entra ID, OIDC, GitHub, static-for-Kind) | M | `secretRef` only; schema forbids static users in production |
| 7 | Dashboard module (central dashboard, profile controller, PodDefaults) | S | `applications/dashboard/overlays/istio` |
| 8 | Profiles as code + group → profile RoleBindings | M | Keelson-generated `keelson-profiles` Application |
| 9 | ~~Kyverno policies: secret copy, PSS baseline, namespace labels~~ | — | Not planned. No Kyverno in v0.1 to v0.3 (#114, [ADR 0006](adr/0006-kyverno-copies-the-oidc-client-secret.md)). Upstream's labels give the PSS baseline and namespace labels (#11). |
| 10 | Pipelines module + bundled/external storage and database | L | Split if over 400 lines |
| 11 | Workspaces module (Notebooks v2) | M | Decide open question Q5 for notebooks-v1 |
| 12 | Docs: Kind quickstart, AKS guide, values reference generated from the schema | M | |
| 13 | Release v0.1.0-alpha | S | `/release 0.1.0-alpha.1` |

## Check at each upstream bump

| Item | Reopen when |
|---|---|
| [#33](https://github.com/abhishekpcnair/keelson/issues/33) Profile health check | Upstream's profile controller persists Profile conditions (writes them through the status subresource) and sets `ProfileSucceed`. Check this at each upstream bump. |
| [#141](https://github.com/abhishekpcnair/keelson/issues/141) Kind-only image outside the SBOM set | Upstream pins `docker.io/bitnamisecure/kubectl` in `common/oauth2-proxy/components/cluster-jwks-proxy` (today `newTag: latest`). Then add a `platform: kind` render to the release image list. Check this at each upstream bump. |
| [#146](https://github.com/abhishekpcnair/keelson/issues/146) Pipelines external MySQL over TLS | ML Metadata ships a MySQL client that checks the host name, or upstream ships MySQL TLS for `applications/pipeline`. Check this at each upstream bump. |
| [#179](https://github.com/abhishekpcnair/keelson/issues/179) Unpublished KServe kernel-cache agent image | Upstream publishes `kserve/kserve-kernelcachenode-agent` at the pinned KServe tag, or drops the DaemonSet. Then remove its entry in `hack/unpublished_images.py`. `make kustomize-check` fails if the image or its node affinity changes. Check this at each upstream bump. |
| [#164](https://github.com/abhishekpcnair/keelson/issues/164) KServe `ingress` value restated | Upstream changes the `ingress` value of `inferenceservice-config`. Keelson restates it in `keelson.kserve.upstreamIngress`; `make kustomize-check` fails on drift. Then update the helper. Check this at each upstream bump. |
| [#180](https://github.com/abhishekpcnair/keelson/issues/180) Config images (#222) | `make kustomize-check` fails if a config image location gains, moves or turns on an image: `inferenceservice-config` (KServe), `config-deployment` and `Image/queue-proxy` (Knative), `katib-config` and `trial-templates` (Katib), API server env, Argo args and `pipeline-install-config` (Pipelines), controller args (cert-manager). An `args` location lists every image in that container's args and command, with no drift error for them. Classify it in `hack/config_images.py`. Check this at each upstream bump. |
| [#223](https://github.com/abhishekpcnair/keelson/issues/223) ART explainer default tag | Upstream sets `explainers.art.defaultImageVersion` in `applications/kserve/kserve` to a release tag. Then remove the patch in `keelson.translate.kserve` and its `R5_PINNED_CONFIG` row. `make kustomize-check` fails if upstream changes `explainers` or the KServe version moves. Check this at each upstream bump. |

## Watch

| Item | Act when |
|---|---|
| Docs toolchain: Material for MkDocs reaches end of life on 2027-05-05 (`requirements-docs.in`). `NO_MKDOCS_2_WARNING=1` hides the notice. | Before 2027-05-05: open an issue to evaluate Zensical, its successor. |
