# Katib

The `katib` module installs upstream Katib v0.19.0 for hyperparameter tuning. It uses
`applications/katib/upstream/installs/katib-with-kubeflow` from `kubeflow/manifests` at the pinned tag.
It is off by default: add-on modules are opt-in (Advisor decision #73 item 9).

## What it installs

Everything goes into the `kubeflow` namespace, at sync wave `40`:

- `katib-controller`, `katib-db-manager` and `katib-ui` (images `ghcr.io/kubeflow/katib/*:v0.19.0`)
- `katib-mysql`: a bundled MySQL server (`mysql:8.0`) with a 10Gi PVC
- the CRDs `experiments`, `suggestions` and `trials` (`kubeflow.org`)
- the `katib.kubeflow.org` admission webhooks, with a cert-manager certificate
- the UI route `/katib/` on `kubeflow-gateway`
- the ClusterRoles `kubeflow-katib-admin`, `-edit` and `-view`

All images are upstream's. Keelson adds no patch.

## Turn it on

```yaml
modules:
  katib:
    enabled: true
```

Katib needs the `dashboard` module, which makes the profile namespaces. Rendering fails without it:

```
module katib depends on dashboard, which is disabled
```

## Bundled MySQL is not for production

Upstream's install runs one MySQL pod with one PVC. Two things in it are upstream's choice, not Keelson's:

- `Secret/katib-mysql-secrets` holds a literal root password (`test`).
- The image tag `mysql:8.0` moves to each new 8.0 patch release.

`database.mode: external` does not move Katib. It changes only Pipelines. Katib keeps its bundled
MySQL in every mode.

## The pod webhook

The webhook `mutator.pod.katib.kubeflow.org` adds the metrics collector to trial pods. It matches every
namespace with the label `katib.kubeflow.org/metrics-collector-injection: enabled`. The dashboard module
puts that label on every profile namespace. The webhook sets no `failurePolicy`, so Kubernetes uses
`Fail`.

So while `katib` is on and `katib-controller` is down, Kubernetes rejects every new pod in every profile
namespace, not only Katib's. Check `katib-controller` first when pods in a profile won't start.

## Trial kinds

A trial runs a Kubernetes resource. A batch `Job` works with no other module. `TrainJob` needs the
`trainer` module (planned for v0.2). `TFJob`, `PyTorchJob`, `MPIJob` and `XGBoostJob` need the Training
Operator, which Keelson does not ship.

## UI and access

The UI is at `/katib/`, behind the same login as the dashboard. The dashboard menu links to it.
The UI checks what the user may do in each profile. `kubeflow-katib-edit` and `-view` aggregate into
`kubeflow-edit` and `kubeflow-view`, so profile owners and contributors can use Katib in their profile.

`kubeflow-katib-admin` is an aggregated ClusterRole: Kubernetes fills its `rules`. The module ignores
`/rules` on that one role, so the Application stays `Synced`. The webhook `caBundle` needs no
`ignoreDifferences` entry: upstream leaves the field out, cert-manager fills it, and ArgoCD does not
compare fields the manifest leaves out.

## Turn it off

Set `enabled: false`. ArgoCD deletes the `katib` Application, but Katib keeps running: Keelson
Applications have no deletion finalizer (see [Turning a module off](README.md#turning-a-module-off-leaves-its-resources-running)).

To remove Katib, delete its resources yourself. **Deleting the CRDs deletes every Experiment, Suggestion
and Trial in every profile.** Deleting the `katib-mysql` PVC deletes the history. Delete the
`katib.kubeflow.org` webhook configurations too, or new pods in profile namespaces are rejected.

## Smoke test

`tests/e2e/katib.sh` runs with `make e2e MODULES=katib`. It checks:

1. The four Katib Deployments are Available, and the test profile has the metrics-collector label.
2. Upstream's own `tests/katib_test.sh` passes, unchanged: Experiment `grid` runs two batch `Job` trials
   to `Succeeded`.
3. The profile's `default-editor` ServiceAccount may list Experiments.
4. A ServiceAccount from a namespace that is not a profile gets `Forbidden`. Steps 3 and 4
   impersonate the ServiceAccount (`--as`). A `--token` would not work on Kind: its kubeconfig signs
   in with a client certificate, which the API server uses first.
5. The `katib-ui` VirtualService routes `/katib/` on `kubeflow/kubeflow-gateway`, and the UI answers
   `200` on `/katib/` over a port-forward. Through the gateway, `/katib/` without a login reaches
   oauth2-proxy.
6. After a forced sync, all three `katib.kubeflow.org` webhooks still have a `caBundle`, and the
   Application is `Synced` and `Healthy`.

This passes on Kind in both install modes ([verification ledger](../verification.md)). The commands are in [tests/e2e/README.md](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/README.md#katib-moduleskatib).
