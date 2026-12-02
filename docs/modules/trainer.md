# Trainer

The `trainer` module installs upstream Kubeflow Trainer v2.4.0 for distributed training jobs. It
uses `applications/trainer/overlays` from `kubeflow/manifests` at the pinned tag. It is off by
default: add-on modules are opt-in ([ADR 0008](../adr/0008-add-on-modules-are-opt-in.md)).

The smoke test passes on Kind in both install modes ([verification ledger](../verification.md)).

## What it installs

It syncs at wave `40`. Namespaced objects go into `kubeflow-system`. The CRDs, runtimes,
ClusterRoles and webhook configurations are cluster-wide.

- `kubeflow-trainer-controller-manager` (image `ghcr.io/kubeflow/trainer/trainer-controller-manager:v2.4.0`)
- `jobset-controller-manager`: the bundled JobSet v0.13.0 controller (image `registry.k8s.io/jobset/jobset:v0.13.0`)
- the CRDs `trainjobs`, `trainingruntimes`, `clustertrainingruntimes` and `optimizationjobs`
  (`trainer.kubeflow.org`), and `jobsets` (`jobset.x-k8s.io`)
- 8 ClusterTrainingRuntimes, such as `torch-distributed`
- the Trainer and JobSet admission webhooks
- the ClusterRoles `kubeflow-trainer-admin`, `-edit`, `-view` and `-view-cluster-runtimes`, among others

All images are upstream's. Keelson adds no patch.

## Turn it on

```yaml
modules:
  trainer:
    enabled: true
```

Trainer needs the `kubeflow-namespace` module, which makes `kubeflow-system`, and the `istio`
module (see [Needs Istio](#needs-istio)). Both are on by default. Rendering fails without
`kubeflow-namespace`, with an error like this one:

```
module dashboard depends on kubeflow-namespace, which is disabled
```

The error names the first enabled module that needs `kubeflow-namespace`, which is often not
`trainer`.

## Needs Istio

The Trainer webhook needs the Istio sidecar on clusters that enforce NetworkPolicy.

The `kubeflow-namespace` module ships two policies in `kubeflow-system`. One allows traffic from
the same namespace only. The other, `trainer-webhook`, opens port 9443 only for pods labelled
`service.istio.io/canonical-name: trainer`. Only the Istio sidecar injector sets that label. So
without the sidecar, the API server cannot reach the Trainer webhook, and every TrainJob create
is rejected. JobSet is not affected.

With the `istio` module off, the chart does not render. It fails with an error like this one:

```
module trainer depends on istio, which is disabled
```

As above, the error may name another module that needs `istio`, such as `dashboard`.

The sidecar can still be missing in two cases. The trainer pod started before `kubeflow-system` had
its `istio-injection` label, or before `istiod` was ready. A pod that starts then never gets a
sidecar. Both can happen with `helm install`, because Applications are not ordered by wave outside
root-app mode. `dependsOn` does not fix these cases.

In either case, restart the controller so it gets a sidecar:

```sh
kubectl -n kubeflow-system rollout restart deployment/kubeflow-trainer-controller-manager
```

Not yet verified end to end.

## Who can run TrainJobs

Users run TrainJobs in their profile namespace. Profile namespaces come from the `dashboard`
module. The `kubeflow-edit` role comes from the `kubeflow-roles` module, and it includes
`kubeflow-trainer-edit`. Both modules are on by default. Every signed-in user can read the
ClusterTrainingRuntimes.

To run a TrainJob with the Kubeflow SDK from a Workspace, see [Client tools in a Workspace](../guides/client-tools.md).

## The cluster must reach GitHub

Upstream's overlay downloads the JobSet release manifest from GitHub at a pinned tag. The ArgoCD
repo-server must reach `github.com` to build the overlay. GitHub redirects release downloads to
its release-asset host, so an egress allow-list needs GitHub's release download hosts too.

## JobSet is bundled

The module installs its own JobSet controller and CRD. Don't turn it on in a cluster that
already runs JobSet. Keelson has no switch for this yet.

## Runtime images are large

A TrainJob pulls its runtime image on the node where it runs. The image of `torch-distributed`,
`pytorch/pytorch:2.15.0-cuda13.4-cudnn9-runtime`, is several GB. The first TrainJob on a node can
take minutes to start.

## Webhook certificates

The two controllers make their own webhook certificates and write the CA into the webhook
configurations. cert-manager is not used. Upstream's install script restarts
`jobset-controller-manager` once after install. If creating a TrainJob fails right after install
with a webhook TLS error, do the same:

```sh
kubectl -n kubeflow-system rollout restart deployment/jobset-controller-manager
```

## Turning it off

See [Turning a module off leaves its resources running](README.md#turning-a-module-off-leaves-its-resources-running).
For Trainer, that includes both controllers, the webhooks, the CRDs and every TrainJob.
