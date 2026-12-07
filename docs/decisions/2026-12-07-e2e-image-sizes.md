# E2E image sizes: which Kubeflow images could CI cache? (2026-12-07)

Investigation for #252. Plan: #252 comment 7319596785. Advisor ruling: #252 comment 7481045243. Nothing here changes a workflow, `make kind-up` or a cache. The Advisor decides from these numbers before any cache is built.

## Method

`hack/image_sizes.py` (`make image-sizes`) renders each e2e scope's golden scenario, builds each Application as `hack/list_images.py` does, and asks each registry for the `linux/amd64` manifest. The size is `config.size` plus the sum of `layers[].size`: the compressed bytes a pull downloads. A `ctr export` cache entry holds the same blobs plus small index files, so the two differ by a few percent at most. No layer was downloaded.

Each image gets one category:

- **deployed**: in a workload's container list. Every run pulls it.
- **config**: named only in a controller's config (`hack/config_images.py`, for example KServe's storage initializer). Pulled when a workload needs it.
- **on-demand**: named only in a ServingRuntime, ClusterServingRuntime, TrainingRuntime, ClusterTrainingRuntime or WorkspaceKind option. Pulled only when a workload uses that option.

Run on 2026-12-07 at `integration/v0.5` `2a487e7`, upstream `26.10.0`. Not measured from this session: `quay.io`, `registry.k8s.io` and `nvcr.io` (proxy 403), and the `mlflow` scope (`make chart-cache` could not fetch the MLflow chart blob). This session could not move to the environment saved for the repository, so it could not ask for those hosts (ruling amendment 4). The missing images are listed below for the owner's run.

## Per scope

| Scope | Deployed (n, GB) | Config (n, GB) | On-demand (n, GB) | Missing | Pulled |
|---|---|---|---|---|---|
| core | 32, 3.04 | 0, 0.00 | 7, 16.78 | 5 | not measured |
| profiles | 32, 3.04 | 0, 0.00 | 7, 16.78 | 5 | not measured |
| lite | 16, 0.67 | 0, 0.00 | 7, 16.78 | 4 | not measured |
| external-mysql | 31, 2.81 | 0, 0.00 | 7, 16.78 | 5 | not measured |
| katib-external-db | 16, 0.65 | 0, 0.00 | 0, 0.00 | 4 | not measured |
| hub | 36, 3.43 | 0, 0.00 | 7, 16.78 | 5 | not measured |
| hub-external-db | 34, 3.16 | 0, 0.00 | 7, 16.78 | 5 | not measured |
| knative | 38, 3.17 | 0, 0.00 | 7, 16.78 | 5 | not measured |
| kserve | 43, 3.41 | 4, 0.37 | 22, 63.74 | 7 | not measured |
| katib | 17, 0.88 | 0, 0.00 | 0, 0.00 | 4 | not measured |
| trainer | 34, 3.07 | 0, 0.00 | 15, 48.85 | 7 | not measured |

GB is 10^9 bytes and excludes missing images. `tls` is `core` plus an overlay, with the same images. On-demand totals are what the manifests list, not what a run pulls. KServe and Trainer list large runtime images (vLLM, SGLang, DeepSpeed) that no smoke test starts. Not in any count: Pipeline step images, Knative's `queue-proxy` (a Knative `Image` resource), and the test databases of the external-DB scopes. Only a node list from a real run shows those.

## Images of the `kind` job

Only the `kind` job (scope `core` or `profiles`) may use a cache. The release matrix runs cold on purpose (#250 condition 7), so caching its images saves nothing. Both scopes list the same images. "Scopes" counts the 11 measured scopes that list the image.

| Image | Registry | MB | Category | Scopes | Tag | Proposed |
|---|---|---|---|---|---|---|
| `ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter-scipy:v1.10.0` | ghcr.io | 1295 | on-demand | 9/11 | pinned | option B |
| `ghcr.io/kubeflow/kfp-visualization-server:2.18.0` | ghcr.io | 881 | deployed | 8/11 | pinned | 7 |
| `docker.io/alpine/k8s:1.37.1` | docker.io | 321 | deployed | 8/11 | pinned | 1 |
| `mysql:8.4` | docker.io | 231 | deployed | 7/11 | pinned | 2 |
| `ghcr.io/chrislusf/seaweedfs:4.51@sha256:f7a4…34b8` | ghcr.io | 197 | deployed | 8/11 | pinned | 8 |
| `ghcr.io/kubeflow/kfp-frontend:2.18.0` | ghcr.io | 185 | deployed | 8/11 | pinned | 9 |
| `ghcr.io/kubeflow/kfp-metadata-envoy:2.18.0` | ghcr.io | 144 | deployed | 8/11 | pinned | 10 |
| `ghcr.io/kubeflow/dashboard/dashboard:v2.0.1` | ghcr.io | 107 | deployed | 11/11 | pinned | 11 |
| `ghcr.io/kubeflow/kfp-api-server:2.18.0` | ghcr.io | 94 | deployed | 8/11 | pinned | 12 |
| `docker.io/istio/proxyv2:1.31.3` | docker.io | 90 | deployed | 11/11 | pinned | 3 |
| `docker.io/bitnamisecure/kubectl:latest` | docker.io | 81 | deployed | 11/11 | floating | never |
| `docker.io/istio/pilot:1.31.3` | docker.io | 74 | deployed | 11/11 | pinned | 4 |
| `ghcr.io/kubeflow/kfp-metadata-writer:2.18.0` | ghcr.io | 74 | deployed | 8/11 | pinned | 13 |
| `docker.io/istio/install-cni:1.31.3` | docker.io | 74 | deployed | 11/11 | pinned | 5 |
| `gcr.io/tfx-oss-public/ml_metadata_store_server:1.14.0` | gcr.io | 71 | deployed | 8/11 | pinned | 14 |
| `ghcr.io/dexidp/dex:v2.46.1` | ghcr.io | 51 | deployed | 11/11 | pinned | 15 |
| `ghcr.io/kubeflow/notebooks/workspaces-frontend:v2.0.0` | ghcr.io | 48 | deployed | 9/11 | pinned | 16 |
| `ghcr.io/kubeflow/notebooks/workspaces-backend:v2.0.0` | ghcr.io | 42 | deployed | 9/11 | pinned | 17 |
| `ghcr.io/kubeflow/kfp-scheduled-workflow-controller:2.18.0` | ghcr.io | 41 | deployed | 8/11 | pinned | 18 |
| `ghcr.io/kubeflow/kfp-cache-server:2.18.0` | ghcr.io | 40 | deployed | 8/11 | pinned | 19 |
| `ghcr.io/kubeflow/kfp-persistence-agent:2.18.0` | ghcr.io | 37 | deployed | 8/11 | pinned | 20 |
| `ghcr.io/kubeflow/dashboard/profile-controller:v2.0.1` | ghcr.io | 33 | deployed | 11/11 | pinned | 21 |
| `ghcr.io/kubeflow/notebooks/workspaces-controller:v2.0.0` | ghcr.io | 32 | deployed | 9/11 | pinned | 22 |
| `ghcr.io/kubeflow/kfp-viewer-crd-controller:2.18.0` | ghcr.io | 26 | deployed | 8/11 | pinned | 23 |
| `ghcr.io/kubeflow/dashboard/access-management:v2.0.1` | ghcr.io | 20 | deployed | 11/11 | pinned | 24 |
| `ghcr.io/kubeflow/dashboard/poddefaults-webhook:v2.0.1` | ghcr.io | 20 | deployed | 11/11 | pinned | 25 |
| `ghcr.io/metacontroller/metacontroller:v4.17.6@sha256:1c08…97dd` | ghcr.io | 19 | deployed | 8/11 | pinned | 26 |
| `docker.io/alpine:3.23` | docker.io | 4 | deployed | 8/11 | pinned | 6 |
| `quay.io/argoproj/workflow-controller:v4.1.6` | quay.io | missing | deployed | 8/11 | pinned | owner's run |
| `quay.io/jetstack/cert-manager-cainjector:v1.21.2` | quay.io | missing | deployed | 11/11 | pinned | owner's run |
| `quay.io/jetstack/cert-manager-controller:v1.21.2` | quay.io | missing | deployed | 11/11 | pinned | owner's run |
| `quay.io/jetstack/cert-manager-webhook:v1.21.2` | quay.io | missing | deployed | 11/11 | pinned | owner's run |
| `quay.io/oauth2-proxy/oauth2-proxy:v7.15.5` | quay.io | missing | deployed | 11/11 | pinned | owner's run |

The Workspaces smoke test (`tests/e2e/workspaces.sh`) starts one Workspace with `jupyter-scipy:v1.10.0` (upstream `tests/workspace.test.kubeflow-user-example-com.yaml`). Both `kind` job scopes run it, so every `kind` run pulls that one on-demand image. The other six WorkspaceKind options (three `jupyter-scipy` and three `jupyter-pytorch-cuda-full` tags, 15.49 GB) are never pulled, so the table leaves them out.

`docker.io/bitnamisecure/kubectl:latest` is a floating tag that upstream sets. It is tracked in the #141 row of `docs/backlog.md`. It is never proposed for the cache.

Missing elsewhere (not in the `kind` job): `quay.io/brancz/kube-rbac-proxy:v0.18.0`, `registry.k8s.io/jobset/jobset:v0.13.0`, `nvcr.io/nvidia/jax:25.10-py3`, `nvcr.io/nvidia/tritonserver:23.05-py3`, and the ArgoCD image `quay.io/argoproj/argocd:v3.6.3`.

## Budget

GitHub keeps 10 GB of Actions cache per repository and evicts the oldest entries beyond that. Both image caches carry the month in their key, so for up to 7 days two entries of each can live at once.

Budget for one Kubeflow entry = (10 GB / 2 − ArgoCD entry) × 0.9 (10 percent headroom).

The measured ArgoCD images (dex, redis) are 0.09 GB; `argocd` itself is missing. So the budget is at most **4.42 GB**. Other cache users (for example setup-python) are not counted: the owner reads them in Settings > Actions > Caches. This session cannot read the Actions cache API.

## Proposed rule, for the Advisor

1. Only images that the `kind` job pulls.
2. Never a floating tag.
3. Registries that have rate-limited Keelson CI first (docker.io, #269), then the rest by size. No ghcr.io, gcr.io, quay.io or registry.k8s.io pull has a 429 on record.
4. Stop at the budget.

The `Proposed` column is the order this rule gives. Options:

- **A: deployed images only.** The 26 measured images: 2.96 GB, plus the 5 quay.io images (not measured). It fits the budget. It includes all 6 docker.io images (0.79 GB together), the ones with a rate-limit record.
- **B: A plus `jupyter-scipy:v1.10.0`.** 4.26 GB plus the quay.io images. It fits only if those 5 images are under 0.16 GB together. The owner's run settles it.
- **C: docker.io only.** 0.79 GB. The smallest cache that covers the registry with a rate-limit record.

`mysql:8.4` and `alpine:3.23` are minor-version tags that Docker moves to each new patch release. The monthly key handles that, as for ArgoCD's redis (#250).

## Not proven

- The pull time saved on GitHub runners. "Pulled" is not measured until an owner's run exists (ruling amendment 3).
- That `ctr import` of about 3 GB into 3 Kind nodes is faster than a pull. Not yet verified end to end.
- The local Kind image cache (#251) does not help here: it is for laptops only, and `make rules` (K1) keeps it out of the workflows.

## Owner's run (optional, not a merge gate)

On a cold cluster (`IMAGE_CACHE_DIR` unset, no local Kind image cache), from a checkout of this branch:

```bash
make upstream-cache TAG=26.10.0 && make kind-up && make e2e MODULES=profiles
for n in $(kind get nodes --name keelson); do docker exec "$n" crictl images -o json > "$n.json"; done
kubectl get events -A --field-selector reason=Pulled -o json > pulled-events.json
make kind-down
make image-sizes ARGS="--scope core --scope profiles --allow-missing"
```

Post the Markdown output, the node lists and the 10 longest pulls from `pulled-events.json` on #252. The builder then fills the "Pulled" column and the missing sizes by hand.
