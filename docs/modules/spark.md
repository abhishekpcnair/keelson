# Spark Operator

The `spark-operator` module installs upstream Kubeflow Spark Operator 2.5.2. It runs Apache Spark
jobs, described as `SparkApplication` objects, in profile namespaces. It uses
`applications/spark/spark-operator/overlays/kubeflow` from `kubeflow/manifests` at the pinned tag.
It is off by default: add-on modules are opt-in ([ADR 0008](../adr/0008-add-on-modules-are-opt-in.md)).

The module is `experimental`. Its e2e test (`make e2e MODULES=spark`) passed on Kind in both install modes
([verification ledger](../verification.md)).

## What it installs

It syncs at wave `40`. Namespaced objects go into `kubeflow`.

- the Deployments `spark-operator-controller` and `spark-operator-webhook` (image
  `ghcr.io/kubeflow/spark-operator/controller:2.5.2`), both without an Istio sidecar
- the CRDs `sparkapplications`, `scheduledsparkapplications` and `sparkconnects` (`sparkoperator.k8s.io`)
- the admission webhooks `spark-operator-webhook`
- the ClusterRoles `kubeflow-spark-admin`, `-edit` and `-view`, which add Spark rights to the
  `kubeflow-admin`, `-edit` and `-view` roles

It does not install a UI, a dashboard menu entry, a Spark History Server or any Spark image. All
images are upstream's. Keelson adds no patch.

## Turn it on

```yaml
modules:
  spark-operator:
    enabled: true
```

It needs two modules that are on by default:

- `kubeflow-namespace`: the `kubeflow` namespace and the NetworkPolicy `spark-operator-webhook`,
  which lets the API server reach the webhook on port 9443. Without that policy every
  SparkApplication create fails. Don't replace it with a stricter one.
- `kubeflow-roles`: the roles that the `kubeflow-spark-*` roles add to.

Without one of them, the render fails with an error like this one:

```
module spark-operator depends on kubeflow-roles, which is disabled
```

The error names the first enabled module that needs the missing one, which may not be `spark-operator`.

## Run a job

The operator watches every namespace, so it works in every profile with no setting. Upstream's
example [`sparkapplication_example.yaml`](https://github.com/kubeflow/manifests/blob/26.10.0/applications/spark/sparkapplication_example.yaml)
computes Pi. Its driver runs as the profile's `default-editor` ServiceAccount:

```sh
kubectl -n <profile> apply -f sparkapplication_example.yaml
kubectl -n <profile> get sparkapplication spark-pi-python
kubectl -n <profile> logs spark-pi-python-driver
```

Users with the `edit` or `admin` role in a profile can create SparkApplications there.

## Known limits

- Images are pinned by tag, not by digest, as for every module at this upstream tag.
- The example uses `spark:3.5.2` from Docker Hub, which has pull rate limits.
- If this module ever blocks an upstream bump for more than a week, it is removed, not repaired.

## Webhook certificates

The webhook pod makes its own certificate, keeps it in the Secret `spark-operator-webhook-certs`,
and writes the CA into the webhook configurations. cert-manager is not used.

## Turning it off

See [Turning a module off leaves its resources running](README.md#turning-a-module-off-leaves-its-resources-running).
For Spark, that includes both Deployments, the webhooks, the CRDs and every SparkApplication. The
Secret `spark-operator-webhook-certs` and the two leader-election Leases in `kubeflow` are not
tracked by ArgoCD, so they stay too.
