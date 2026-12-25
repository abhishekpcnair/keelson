# KServe modules

Two modules install KServe for model serving and its models web app. They build on the [Knative modules](knative.md).
Both are **off by default** (opt-in, [ADR 0008](../adr/0008-add-on-modules-are-opt-in.md)).

Status: the Serverless smoke test passes on Kind in both install modes ([verification ledger](../verification.md)). It does not test cluster-local auth.

| Module | Wave | Upstream path (`26.10.0`) | Namespace | What it installs |
|---|---|---|---|---|
| `kserve` | 40 | `applications/kserve/kserve` | `kserve` | KServe v0.21.0: the controller, the LLM and local-model controllers, 20 CRDs, 15 ClusterServingRuntimes and the webhooks. |
| `kserve-ui` | 45 | `applications/kserve/kserve-ui` | `kserve` | The models web app 1.1.0 at `/kserve-endpoints/`. The dashboard menu already links there. |

Images are upstream only. The serving runtime images (for example vLLM, Triton and the KServe model servers) are pulled only when a model uses that runtime.

KServe also runs images that only its config names: `storage-initializer` (for every model with a `storageUri`), `agent` (logger and batcher), `router` (InferenceGraph) and the ART explainer default, `art-explainer:v0.21.0` (#223). The release image list and SBOMs include them (#180). The list covers images named in manifests and in module config, not images built into controller binaries.

## Turn it on

Turn on all four modules:

```yaml
modules:
  knative-serving: {enabled: true}
  cluster-local-gateway: {enabled: true}
  kserve: {enabled: true}
  kserve-ui: {enabled: true}
```

If you leave out a dependency, the render fails and names it:

```
module kserve depends on knative-serving, which is disabled
```

## Dependencies

- `kserve` needs `knative-serving`, `cluster-local-gateway` and `cert-manager-kubeflow`. The default deployment mode is Serverless, which runs models as Knative Services.
- `kserve-ui` needs `kserve` and `dashboard`.

`cert-manager-kubeflow` and `dashboard` are on by default. See [knative.md](knative.md) for what the Knative modules need.

## Model endpoints return 403 at first

Profile namespaces deny traffic by default, and KServe makes no AuthorizationPolicy. So a request to a new InferenceService gets 403 until you add a policy in your namespace.

This example allows requests to one InferenceService, `my-model`. It follows the shape of upstream's test (`tests/kserve_test.sh`). Not yet verified end to end.

```yaml
apiVersion: security.istio.io/v1beta1
kind: AuthorizationPolicy
metadata:
  name: allow-my-model
  namespace: kubeflow-user-example-com
spec:
  action: ALLOW
  rules:
  - {}
  selector:
    matchLabels:
      serving.kserve.io/inferenceservice: my-model
```

What this allows depends on the gateway:
- **`kubeflow-gateway`** (requests from outside the cluster) checks the JWT. A request without a valid token gets 403 or a login redirect.
- **`cluster-local-gateway`** (requests from inside the cluster) runs upstream's `base` by default and does **not** check the JWT. Once you add this policy, any in-cluster caller can reach the model through the local gateway without a token. To close this, see [Require a JWT at the local gateway](#require-a-jwt-at-the-local-gateway).

## Require a JWT at the local gateway

Turn on upstream's `m2m-auth` overlay for `cluster-local-gateway` (#172):

```yaml
auth:
  clusterLocalGateway:
    requireJwt: true
```

In-cluster callers through `cluster-local-gateway` must then send `Authorization: Bearer <service-account token>`, for example from `kubectl -n <namespace> create token <service-account>`. A request without a valid token gets 403. Upstream leaves the health and metrics paths open on every host: `/healthz`, `/ready`, `/wait-for-drain`, `/metrics`, `/stats/prometheus`, `*/healthz` and `*/ready`.

Limits:
- **Any valid token passes.** Upstream's overlay checks that the token is valid, not which namespace it comes from. A service-account token from any namespace passes the gateway. Access between namespaces is still decided by the AuthorizationPolicies in each profile namespace.
- **Off by default.** Turning it on breaks in-cluster callers that send no token, for example a KServe transformer or an InferenceGraph that calls a predictor through the local gateway. Not tested.
- **Kind.** Upstream's overlay accepts Kind's service-account issuers. It fetches the keys from `cluster-jwks-proxy`, which the `oauth2-proxy` module installs on `platform: kind`. Keep that module on.
- **Other platforms.** On `platform: generic`, set `auth.serviceAccountIssuers` to your cluster's issuer ([Profiles](../configuration/profiles.md)). Keelson then replaces upstream's two Kind issuers with yours, in one headed patch. Not yet verified end to end.

## URLs

- Path-based, through `kubeflow-gateway`: `/serving/<namespace>/<name>/v1/models/<name>:predict`. KServe binds this route to its `ingressDomain`.
  - Without `domain`, that is upstream's `example.com`, so the request needs `Host: example.com`. A request with the gateway's address as Host gets 404 from the dashboard.
  - With `domain`, `ingressDomain` is your domain (#164), for example `https://kubeflow.example.com/serving/<namespace>/<name>/v1/models/<name>:predict`. `urlScheme` is `https` when `tls.issuer` is not `none`.
  - Not yet verified end to end; the smoke test does not exercise it ([#263](https://github.com/abhishekpcnair/keelson/issues/263)).
- Host-based, Serverless mode: `<name>.<namespace>.<domain>` (Knative's `config-domain`). Standard mode uses `<name>-<namespace>.<domain>` (from source; not yet verified end to end). Without `domain`, both use upstream's `example.com`.
- With `domain` set, `kubeflow-gateway` serves only `domain`. It does not serve the host-based names of either mode, Serverless or Standard. So Serverless InferenceServices are likely not Ready until the gateway problem in the [follow-up recorded on #164](https://github.com/abhishekpcnair/keelson/issues/164#issuecomment-7337014147) is fixed (likely, from source; not yet verified on a cluster).

## Deployment modes

The default mode is Serverless (Knative). Standard mode (a plain Deployment, no Knative) works per InferenceService with the annotation `serving.kserve.io/deploymentMode: Standard`. Standard mode is not yet verified end to end, and not covered by the smoke test.

## First install

On the first sync, the 15 ClusterServingRuntimes can fail the KServe validating webhook if the webhook configuration is applied before the controller is ready. The webhook works only once the controller is running and its certificate is issued. ArgoCD's retry then applies them, so the `kserve` Application can show a failed sync for a few minutes before it turns Synced. Upstream's own install script applies twice for the same reason. Which case happens is not yet verified end to end.

Three KServe CRDs are close to 1 MB. They need server-side apply, which Keelson always uses.

With a plain `helm install`, the KServe controller can start before Knative's CRDs exist, because Applications are not ordered by wave outside root-app mode. KServe checks for the Knative Service CRD once, at start, and keeps the answer until it restarts (#265). Until then, every Serverless InferenceService stays `Unknown`, gets no Knative Service, and has a `ServerlessModeRejected` event. ArgoCD's sync retries don't repair it. The controller log has the line `won't watch serving.knative.dev/v1/Service`. Restart the controller:

```sh
kubectl -n kserve rollout restart deployment/kserve-controller-manager
```

A root Application should avoid this, because the sync waves order it. A root Application without the `Application` health check ([ArgoCD setup](../argocd.md)) may hit it too. The smoke test checks for this line and restarts the controller after a `helm` install. CI has run the check, but no run has found the line yet, so the restart is not yet verified end to end.

## Under Flux

Both modules also run with `gitops.engine: flux`, from v0.6.2 ([Flux setup](../flux.md)). You turn them on in the same way.

- **First install.** Flux applies the CRDs first, then the controllers and the 15 ClusterServingRuntimes, and the webhook configurations last. So the runtimes do not meet their own webhook. In one early run, the check found no Warning event of `kserve` that names the webhook after the install.
- **Drift.** Flux ignores the same `/rules` of `kubeflow-kserve-admin`, through `spec.ignore`.
- **`auth.clusterLocalGateway.requireJwt`** and `domain` render the same patches as under ArgoCD.
- **One limit that ArgoCD does not have:** while `kserve-controller-manager` is down, Flux can't finish a change to the `kserve` module. [KServe controller down](../flux.md#kserve-controller-down) has the one command that gets you out.
- **What a run has shown.** One early run on Kind, without and with the JWT check: all 18 Kustomizations Ready, and the smoke test below passed. With the JWT check, upstream's tests 1 to 7 passed. The controller-down case and its command ran as [the Flux page](../flux.md#kserve-controller-down) prints them.
- The start-order problem above (`won't watch serving.knative.dev/v1/Service`) should not happen: `kserve` waits for `knative-serving` to be Ready. No run has looked for the line under Flux.

## ART explainer tag

Upstream's default ART explainer image is `kserve/art-explainer:latest`. `latest` moves, so Keelson pins the default tag to `v0.21.0`, the KServe version in this release (#223). One headed patch on `ConfigMap/inferenceservice-config` does this.

An InferenceService can still choose its own tag:

```yaml
spec:
  explainer:
    art:
      type: SquareAttack
      runtimeVersion: v0.21.0
```

KServe writes the default into each InferenceService when you create it. So an InferenceService made before the upgrade keeps `latest`. Set `runtimeVersion` on it to move it. Not yet verified end to end.

## Drift

The `kserve` module ignores `/rules` on one ClusterRole, `kubeflow-kserve-admin`. It is an aggregated role, and the RBAC controller fills in its rules. No KServe webhook or CRD conversion ships a `caBundle` (cert-manager fills them in), so nothing else is ignored.

## Limits

- **Shared CRDs.** The build includes four CRDs that are not KServe's own: `inferencepools` (in `inference.networking.k8s.io` and `inference.networking.x-k8s.io`), and `inferenceobjectives` and `inferencemodelrewrites` in `llm-d.ai`. Don't install another Gateway API Inference Extension or llm-d next to KServe.
- **Not offered:** setup for the kernel cache and the local model cache.
- **Kernel-cache agent image.** Upstream installs the kernel-cache DaemonSet, but its node affinity matches no node, so it runs no pods. Its image, `kserve/kserve-kernelcachenode-agent:v0.21.0`, is not published, so the release SBOM does not cover it (#179). Don't label a node `serving.kserve.io/kernelcache-agent=disabled`: the pod would fail to pull its image.
- **Image list.** The release image list and SBOMs cover the modules turned on in `hack/release-values.yaml` (#165).
- Turning a module off leaves its resources running. See [README.md](README.md#turning-a-module-off-leaves-its-resources-running).

## Smoke test

`tests/e2e/kserve.sh` (`make e2e MODULES=kserve`, or `MODULES=kserve-jwt` with the JWT check on) covers both modules:
1. Waits for the KServe Deployments, the models web app, the Knative Deployments and `cluster-local-gateway`.
2. Checks that all 15 ClusterServingRuntimes exist. This shows that the sync retry applied them.
3. Checks that the KServe controller log has no `won't watch serving.knative.dev/v1/Service` line (see [First install](#first-install)). After a `helm` install it prints a `::warning`, restarts the controller once and checks again. After a root-app install the line is a failure.
4. Makes sure the test profile `kubeflow-user-example-com` has a `default-editor` ServiceAccount. Then a server-side dry run of an InferenceService with an ART explainer checks that KServe's default tag is the controller's tag (#223). It creates no pod and pulls no image, so it does not run the ART explainer.
5. Runs upstream's `tests/kserve_test.sh` unchanged, with pinned Python packages. It needs `localhost:8080`, a free `localhost:8081`, and egress to Google Cloud Storage, Docker Hub, `gcr.io` and `ghcr.io`.

Upstream tests 1 to 4 must pass: a prediction through the KServe SDK, host-based routing with and without a token, the models web app API, and the Knative token check at `kubeflow-gateway`. Upstream accepts 404 or 503 for the host-based request with a token. The wrapper then repeats that request for up to 60 seconds, and fails without a 200 and a prediction (#265). In [run 51613488035](https://github.com/abhishekpcnair/keelson/actions/runs/51613488035) the 404 became a prediction after 2 seconds: the route was late, not missing. A route that stays down has only been tested with stubs. Test 2a (path-based) with a token accepts 404, and Keelson gets 404 there, so path-based routing is not shown to work (#263). The `ok` line prints the 2a code.

Upstream's test 5 expects 403 from `cluster-local-gateway` without a token. It reaches a Gateway port with no routes, so on `base` it gets 404 with and without a token and checks nothing about auth. The wrapper accepts exactly that failure and prints a `note` line. The upstream script stops there, so tests 6 (namespace isolation) and 7 (Standard mode) do not run, and the `kserve` row does not cover cluster-local auth (#262). The `kserve-jwt` row turns on [the JWT check](#require-a-jwt-at-the-local-gateway). It accepts no failure: upstream's tests 1 to 7 must pass (#172). There, every request with no token to `cluster-local-gateway` gets 403, so the JWT check is in force. A request with a token still gets 404, because that port has no routes (#262). So test 6 passes on "not 200" and does not show namespace isolation. Any other failure fails the test.

Upstream's policy poll can stop on a 404 before the policy is in force, and test 2b then gets 403. On exactly that signature the wrapper deletes the fixtures and runs upstream's script once more. It prints a `::warning`, and the `ok` line says `attempt 2 of 2`. A second race fails. Any failure of upstream's script that the wrapper does not accept prints a `kserve InferenceService diagnostics (#265)` group to the job log: the controller check per pod, the controller log lines about `isvc-sklearn` or a missing CRD, and the events, InferenceServices, Knative Services, Revisions and pods in the test profile, plus the `knative-serving` pods. The wrapper deletes the test fixtures on every exit.
