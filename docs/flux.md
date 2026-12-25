# Flux setup for Keelson

Keelson installs Kubeflow, the machine-learning platform for Kubernetes. It is one Helm chart.
The chart does not hold the Kubeflow manifests. It renders GitOps objects that point at the official
Kubeflow manifests, at a pinned release. With `gitops.engine: flux`, those are Flux objects. You need no ArgoCD.

> **Status: experimental.** Flux support comes with Keelson v0.6.0. Older charts reject the `gitops` key.
> It is tested on Kind only, with Flux 2.10.2 on Kubernetes 1.37. ArgoCD is still the default engine.
> [What is proven](#what-is-proven) lists what a cluster run has shown and what it has not.

> **Warning: choose the engine at install time.** Never change `gitops.engine` on a running install.
> There is no supported move from ArgoCD to Flux, or back.
> `helm install` and `helm upgrade` with engine `flux` fail when they find Keelson's ArgoCD Applications. Don't rely on that alone:
>
> - A root ArgoCD Application has no guard. ArgoCD renders the chart without reading the cluster. Setting `gitops.engine: flux`
>   there makes ArgoCD prune every Keelson Application, while Flux takes over the same workloads.
> - The guard reads the Applications of every namespace. On a cluster that has ArgoCD, whoever runs Helm must be allowed to list
>   `applications.argoproj.io` in all namespaces. Without that right, Helm stops with a `forbidden` error.
> - Nothing stops a change from Flux to ArgoCD.

## Before you start

| You need | Detail |
|---|---|
| Flux | 2.10. Tested with 2.10.2. Other minors are not supported while this is experimental |
| Controllers | `source-controller`, `kustomize-controller` and `helm-controller`, in the namespace `flux-system`. Keelson installs none of them |
| Kubernetes | Tested on 1.37, the version that upstream Kubeflow tests |
| Tools | `kubectl`, `helm` v4 and the `flux` CLI |
| Network | The controllers read `github.com` and `ghcr.io` |
| Room | Kubeflow is large. Plan for about 16 GB of RAM ([Quickstart](quickstart-kind.md#before-you-start)) |

This page uses the namespace `flux-system`. If your controllers run in another namespace, set `gitops.flux.namespace` to it.
Then put your namespace in place of `flux-system` in every command below. Every `flux` command needs `-n <namespace>`:
without it the CLI reads `flux-system`. Another namespace is not yet verified end to end.

Check Flux first. No line may start with a cross (`✗`), and the last line must be `all checks passed`.
Lines that start with `►` are normal:

```sh
flux check -n flux-system
```

No cluster yet? This makes a Kind cluster with Flux 2.10.2 and without ArgoCD:

```sh
git clone https://github.com/abhishekpcnair/keelson.git && cd keelson
KEELSON_ENGINE=flux make kind-up
kubectl config use-context kind-keelson
```

## Recommended: check dependencies more often

Keelson's modules wait for each other. Flux looks again every 30 seconds by default, so each step can add a wait.
Set `--requeue-dependency=5s` on kustomize-controller. The flag applies to every Kustomization in the cluster, not only Keelson's.

To try it on a test cluster:

```sh
kubectl -n flux-system patch deployment kustomize-controller --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--requeue-dependency=5s"}]'
kubectl -n flux-system rollout status deployment/kustomize-controller
```

If you installed Flux with `flux bootstrap`, put the same patch in `flux-system/kustomization.yaml` in your repository.
Otherwise Flux undoes it:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - gotk-components.yaml
  - gotk-sync.yaml
patches:
  - target:
      kind: Deployment
      name: kustomize-controller
    patch: |
      - op: add
        path: /spec/template/spec/containers/0/args/-
        value: --requeue-dependency=5s
```

How much it helps, on Kind in CI. These are single runs, not a benchmark:

| Install | With `5s` | With the default `30s` |
|---|---|---|
| The chart, core modules | 239 s (one run) | 285, 301 and 309 s |
| A trial before the chart had Flux support, core modules and a profile | 271 and 276 s | 428 and 458 s |

## Install

1. Write `values.yaml`. This one is for Kind:

    ```yaml
    platform: kind
    gitops:
      engine: flux
    ```

    On another cluster, leave out `platform: kind`. Then set your domain and login:
    [Domain and TLS](configuration/domain-and-tls.md), [Authentication](configuration/authentication.md). Flux on such a cluster is not yet verified end to end.

2. Install the chart into the namespace of the Flux controllers:

    ```sh
    helm install keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.6.0 \
      --namespace flux-system -f values.yaml
    ```

    To check the chart's signature first, see [Check the chart signature](verification.md#check-the-chart-signature-under-flux).

3. Wait. `helm install` returns at once, and Flux does the work after that:

    ```sh
    kubectl -n flux-system wait kustomizations.kustomize.toolkit.fluxcd.io \
      -l app.kubernetes.io/part-of=keelson --for=condition=Ready --timeout=20m
    ```

    To watch it instead, run `flux get kustomizations -n flux-system --watch`. `dependency ... is not ready` is normal during an install.

4. Open the dashboard:

    ```sh
    kubectl port-forward -n istio-system svc/istio-ingressgateway 8080:80
    ```

    Go to `http://localhost:8080`. On Kind, log in as `user@example.com` with password `12341234`.
    This login is public. Never use it on a shared cluster.

## Add a user

A Kubeflow profile is a namespace that one user owns. Add it to `values.yaml`:

```yaml
platform: kind
profiles:
  - name: kubeflow-user-example-com
    owner: user@example.com
    contributors: [bob@example.com]
gitops:
  engine: flux
```

Then upgrade the release. If a HelmRelease named `keelson` installs Keelson, don't run this command: [change `spec.values`](#change-values) instead.

```sh
helm upgrade keelson oci://ghcr.io/abhishekpcnair/charts/keelson --version 0.6.0 \
  --namespace flux-system -f values.yaml
kubectl -n flux-system wait helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson --for=condition=Ready --timeout=10m
```

`keelson-profiles-access` can show `InstallFailed` or `UpgradeFailed` at first: it waits for the new namespace. Flux tries again every 30 seconds.
On a fresh install that already has profiles, both releases do this for a few minutes, until the dashboard module is ready.
[Profiles](configuration/profiles.md) has every setting.

## What Keelson renders

| Object | How many | Example name |
|---|---|---|
| `GitRepository` | One for the pinned Kubeflow release | `keelson-upstream-26-10-0` |
| `Kustomization` | One for each module | `dashboard` |
| `OCIRepository` | One for the pinned Keelson chart, only with profiles or Keelson's own TLS certificate | `keelson-chart-0-6-0` |
| `HelmRelease` | Two for profiles, one for the TLS certificate | `keelson-profiles`, `keelson-profiles-access`, `keelson-tls` |

All of them have the label `app.kubernetes.io/part-of: keelson`. For example, this is part of the `oauth2-proxy` module:

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: oauth2-proxy
  namespace: flux-system
spec:
  sourceRef:
    kind: GitRepository
    name: keelson-upstream-26-10-0
  path: ./common/oauth2-proxy/overlays/m2m-dex-and-kind
  prune: true
  deletionPolicy: Orphan
  wait: true
  dependsOn:
    - name: istio
```

- `dependsOn` and `wait: true` give the order: a module starts when the modules it needs are healthy.
- `deletionPolicy: Orphan` protects your workloads: when a module's Kustomization goes, its workloads and data stay.
- `dependsOn` can't link a HelmRelease to a Kustomization. Keelson's HelmReleases retry every 30 seconds until what they need exists.

To see the objects without a cluster, run `helm template` with the same arguments as `helm install`.

## Which modules work

| Works under Flux | Modules |
|---|---|
| Yes, on by default | `cert-manager`, `cert-manager-kubeflow`, `istio-crds`, `istio-namespace`, `istio`, `dex`, `oauth2-proxy`, `kubeflow-namespace`, `kubeflow-roles`, `kubeflow-istio-resources`, `dashboard`, `pipelines`, `workspaces`, `workspace-kinds` |
| Yes, when you set `profiles`, or `tls.issuer` to `selfsigned` or `letsencrypt` | `keelson-profiles`, `keelson-tls` |
| Not yet | `mlflow`, `keelson-mlflow`, `cluster-local-gateway`, `knative-serving`, `kserve`, `kserve-ui`, `katib`, `trainer`, `spark-operator`, `model-catalog`, `model-registry` |

A module that does not work yet fails the render, so nothing is half installed. For example:

```text
modules.katib.enabled: module katib is not ported to gitops.engine: flux yet (ADR 0012 point 14). Turn it off, or use gitops.engine: argocd
```

## Settings that fail under Flux

These settings are for ArgoCD. Under Flux each one fails the render, and the message names it:

- `advanced.modules.<module>.appSpecOverride`
- `argocd.extraSourceRepos`
- `argocd.destinationServer` with a remote cluster. Flux installs into its own cluster only
- `argocd.pruneProtection.crds`, `.pvcs` or `.namespaces` set to `false`. Under Flux this protection is always on

## Private mirror and private registry

Keelson has two Flux sources: the Kubeflow manifests (`GitRepository`) and the Keelson chart (`OCIRepository`).
Each can log in with a Secret that you create. The values hold only the Secret's name, never the login.
This feature is **not yet verified end to end**: no cluster run has used it.

Three rules hold for every Secret here:

- You create it before you install, in the namespace of the Flux controllers (`gitops.flux.namespace`).
- Keelson never creates, copies or prints it.
- Don't put a login in a URL either, as in `https://user:token@git.example.com`. The URL is stored in plain text.

### The Kubeflow manifests from a private Git mirror

```sh
kubectl -n flux-system create secret generic kubeflow-mirror-login \
  --from-literal=username="$GIT_USER" --from-literal=password="$GIT_TOKEN"
```

```yaml
upstream:
  manifestsRepo: https://git.example.com/kubeflow/manifests
gitops:
  engine: flux
  flux:
    upstream:
      secretRef: { name: kubeflow-mirror-login }
```

| URL | Keys in the Secret |
|---|---|
| `https://` | `username` and `password`, or `bearerToken`. For a private CA, also `ca.crt` |
| `ssh://git@host/path` | `identity` (the private key) and `known_hosts` |

With a Secret set, any other URL fails the render: a login must not travel over plain HTTP, and Flux does not take the `git@host:path` form.

### The Keelson chart from a private registry

Flux reads this chart only when you use profiles or Keelson's own TLS certificate.

```sh
kubectl -n flux-system create secret docker-registry chart-registry-login \
  --docker-server=registry.example.com --docker-username="$REGISTRY_USER" --docker-password="$REGISTRY_TOKEN"
# Only when the registry's certificate comes from a private CA:
kubectl -n flux-system create secret generic chart-registry-ca --from-file=ca.crt=./ca.crt
```

```yaml
keelson:
  selfSource:
    repoURL: registry.example.com/charts   # no oci:// in front
    chart: keelson
gitops:
  engine: flux
  flux:
    selfSource:
      secretRef: { name: chart-registry-login }
      certSecretRef: { name: chart-registry-ca }   # leave out for a public CA
```

Your own `helm install` from that registry needs its own login: `helm registry login registry.example.com`.

> **Warning:** `keelson.selfSource.insecure: true` together with a `secretRef` sends the login over plain HTTP. It is for a test registry only.

### Checklist for a mirror

1. **Mirror the tag.** The Git mirror must have the tag in `upstream.manifestsRef`. Keelson pins it by name, so check that both repositories give the same commit:

    ```sh
    git ls-remote https://github.com/kubeflow/manifests refs/tags/26.10.0
    git ls-remote https://git.example.com/kubeflow/manifests refs/tags/26.10.0
    ```

2. **Copy the exact chart version.** The registry must have the same Keelson version that you install.
3. **Keep `github.com` reachable.** The `pipelines` module loads files from `github.com/argoproj/argo-workflows` during its build.
   Flux fetches them itself, without your mirror and without your Secret. Keelson can't redirect them.
4. **Mirror the container images on your nodes.** Keelson never changes an image name. Use the registry mirror settings of your container runtime.
5. **Install Flux from your own source.** The Flux controllers and their images are not part of Keelson.

### When the login fails

Helm can't see a missing or wrong Secret, so `helm install` still succeeds. Flux reports it on the source:

```sh
flux get sources git -n flux-system
flux get sources oci -n flux-system
```

## Remove Keelson

```sh
helm uninstall keelson --namespace flux-system
```

If a HelmRelease named `keelson` installs Keelson, don't run this command: [remove the HelmRelease](#remove-keelson-with-a-helmrelease) instead.

This removes the Flux objects. Kubeflow keeps running, and CRDs, volumes, profiles and their namespaces stay.
**The access that Keelson gave to contributors, viewers and groups is deleted.** ArgoCD leaves that access in place.
To keep it, suspend the HelmReleases first: [the uninstall page](uninstall.md#keep-access-suspend-first) has the commands.

Remove the Keelson release before you run `flux uninstall`.

## Limits

- **No move from ArgoCD.** Install Keelson with Flux on a cluster that does not have Keelson yet.
- **No multi-tenant lockdown.** Pipelines loads a remote base, so `--no-remote-bases=true` on kustomize-controller breaks it. The controllers also need their default rights.
- **Private sources take a Secret name only.** Cloud identity (`provider`, `serviceAccountName`) and a proxy Secret can't be set on the sources.
  `pipelines` needs access to `github.com`, even with a mirror ([checklist](#checklist-for-a-mirror)). A cluster without that access is not tested.
- **Upgrade between releases: run on Kind only, with `helm upgrade`.** From v0.6.0 to a chart with a new version, also with a new upstream tag, and back
  ([what was run](upgrade.md#what-flux-does)). Not run: an upgrade where upstream removes an object. A field that cannot change was run as a rehearsal only.
- **One shape of HelmRelease.** [Install from Git with a HelmRelease](#install-from-git-with-a-helmrelease) has the one shape that is tested. Other settings, another name and another namespace are not.
- **No signature check in the cluster.** Keelson sets no cosign `verify` on its sources. [Check it by hand](verification.md#check-the-chart-signature-under-flux).
- **`make status` reads ArgoCD only.** Use `flux get kustomizations -n flux-system` and `flux get helmreleases -n flux-system`.
- **Weaker order on upgrade.** HelmReleases don't wait for Kustomizations. They retry until it works.
- **One missing profile namespace holds back access changes.** `keelson-profiles-access` can't finish while any profile namespace is missing. Until then, a contributor you removed from another profile keeps access. Fix or remove the broken profile.

## Install from Git with a HelmRelease

> A cluster run has shown the install, a values change, a new chart version, removal and the engine guard, with the chart from an
> in-cluster registry. [What is proven](#what-is-proven) lists this, and what is still open.

With Flux you can keep the Keelson release in Git. Commit an `OCIRepository` and a `HelmRelease`.
helm-controller then installs the chart, and you need no `helm install`:

```yaml
apiVersion: source.toolkit.fluxcd.io/v1
kind: OCIRepository
metadata:
  name: keelson
  namespace: flux-system
spec:
  interval: 60m
  url: oci://ghcr.io/abhishekpcnair/charts/keelson
  ref:
    tag: 0.6.0
  layerSelector:
    mediaType: application/vnd.cncf.helm.chart.content.v1.tar+gzip
    operation: copy
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: keelson
  namespace: flux-system
spec:
  interval: 30m
  chartRef:
    kind: OCIRepository
    name: keelson
  install:
    disableWait: true
    strategy: {name: RetryOnFailure, retryInterval: 1m}
  upgrade:
    disableWait: true
    strategy: {name: RetryOnFailure, retryInterval: 1m}
  values:
    gitops:
      engine: flux
```

Put your settings under `spec.values`. They are the same keys as in `values.yaml`. On Kind, add `platform: kind` there.

### Rules

- **Keep the name and the namespace.** Name the HelmRelease `keelson` and put it in the namespace of the Flux controllers.
  The Helm release is then `keelson` in that namespace, as after `helm install`. Another namespace is not tested.
- **Read with `helm`, change through the HelmRelease.** `helm get`, `helm status` and `helm history` work unchanged.
  Don't run `helm upgrade` or `helm uninstall` on the release: the HelmRelease puts it back at its next reconcile.
  After `helm upgrade` the release goes back to `spec.values`. After `helm uninstall` the HelmRelease installs Keelson again, and the access
  of contributors, viewers and groups was deleted on the way. Change `spec.values` instead, or remove the HelmRelease. *(Read in source, not run.)*
- **Don't name your own source `keelson-chart-...` or `keelson-upstream-...`.** Keelson uses these names.
- **Pin the tag.** Use `ref.tag` with one exact version. A `ref.semver` range would upgrade Kubeflow by itself.
- **Keep `disableWait` and `RetryOnFailure`.** Without them a slow install counts as failed. A remediation (`install.remediation.retries`,
  `upgrade.remediation`) then uninstalls Keelson or rolls it back before the next try. So never set a remediation either.
- **Leave the rest unset.** `driftDetection`, `targetNamespace`, `storageNamespace`, `releaseName`, `serviceAccountName`, `postRenderers`
  and `commonMetadata` are not tested. Don't set `disableSchemaValidation` or `disableOpenAPIValidation`: Keelson relies on both checks.
- **A Kustomization of yours that applies these objects** undoes a plain `kubectl annotate`, `patch` or `edit` on them. To force a reconcile, use the CLI:

```sh
flux reconcile helmrelease keelson -n flux-system
```

### Who owns what

| Object | Owner |
|---|---|
| Your `OCIRepository` and HelmRelease `keelson` | You, or the Kustomization that applies your Git repository |
| The Helm release `keelson` | helm-controller. Its record is a Secret in the namespace of the HelmRelease |
| Keelson's `GitRepository`, Kustomizations, chart source and HelmReleases | The Helm release. helm-controller adds the labels `helm.toolkit.fluxcd.io/name` and `helm.toolkit.fluxcd.io/namespace` |
| Workloads, CRDs and data | Keelson's Kustomizations and HelmReleases, as after `helm install` |

### Wait for Kubeflow

The HelmRelease does not wait for Kubeflow. With `disableWait: true` it is Ready when Keelson's Flux objects are applied.
A `dependsOn` on this HelmRelease does not wait for Kubeflow either. After the first install, run these three commands, in this order:

```sh
kubectl -n flux-system wait helmreleases.helm.toolkit.fluxcd.io keelson --for=condition=Ready --timeout=10m
kubectl -n flux-system wait kustomizations.kustomize.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson --for=condition=Ready --timeout=20m
kubectl -n flux-system wait helmreleases.helm.toolkit.fluxcd.io \
  -l app.kubernetes.io/part-of=keelson --for=condition=Ready --timeout=10m
```

The first one matters: before the HelmRelease is Ready, Keelson's objects may not exist, and `kubectl wait` fails when nothing matches.
Without profiles and without Keelson's own TLS certificate there is no Keelson HelmRelease, so leave out the third command.

After a later change, these commands can pass too early: the objects are still Ready from before. First check that your change has arrived, as the next two sections say.

### Change values

Change `spec.values` in Git. helm-controller upgrades the release, and Flux applies the difference. To see that the change has arrived,
look at the revision of the Helm release. It goes up by one:

```sh
helm -n flux-system history keelson --max 3
```

Then run the wait commands above.

### Upgrade Keelson

Change `ref.tag` of the `OCIRepository` to the new version. Read [Upgrade](upgrade.md) first, as for any upgrade.

A change of the tag alone edits the `OCIRepository`, not the HelmRelease. So the HelmRelease can show Ready for the old chart for a while.
Check that it shows the new chart version before you wait for Kubeflow:

```sh
flux get helmreleases -n flux-system
```

The `REVISION` of `keelson` is the chart version, with a digest that Flux adds, for example `0.6.1+3d4c0b9a440d`.
Keelson's chart source gets a new name with the new version, and the old one is deleted. That is normal.

If one commit changes the tag and adds values that only the new version knows, the first try can fail: Flux reads the two objects separately.
The HelmRelease tries again every minute and settles when it has the new chart. *(Read in source, not run.)*

### Private registry with a HelmRelease

Not yet verified end to end. Two sources read the Keelson chart: your own `OCIRepository` `keelson`, and Keelson's chart source for profiles
and TLS. Each one needs the login. Both are in the same namespace, so one Secret is enough. Make it as in
[Private mirror and private registry](#the-keelson-chart-from-a-private-registry).

Add these lines to your `OCIRepository`:

```yaml
spec:
  url: oci://registry.example.com/charts/keelson
  secretRef: { name: chart-registry-login }
  certSecretRef: { name: chart-registry-ca }   # leave out for a public CA
```

And these to `spec.values` of the HelmRelease, for Keelson's own source:

```yaml
keelson:
  selfSource:
    repoURL: registry.example.com/charts   # no oci:// in front
    chart: keelson
gitops:
  engine: flux
  flux:
    selfSource:
      secretRef: { name: chart-registry-login }
      certSecretRef: { name: chart-registry-ca }   # leave out for a public CA
```

A private Git mirror needs only the values: `upstream.manifestsRepo` and `gitops.flux.upstream.secretRef`.
Don't put a login in `spec.values`. The Secrets stay out of Git, or go in encrypted with a tool of your choice.

### Already installed with `helm install`?

A HelmRelease named `keelson` in the same namespace takes that release over. It uses only `spec.values`: the values of your
`helm install` or `helm upgrade` are dropped, because helm-controller upgrades with reset values.
Profiles that are not in `spec.values` leave the release, and with them the access of their contributors, viewers and groups.
Without `platform: kind`, a Kind cluster gets the generic platform.
So copy your whole `values.yaml` under `spec.values` before you commit the HelmRelease.

This was run from a release whose HelmRelease had been deleted while suspended, not from a real `helm install`: the new HelmRelease
took the release over, no workload or Flux object was replaced, and the release had the values of `spec.values` only.

### Remove Keelson with a HelmRelease

**Removing the HelmRelease `keelson` uninstalls Keelson.** How you remove it depends on who applies it:

- If you applied it by hand, delete it: `kubectl -n flux-system delete helmreleases.helm.toolkit.fluxcd.io keelson`.
- If a Kustomization of yours applies it from Git, remove it from Git first. Otherwise the Kustomization puts it back.
  With `prune: true` the Kustomization then deletes it. Without pruning, also delete it with the command above.

The uninstall is the same as `helm uninstall keelson`: the Flux objects go. Kubeflow keeps running, and CRDs, volumes, profiles and their namespaces stay.
**The access of contributors, viewers and groups is deleted.**

There are two kinds of HelmRelease to tell apart here: the HelmRelease `keelson`, which is yours, and Keelson's own HelmReleases.
Which one you suspend before you remove the HelmRelease `keelson` decides what happens:

| You suspend first | Result of removing the HelmRelease `keelson` |
|---|---|
| Nothing | Keelson is uninstalled. Access is deleted |
| Keelson's own HelmReleases (`keelson-profiles`, `keelson-profiles-access`, `keelson-tls`), with [the commands of the uninstall page](uninstall.md#keep-access-suspend-first) | Keelson is uninstalled. Access stays *(not run through a HelmRelease; run with `helm uninstall`)* |
| The HelmRelease `keelson` itself | **Nothing is uninstalled.** Flux deletes a suspended HelmRelease without an uninstall. Everything stays, and the Helm release `keelson` is yours to manage with the `helm` CLI |

Two notes for a Kustomization of yours that applies the HelmRelease `keelson`. Both are read in the Flux source, *not run*:

- It undoes a `kubectl patch` that suspends the HelmRelease `keelson` at its next reconcile. To detach Keelson, set `spec.suspend: true` in Git first, then remove the HelmRelease.
- The annotation `kustomize.toolkit.fluxcd.io/prune: disabled` on the HelmRelease `keelson` makes the Kustomization skip it when it prunes, and when the Kustomization itself is deleted.
  Removal is then an explicit `kubectl delete`.

## If something is not Ready

```sh
flux get kustomizations -n flux-system
flux get helmreleases -n flux-system
kubectl -n flux-system describe kustomizations.kustomize.toolkit.fluxcd.io dashboard
```

Start with an object whose dependencies are all ready. Read all its conditions, not only `Ready`: while a health check runs, the detail is in `Reconciling` and `Healthy`.
[KSN-004](troubleshooting/codes.md#ksn-004-applications-did-not-become-synced-and-healthy-in-time) has more steps.

## What is proven

"Proven" means a run on a Kind cluster in CI, with Flux 2.10.2 on Kubernetes 1.37.

| Proven | How |
|---|---|
| The commands on this page, from `flux check` to `helm uninstall`, except those in the next table | The published 0.6.0 chart, installed from the registry on a new cluster: install, login, add a user, reconcile, uninstall. Before the release, the rest of the commands ran with the chart from the repository |
| The 14 core modules become healthy, in `dependsOn` order | Several runs. The smoke tests cover login, the dashboard, a pipeline run and a workspace |
| Profiles, contributors and groups | The smoke tests, and the Pod Security, login and group checks |
| A self-signed TLS certificate | The TLS checks |
| `helm uninstall` keeps workloads and data, and deletes a contributor's access | 122 objects (Deployments, StatefulSets, PVCs, CRDs, Profiles, namespaces) kept their identity |
| Turning off a module, a profile, a contributor or TLS deletes no workload or data | The data-safety check, by UID. It turns `pipelines` off and on, and deletes the `dashboard` Kustomization |
| Upgrade from v0.6.0 to a chart with a new version with `helm upgrade`, and back to v0.6.0 | Two runs: every object Ready, and no CRD, PVC, Profile, Workspace, pipeline run, workload, Namespace or access object lost or replaced. The chart under test had the templates of v0.6.0 and came from a test registry |
| The same upgrade with a new upstream tag (`26.10.0-rc1` to `26.10.0`), and back | Two runs. The upstream source was replaced, and six Deployments changed image and kept their UID. Going back restored the images |
| The commands that keep access on uninstall | The same check, with two profiles. All 9 access objects stayed |
| Helm refuses engine `flux` when Keelson's Applications exist, in any namespace | Server-side dry runs of `helm upgrade` and `helm install`, with one test Application outside `argocd.namespace` and a stand-in CRD. No ArgoCD ran there |
| A HelmRelease installs Keelson, with the example of this page | The example, pointed at an in-cluster registry with the chart of the commit. 16 objects Ready, the smoke tests passed, and the Helm release owns every Keelson Flux object |
| With that HelmRelease: a values change and a new `ref.tag` settle, and deleting it keeps workloads and data and deletes access | Two runs on one commit ([first](https://github.com/abhishekpcnair/keelson/actions/runs/51794281647), [second](https://github.com/abhishekpcnair/keelson/actions/runs/51794307078)). Each step compared UIDs: 444 objects kept, 0 lost or replaced. The 2 access objects were gone after the removal |
| With that HelmRelease: the engine guard refuses a change while a Keelson Application exists, and a suspended HelmRelease is deleted without an uninstall and takes the release over again | The same two runs. A stand-in Application and CRD, no ArgoCD. A retry was refused too, and the refused change landed after the stand-in was gone |
| Helm refuses engine `flux` when the Kustomization CRD has no `spec.ignore` | A real `helm upgrade` and `helm install` on a running install, with a copy of the CRD without that field. Nothing changed. No old Flux ran there |

| Not yet verified end to end | |
|---|---|
| `git clone`, `make kind-up` and `kubectl config use-context` as one block | CI runs `make kind-up` with `KEELSON_ENGINE=flux` on its own checkout |
| `flux get kustomizations -n flux-system --watch` | Not run as part of the guide |
| The `flux bootstrap` form of the `--requeue-dependency` patch | Built offline with `kubectl kustomize`. Not run on a bootstrapped cluster |
| Any cluster other than Kind | AKS and others are untested with Flux |
| An upgrade where an object leaves the upstream source or moves to another module | Read in the Flux source only. One try to run it did not get as far as the upgrade |
| A real upstream change of a field that cannot change | Run as a rehearsal only: one Deployment was changed by hand, so it differed from both tags ([what was run](operations/failed-upgrade.md#a-field-that-cannot-change)) |
| The way back from an upgrade that stopped half way | The way back ran from a finished upgrade. In the rehearsal it brought back every module but the stuck one. An interrupted `helm upgrade` was not run |
| A login to a private chart registry, with or without a private CA | Rendered and checked offline only |
| A private Git repository | Rendered and checked offline only |
| An upgrade to another Keelson version with private sources, and a HelmRelease `keelson` that reads a private registry | Not run |
| `flux uninstall` | Read in the Flux source only |
| A HelmRelease that pulls the published chart from `ghcr.io` | The run used an in-cluster registry and the chart of the commit |
| A HelmRelease that takes over a real `helm install` | Run from a detached release only |
| A Kustomization of yours around the HelmRelease, a real `flux bootstrap` repository, the prune annotation | Read in the Flux source only |
| The HelmRelease in another namespace, or with `serviceAccountName` | Not run. With `serviceAccountName` the account must read the Kustomization CRD and list `applications.argoproj.io` in all namespaces where that kind is served |
| The old-Flux guard through a HelmRelease | It uses the same `lookup` as the engine guard, which was run |
| An upgrade from v0.6.0 through a HelmRelease, and keeping access by suspending Keelson's HelmReleases before the HelmRelease `keelson` is deleted | Not run |
| A CRD, PVC or Namespace that leaves the upstream source | Protected by a patch. No run has removed one from the source |
| The data inside a PVC after an uninstall | The check compares the PVC's identity, not its content |
| `tls.issuer: letsencrypt`, and `viewers` in a profile | Not run on a cluster with Flux |

The [verification ledger](verification.md#kind-v06-scope-flux) links each run. The design and its reasons are in [ADR 0012](adr/0012-flux-engine.md).
