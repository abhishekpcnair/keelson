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
| A module's resources, except CRDs | you turn the module off, or delete its Application as is | you delete its Application with the finalizer (below) |
| CRDs (`CustomResourceDefinition`s) | always: ArgoCD never deletes a CRD when it deletes an Application | you delete them (Steps, step 5) |
| `Profile`s | you remove a profile from values (`Prune=false`) | you delete the `Profile` (Steps, step 3) |
| A profile namespace and its PVCs | the `Profile` exists | the `Profile` is deleted |
| PVCs of a module (Pipelines, Katib, MLflow) | the module's Application is deleted as is | the module's Application is deleted with the finalizer |
| PVC `metadata-postgres` of the Model Registry (`Delete=false`, [#170](modules/hub.md#changing-or-removing-the-profile)) | `model-registry` is deleted, with or without the finalizer | you delete it, or the `Profile` is deleted |
| Namespaces that ArgoCD created (`CreateNamespace=true`) | always | you delete them (Steps, step 6) |

`Prune=false` only stops a prune during a sync. `Delete=false` is the ArgoCD option that keeps a resource when
its Application is deleted. From v0.5, `Prune=false` also covers the CRDs, PVCs and Namespaces of kustomize modules
([What ArgoCD never prunes](argocd.md#what-argocd-never-prunes)). Keelson sets `Delete=false` only on the
Model Registry PVC `metadata-postgres` (#170), so the steps below still delete the other module PVCs.

ArgoCD skips CRDs on purpose: deleting a CRD also deletes every custom resource of that kind, in every
namespace. In ArgoCD v3.6.2, `shouldBeDeleted` in `controller/appcontroller.go` returns false for a CRD.

## Safe order

- **Profiles and their data first.** Delete the per-profile modules (`mlflow-<profile>`, `model-registry`), the
  MLflow routes (`keelson-mlflow`) and `keelson-profiles`, then the `Profile`s. Deleting a `Profile` deletes its
  namespace, with its workspaces, PVCs and runs. The controllers of those resources (workspaces, Pipelines,
  KServe, Katib) and the profile controller (in `dashboard`) still run, so they can clean up.
- **Then add-ons, then core**, in reverse sync-wave order, highest wave first: `kserve-ui` (45), `katib`,
  `kserve`, `trainer`, `spark-operator`, `model-catalog` (40), `knative-serving` (30), `cluster-local-gateway` (29),
  `workspace-kinds` (25), `pipelines` and `workspaces` (20), `dashboard` (0), and so on down to `cert-manager`
  (-100). Controllers and webhooks of a lower wave go after the modules that use them.
- **CRDs last, by hand.** ArgoCD never deletes CRDs when it deletes an Application. You delete them after all
  modules are gone.

## Steps

### 1. Stop the root Application from re-creating Applications

With a root Application, delete it **without** cascade, so the module Applications stay for now.
First check that it has no finalizer:

```sh
kubectl -n argocd get applications.argoproj.io keelson -o jsonpath='{.metadata.finalizers}'
```

If this prints a finalizer, remove it, or ArgoCD deletes the module Applications without their resources:

```sh
kubectl -n argocd patch applications.argoproj.io keelson --type json \
  -p '[{"op":"remove","path":"/metadata/finalizers"}]'
```

Then delete it:

```sh
kubectl -n argocd delete applications.argoproj.io keelson
```

If Git or a parent Application manages your root Application, remove it there too, or it comes back.

With plain Helm, skip this step. Helm does not re-create Applications.

### 2. Save the lists of namespaces and CRDs

ArgoCD does not delete the namespaces it created or the CRDs it installed. Save their names for steps 5 and 6.
The namespaces:

```sh
kubectl -n argocd get appproject keelson -o jsonpath='{range .spec.destinations[*]}{.namespace}{"\n"}{end}' \
  | grep -v -x -E 'kube-system|default|argocd|\*' | sort -u > keelson-namespaces.txt
cat keelson-namespaces.txt
```

The CRDs that your modules installed, from the Applications' status:

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson \
  -o jsonpath='{range .items[*].status.resources[?(@.kind=="CustomResourceDefinition")]}{.name}{"\n"}{end}' \
  | sort -u > keelson-crds.txt
cat keelson-crds.txt
```

### 3. Delete profiles and their data

This function deletes one Application with its resources. It adds the finalizer, so ArgoCD deletes the
resources first, and waits:

```sh
delete_app() {
  kubectl -n argocd get applications.argoproj.io "$1" >/dev/null 2>&1 || return 0
  kubectl -n argocd patch applications.argoproj.io "$1" --type merge \
    -p '{"metadata":{"finalizers":["resources-finalizer.argocd.argoproj.io"]}}'
  kubectl -n argocd delete applications.argoproj.io "$1" --timeout=15m
}
```

Delete the per-profile modules and `keelson-profiles`. Then delete the `Profile`s, and wait until they are gone.
This deletes **every** `Profile` on the cluster, not only those in your values. For example, it also deletes
profiles that users created through dashboard self-registration, with their namespaces. List them first:

```sh
kubectl get profiles.kubeflow.org
```

Then:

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

If an Application does not go away, read why: `kubectl -n argocd get applications.argoproj.io <name> -o yaml`.

### 5. Delete the CRDs

Deleting a CRD deletes every custom resource of that kind, in every namespace. Read `keelson-crds.txt` from
step 2 first. Remove a line when another tool on the cluster still uses that CRD. For example, keep the
cert-manager CRDs (`*.cert-manager.io`) when anything else on the cluster uses cert-manager. Keep the Istio
CRDs (`*.istio.io`) when another mesh install uses them.

Then delete the rest:

```sh
xargs -r kubectl delete crd --ignore-not-found < keelson-crds.txt
```

If a CRD does not go away, a custom resource of that kind still has a finalizer, and its controller is gone.
List them with `kubectl get <crd-name> -A`, and remove the finalizer from each.

### 6. Delete what is left

Delete the AppProject, or with plain Helm, the release:

```sh
kubectl -n argocd delete appproject keelson      # root Application
helm uninstall keelson                           # plain Helm: use the namespace you installed into
```

Delete the webhook configurations whose webhooks call a service in one of those namespaces.
They are cluster-wide, so they outlive their namespace and would block or slow API calls
(cert-manager, Istio, the Pipelines cache, PodDefaults, Workspaces):

```sh
kubectl get mutatingwebhookconfigurations,validatingwebhookconfigurations -o json \
  | jq -r --rawfile ns keelson-namespaces.txt '
      ($ns | split("\n") | map(select(length > 0))) as $list
      | .items[]
      | select([.webhooks[]?.clientConfig.service.namespace // empty] | any(. as $n | $list | index($n)))
      | "\(.kind | ascii_downcase)/\(.metadata.name)"' \
  | xargs -r kubectl delete --ignore-not-found
```

Delete the namespaces from step 2 that still exist. **Never delete `kube-system`, `default` or `argocd`.**
For example:

```sh
kubectl delete namespace auth oauth2-proxy cert-manager istio-system kubeflow kubeflow-system \
  kubeflow-workspaces --ignore-not-found
```

Add `knative-serving` and `kserve` if you turned those modules on.

### 7. Remove the health checks (optional)

The `Application` health check applies to every app-of-apps on this ArgoCD ([ArgoCD setup](argocd.md)).
Remove both checks when no other app needs them:

```sh
kubectl -n argocd patch configmap argocd-cm --type json \
  -p '[{"op":"remove","path":"/data/resource.customizations.health.argoproj.io_Application"}]'
kubectl -n argocd patch configmap argocd-cm --type json \
  -p '[{"op":"remove","path":"/data/resource.customizations.health.kubeflow.org_Workspace"}]'
```

An error that the path does not exist means that check is already gone.

## Check that nothing is left

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
xargs -r kubectl get crd --ignore-not-found < keelson-crds.txt
kubectl get crd -o name | grep -E '\.(kubeflow\.org|istio\.io|cert-manager\.io|knative\.dev|kserve\.io)$|jobset\.x-k8s\.io'
kubectl get mutatingwebhookconfigurations,validatingwebhookconfigurations
kubectl get pv
```

The first two commands print nothing. The `grep` prints only the CRDs you chose to keep in step 5. A PV with
the `Retain` reclaim policy stays after its PVC is gone; delete it when you no longer need the data.
