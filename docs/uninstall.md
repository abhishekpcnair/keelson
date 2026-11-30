# Uninstall Keelson

This page removes Keelson and everything it installed, including user data.

This procedure is **not yet verified end to end**. There is no automated uninstall test yet.

> **Warning:** an uninstall deletes every profile namespace, with its workspaces, PVCs and pipeline runs. It
> also deletes the bundled Pipelines database and object store. Back up what you need first.

## What ArgoCD keeps and what it deletes

Keelson's Applications have no `resources-finalizer.argocd.argoproj.io`. So, by default, deleting a Keelson
Application deletes **only the Application**. Everything it deployed keeps running
([Modules](modules/README.md#turning-a-module-off-leaves-its-resources-running)).

| What | Kept when | Deleted when |
|---|---|---|
| A module's resources | you turn the module off, or delete its Application as is | you delete its Application with the finalizer (below) |
| `Profile`s | you remove a profile from values (`Prune=false`) | you delete the `Profile` (step 3) |
| A profile namespace and its PVCs | the `Profile` exists | the `Profile` is deleted |
| PVCs of a module (Pipelines, Katib, MLflow, Model Registry) | the module's Application is deleted as is | the module's Application is deleted with the finalizer |
| Namespaces that ArgoCD created (`CreateNamespace=true`) | always | you delete them |

`Prune=false` only stops a prune during a sync. Keelson does not set `Delete=false`, the ArgoCD option that
keeps a resource when its Application is deleted.

## Safe order

1. **Profiles and their data first.** Delete the per-profile modules (`mlflow-<profile>`, `model-registry`), the
   MLflow routes (`keelson-mlflow`) and `keelson-profiles`, then the `Profile`s. Deleting a `Profile` deletes its
   namespace, with its workspaces, PVCs and runs. The controllers of those resources (workspaces, Pipelines,
   KServe, Katib) and the profile controller (in `dashboard`) still run, so they can clean up.
2. **Then add-ons, then core**, in reverse sync-wave order, highest wave first: `kserve-ui` (45), `katib`,
   `kserve`, `trainer`, `model-catalog` (40), `knative-serving` (30), `cluster-local-gateway` (29),
   `workspace-kinds` (25), `pipelines` and `workspaces` (20), `dashboard` (0), and so on down to `cert-manager`
   (-100).
3. **CRDs go last within each module.** Each module's CRDs are in its Application, so ArgoCD deletes them with
   it. By then, step 1 has deleted the custom resources in profile namespaces. Controllers and webhooks of a
   lower wave go after the modules that use them.

## Steps

### 1. Stop the root Application from re-creating Applications

With a root Application, delete it **without** cascade, so the module Applications stay for now.
First check that it has no finalizer:

```sh
kubectl -n argocd get application keelson -o jsonpath='{.metadata.finalizers}'
```

If this prints a finalizer, remove it, or ArgoCD deletes the module Applications without their resources:

```sh
kubectl -n argocd patch application keelson --type json \
  -p '[{"op":"remove","path":"/metadata/finalizers"}]'
```

Then delete it:

```sh
kubectl -n argocd delete application keelson
```

If Git or a parent Application manages your root Application, remove it there too, or it comes back.

With plain Helm, skip this step. Helm does not re-create Applications.

### 2. Save the list of namespaces

ArgoCD does not delete the namespaces it created. Save their names for step 5:

```sh
kubectl -n argocd get appproject keelson -o jsonpath='{.spec.destinations[*].namespace}'; echo
```

### 3. Delete profiles and their data

This function deletes one Application with its resources. It adds the finalizer, so ArgoCD deletes the
resources first, and waits:

```sh
delete_app() {
  kubectl -n argocd get application "$1" >/dev/null 2>&1 || return 0
  kubectl -n argocd patch application "$1" --type merge \
    -p '{"metadata":{"finalizers":["resources-finalizer.argocd.argoproj.io"]}}'
  kubectl -n argocd delete application "$1" --timeout=15m
}
```

Delete the per-profile modules and `keelson-profiles`, then the `Profile`s, and wait until they are gone:

```sh
for app in $(kubectl -n argocd get applications.argoproj.io -l keelson.io/module=mlflow -o name | cut -d/ -f2) \
           keelson-mlflow model-registry keelson-profiles; do
  delete_app "$app"
done
kubectl delete profiles.kubeflow.org --all --timeout=15m
kubectl get profiles.kubeflow.org
```

The last command prints no profiles. Your profile namespaces are gone too (`kubectl get namespaces`).

### 4. Delete the other modules

In the same shell, delete the rest, highest wave first:

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
  -o jsonpath='{range .items[*]}{.metadata.annotations.argocd\.argoproj\.io/sync-wave}{" "}{.metadata.name}{"\n"}{end}' \
  | sort -k1,1 -rn \
  | while read -r wave app; do
      echo "deleting $app (wave $wave)"
      delete_app "$app" || break
    done
```

If an Application does not go away, read why: `kubectl -n argocd get application <name> -o yaml`.

### 5. Delete what is left

Delete the AppProject, or with plain Helm, the release:

```sh
kubectl -n argocd delete appproject keelson      # root Application
helm uninstall keelson                           # plain Helm: use the namespace you installed into
```

Delete the namespaces from step 2 that still exist. **Never delete `kube-system`, `default` or `argocd`.**
For example:

```sh
kubectl delete namespace auth oauth2-proxy cert-manager istio-system kubeflow kubeflow-system \
  kubeflow-workspaces --ignore-not-found
```

Add `knative-serving` and `kserve` if you turned those modules on.

### 6. Remove the health checks (optional)

The `Application` health check applies to every app-of-apps on this ArgoCD ([ArgoCD setup](argocd.md)).
Remove both checks when no other app needs them:

```sh
kubectl -n argocd patch configmap argocd-cm --type json -p '[
  {"op":"remove","path":"/data/resource.customizations.health.argoproj.io_Application"},
  {"op":"remove","path":"/data/resource.customizations.health.kubeflow.org_Workspace"}]'
```

## Check that nothing is left

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
kubectl get crd | grep -E 'kubeflow.org|istio.io|cert-manager.io|knative.dev|kserve.io|x-k8s.io'
kubectl get mutatingwebhookconfigurations,validatingwebhookconfigurations
kubectl get pv
```

The first command prints nothing. The `grep` may still show CRDs that another tool on the cluster owns, for
example cert-manager or JobSet from your own install. A PV with the `Retain` reclaim policy stays after its
PVC is gone; delete it when you no longer need the data.
