# Knative Serving modules

Two modules install Knative Serving and the Istio gateway it uses for in-cluster traffic. KServe will build on them.
Both are **off by default** (opt-in, [ADR 0008](../adr/0008-add-on-modules-are-opt-in.md)).

Status: the smoke test passes on Kind in both install modes ([verification ledger](../verification.md)).

| Module | Wave | Upstream path (`26.10.0`) | Namespaces | What it installs |
|---|---|---|---|---|
| `cluster-local-gateway` | 29 | `common/istio/cluster-local-gateway/base` | `istio-system` | An Istio gateway Deployment, its Service, HPA and Gateway, and an allow-all AuthorizationPolicy. |
| `knative-serving` | 30 | `common/knative/knative-serving/overlays/gateways` | `knative-serving`, `istio-system` | Knative Serving v1.24.0 with net-istio: 12 CRDs, the activator, autoscaler, controller and webhook, and the `knative-local-gateway` Service in `istio-system`. |

Images are upstream only: six `gcr.io/knative-releases/...@sha256` images, and `docker.io/istio/proxyv2:1.31.3` (the same image as the `istio` module).

Knative also runs the `queue` sidecar image, named in `config-deployment` and the `queue-proxy` Image. The release image list and SBOMs include it (#222).

## Turn it on

Turn on both modules:

```yaml
modules:
  knative-serving: {enabled: true}
  cluster-local-gateway: {enabled: true}
```

`knative-serving` alone fails at render:

```
module knative-serving depends on cluster-local-gateway, which is disabled
```

The reason: the `knative-local-gateway` Service selects the `cluster-local-gateway` pods. Without them, in-cluster Knative routes have no gateway.

## Dependencies

- `cluster-local-gateway` needs `istio`.
- `knative-serving` needs `istio`, `cert-manager-kubeflow`, `kubeflow-istio-resources` and `cluster-local-gateway`.
  `config-istio` names the Gateway `kubeflow/kubeflow-gateway`, which `kubeflow-istio-resources` makes.

All of these except `cluster-local-gateway` are on by default.

## Limits

- **No JWT check on the local gateway by default.** Keelson installs `base`, as upstream's example does. It accepts requests without a JWT. In-cluster calls are still limited by the AuthorizationPolicies in each profile namespace. To check JWTs, turn on `auth.clusterLocalGateway.requireJwt`: see [Require a JWT at the local gateway](kserve.md#require-a-jwt-at-the-local-gateway) (#172).
- **Domain.** With `domain` set, Knative's `config-domain` uses it instead of upstream's `example.com` (#164). Knative Service URLs are `<name>.<namespace>.<domain>`. `kubeflow-gateway` does not serve these hosts yet, so external Knative Services are likely not Ready (likely, from source; not yet verified on a cluster). See the [gateway follow-up recorded on #164](https://github.com/abhishekpcnair/keelson/issues/164#issuecomment-7337014147). Knative Service URLs keep `http://` on a TLS install: Keelson does not change Knative's `default-external-scheme`. Without `domain`, upstream's `example.com` stays. See [Domain and TLS](../configuration/domain-and-tls.md#knative-and-kserve).
- **Not offered:** Knative Eventing, and the post-install Jobs (`knative-serving-post-install-jobs`).
- **Image list.** The release image list and SBOMs cover the modules turned on in `hack/release-values.yaml` (#165).
- Turning a module off leaves its resources running. See [README.md](README.md#turning-a-module-off-leaves-its-resources-running).

## Webhook rules

The Knative webhook rewrites the admission `rules` of two webhooks at runtime: `webhook.serving.knative.dev` and `validation.webhook.serving.knative.dev`. The module ignores `.webhooks[]?.rules` on these two, by name. Upstream's draft Helm chart leaves out the same two fields. No Knative webhook ships a `caBundle`, so nothing else is ignored.

## Under Flux

Both modules also run with `gitops.engine: flux`, from v0.6.2 ([Flux setup](../flux.md)). You turn them on in the same way.

- Flux ignores the same `rules` on the same two webhooks, through `spec.ignore`.
- `auth.clusterLocalGateway.requireJwt` renders the same path and patch. One early run of the KServe scenario with the JWT check has passed under Flux ([KServe](kserve.md#under-flux)). The Knative smoke test alone has not run with it under Flux.

## Smoke test

`tests/e2e/knative.sh` (`make e2e MODULES=knative`):
1. Waits for the Knative Deployments and `istio-system/cluster-local-gateway` to be Available.
2. Checks that `istio-system/knative-local-gateway` has endpoints.
3. Makes sure the test profile namespace `kubeflow-user-example-com` has a `default-editor` ServiceAccount.
4. Runs upstream's `tests/knative_serving_helm_smoke_test.sh` unchanged. It creates a cluster-local Knative Service and checks that the route returns its body.

Upstream's script then expects 403 without a JWT. The `base` gateway returns 200, so the wrapper accepts exactly that one failure and prints a note. With `auth.clusterLocalGateway.requireJwt` on, it accepts no failure (#172). Any other failure fails the test. The wrapper deletes the test Knative Service and AuthorizationPolicy on every exit.
