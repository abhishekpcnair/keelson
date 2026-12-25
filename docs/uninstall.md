# Uninstall Keelson

This page removes Keelson and everything it installed, including user data.

The ArgoCD procedure is **not yet verified end to end**, and has no automated test. Under Flux, a CI check runs
`helm uninstall` ([Under Flux](#under-flux)). Deleting the workloads and data afterwards is not tested on either engine.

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

## Under Flux

This section is for `gitops.engine: flux` (experimental). The commands use `flux-system`. Change it if you set
`gitops.flux.namespace`. The rules come from [ADR 0012](adr/0012-flux-engine.md#3-data-loss), point 3.
A check with the real chart runs them on Kind ([#395](https://github.com/abhishekpcnair/keelson/issues/395)). It compares
the UIDs of workloads, data and every object that a Keelson Kustomization applied. In these runs nothing was lost or replaced, with one exception:

| Install | What the check showed |
|---|---|
| Core ([run](https://github.com/abhishekpcnair/keelson/actions/runs/51679408899)) | All 437 tracked objects stay after `helm uninstall`: workloads, PVCs, CRDs, namespaces |
| With profiles ([run](https://github.com/abhishekpcnair/keelson/actions/runs/51679408899)) | The same for 445 objects, `Profile`s included. The 9 access objects go. After a suspend first, they stay |
| Self-signed TLS ([run](https://github.com/abhishekpcnair/keelson/actions/runs/51679408899)) | The same for 440 objects. The `Certificate` and its Secret stay, also when you only turn TLS off |

The exception is the generated ConfigMap `oauth2-proxy-parameters-<hash>` in the namespace `oauth2-proxy`. Its name ends in a hash of its
content. When `tls.issuer` changes, the content changes, so Flux makes a ConfigMap with a new name and deletes the old one. It holds
settings from your values, not data. The check names it and allows it once for each TLS change.

Not tested: `flux uninstall`, the data inside a PVC (the check compares the PVC's UID only), and the `ClusterIssuer` of
`tls.issuer: letsencrypt`.

`helm uninstall keelson` removes Keelson's Flux objects. It does not stop Kubeflow:

| What | After `helm uninstall keelson` |
|---|---|
| Workloads, PVCs and other data, CRDs, namespaces | stay |
| `Profile`s, with their namespaces | stay |
| TLS objects of `keelson-tls` (`Certificate`, `ClusterIssuer`, the Secret) | stay |
| Contributor, viewer and group bindings and policies from `profiles[]` | **deleted**. ArgoCD leaves these |

So contributors, viewers and groups lose access. To let them keep it, suspend first.

### Keep access: suspend first

Flux does not uninstall a suspended HelmRelease when you delete it. Run both commands:

```sh
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson -o name \
  | xargs -r -n1 kubectl -n flux-system patch --type merge -p '{"spec":{"suspend":true}}'
kubectl -n flux-system get helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson \
  -o custom-columns=NAME:.metadata.name,SUSPEND:.spec.suspend
```

Continue only when every row shows `true`. If a row shows `<none>` or `false`, run the block again.
If a Kustomization of yours applies these HelmReleases from Git, it undoes the patch. Suspend that Kustomization first.
If a HelmRelease named `keelson` installs Keelson ([Install from Git with a HelmRelease](flux.md#install-from-git-with-a-helmrelease)),
**do not suspend that one**: it does not undo the patch *(read in source, not run)*, and a suspended HelmRelease `keelson` is deleted without any uninstall.

Don't use `flux suspend helmrelease --all`. It also suspends HelmReleases of other teams in that namespace.
`kubectl patch` has no label selector, so the first command patches the releases one by one.

Then uninstall. Use the namespace you installed into:

```sh
helm -n flux-system uninstall keelson
```

If a HelmRelease named `keelson` installs Keelson, don't run `helm uninstall`: the HelmRelease would install Keelson again.
Remove that HelmRelease instead. If a Kustomization of yours applies it from Git, remove it from Git first; if that Kustomization does not prune, then also delete it with `kubectl`.
If you applied it by hand, delete it with `kubectl`. That runs the same uninstall.
A cluster run has shown it without the suspend first: workloads and data stayed, and the access objects were deleted.
With the suspend first it is not run. [Remove Keelson](flux.md#remove-keelson-with-a-helmrelease) has the table of cases.

### Helm release Secrets that stay

After a suspended uninstall, Helm's release Secrets stay in the Flux namespace. If you install Keelson again, Flux
picks them up and continues from them. In the check, no object was replaced. If you will not install Keelson again, delete them:

```sh
kubectl -n flux-system get secret -l 'owner=helm,name in (keelson-profiles,keelson-profiles-access,keelson-tls)'
kubectl -n flux-system delete secret -l 'owner=helm,name in (keelson-profiles,keelson-profiles-access,keelson-tls)'
```

This deletes only Helm's records. The bindings stay.

### `flux uninstall`

`flux uninstall` leaves everything running, access included. It removes the Flux controllers first, so nothing is
left that could uninstall a release. It then deletes the Flux CRDs and the Flux namespace. This is from the Flux source; **it has not been run**.
Remove the Keelson release **before** you run it. If you installed Keelson into the Flux namespace, its release
record goes with that namespace.

### Delete the workloads and data too

The [safe order](#safe-order) is the same for both engines. The commands under [Steps](#steps) are for ArgoCD:
they read Applications and the AppProject, and Flux has neither. Under Flux, run `helm uninstall` first, so that
Flux does not put objects back. If a HelmRelease named `keelson` installs Keelson, [remove that HelmRelease](flux.md#remove-keelson-with-a-helmrelease) instead of `helm uninstall`. Then delete the objects yourself, in the safe order. The controllers still run, so they can clean up.

Each object of a kustomize module has a label with the name of its Kustomization. For example, list the CRDs by module:

```sh
kubectl get crd -l kustomize.toolkit.fluxcd.io/namespace=flux-system -L kustomize.toolkit.fluxcd.io/name
```

This also lists CRDs of your own Kustomizations in that namespace. Don't delete those.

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

These commands are for ArgoCD. With Flux, read [Under Flux](#under-flux) first.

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
