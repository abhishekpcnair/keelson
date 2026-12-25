# Error codes

Some Keelson scripts print an error code when they stop. A code looks like this:

```text
error: KSN-001: inotify limits are too low (instances=128, watches=524288): ... (docs: docs/troubleshooting/codes.md#ksn-001)
```

Find the code on this page. Each code has a cause, a way to check it, and a fix.

Today these scripts print codes: `make kind-up`, the wait in `make e2e` (`tests/e2e/run.sh`), `make status` and `tests/e2e/prune_protection.sh`.
Smoke tests do not print codes. Their messages name the check that failed.

A code never changes its meaning. Codes are never reused or renumbered. A code that is no longer printed stays on this page, marked retired.

The codes in `make kind-up`, `make e2e` and `make status` are not yet verified end to end: no real failure has printed one yet.

## Check an install: make status

`make status` lists the Keelson Applications on your current kube context, by sync wave.
It shows sync status, health and the phase of the last sync. For each known problem it prints a code.
It also lists Deployments whose pods run without the Istio sidecar, in namespaces labelled `istio-injection=enabled` (KSN-010).
A namespace without that label is not checked. Upstream sets it on `kubeflow`, `kubeflow-system` and `knative-serving`; it is not verified for profile namespaces.
The check reads pods in all namespaces, so it needs cluster-wide `list pods`.
It only reads from the cluster, so it is safe on any cluster with ArgoCD, not only Kind.

```text
$ make status
Keelson Applications in namespace argocd (context kind-keelson)
WAVE  NAME              SYNC       HEALTH       OPERATION  NOTE
-100  cert-manager      Synced     Healthy      Succeeded  ok
 -80  istio             Synced     Progressing  Running    in progress
  20  workspaces        Synced     Degraded     Succeeded  problem, see below

Problems:
  KSN-008: workspaces: Degraded: Deployment/workspaces-controller (kubeflow-workspaces): Deployment "workspaces-controller" exceeded its progress deadline (docs: docs/troubleshooting/codes.md#ksn-008)
  KSN-010: kubeflow/ml-pipeline-ui: running pods have no istio-proxy sidecar; restart: kubectl -n kubeflow rollout restart deployment/ml-pipeline-ui (docs: docs/troubleshooting/codes.md#ksn-010)

3 Applications: 1 Synced and Healthy, 1 in progress, 1 with a problem.
Istio sidecars in 3 namespaces: 1 Deployment without one.
```

If ArgoCD runs in another namespace, set it: `ARGOCD_NS=gitops make status`.
If `make status` cannot read namespaces or pods (for example, your user may not list pods), it prints `pods not checked: <reason>` and the exit code depends on the Applications only.
For scripts, run `hack/status.sh` directly. It exits `0` when all are `Synced` and `Healthy`, `1` on a problem, and `2` when some are still in progress.
On exit `1` or `2`, make adds its own line, such as `make: *** [Makefile:<line>: status] Error 2`. That line is not a crash.
`make status` reports what it sees at that moment. During an install, a short `Degraded` or `OutOfSync` is normal, so exit `1` can be transient; run it again after a few minutes.

`make verify` fails when a script prints a code that is not on this page, or when this page lists a code that no script prints.
To add a code, see [Add a code](#add-a-code).

## KSN-001: inotify limits are too low

Printed by `make kind-up` on Linux. Seen in [#182](https://github.com/abhishekpcnair/keelson/issues/182), on WSL.

**Cause.** The kernel's inotify limits are below the values upstream Kubeflow asks for.
With lower limits, `istio-cni-node` crash-loops on Kind ("too many open files"), and the install never gets Healthy.

**Check.**

```sh
sysctl fs.inotify.max_user_instances fs.inotify.max_user_watches
```

You need at least `2280` instances and `1255360` watches.

**Fix.** Raise both limits, then rerun `make kind-up`:

```sh
sudo sysctl fs.inotify.max_user_instances=2280
sudo sysctl fs.inotify.max_user_watches=1255360
```

To keep them after a restart, put the same two settings in `/etc/sysctl.d/99-keelson.conf`.
On WSL, run the commands inside the WSL distribution.
`KIND_UP_ALLOW_LOW_INOTIFY=1 make kind-up` creates the cluster anyway, but expect the install to time out (KSN-004).

## KSN-002: a workload did not become ready during kind-up

Printed by `make kind-up` in two places: when an ArgoCD image pull runs out of tries before the install, and when a rollout times out.
Seen in [#145](https://github.com/abhishekpcnair/keelson/issues/145): `argocd-redis` did not start in CI. Its diagnostics found the cause, a registry rate limit. [#228](https://github.com/abhishekpcnair/keelson/issues/228) and [#250](https://github.com/abhishekpcnair/keelson/issues/250) fixed it.

**Cause.** Two causes:

- kind-up could not pull an ArgoCD image after its retries.
  GitHub runners get `429 Too Many Requests` or `Data limit exceeded` from `public.ecr.aws`.
  That registry serves `argocd-redis`'s image, the pinned upstream redis image. Keelson does not change it.
- An ArgoCD or metrics-server workload did not finish its rollout in time.
  Usual reasons: a slow or failed image pull, or too little memory or CPU for Docker.

**Check.** First see which message follows the code.

- After a pull failure (`could not pull`), read the `crictl pull` error printed just above it.
  Look for `429` or `Data limit exceeded`. In CI, search the kind-up step log. Nothing is saved for this case.
- After a rollout timeout, `make kind-up` prints `describe` for the workload and its pods, and the recent events, just above the code.
  It also saves them in `.cache/e2e/diagnostics/kind-up/`. Look for `ErrImagePull`, `ImagePullBackOff`, `FailedScheduling` or `OOMKilled`.

```sh
kubectl --context kind-keelson -n argocd get pods
kubectl --context kind-keelson -n kube-system get pods -l k8s-app=metrics-server
```

If you set `CLUSTER_NAME`, use `kind-$CLUSTER_NAME` in place of `kind-keelson`.

**Fix.** Rerun `make kind-up`. It is safe to rerun, and a slow image pull often passes the second time.
For a rate limit, wait a few minutes, then rerun. To retry more times, with longer waits in between, run `PREPULL_TRIES=7 make kind-up`.
If the error is `Data limit exceeded`, more tries do not help. Wait longer, or run from another network.
If the events show too little memory or CPU, give Docker more (about 16 GB of RAM for a full install).
If a pull keeps failing, check that Docker can reach the image registry named in the events.

## KSN-003: a pinned download failed

Printed by `make kind-up`. Seen in a similar GitHub download in CI ([#208](https://github.com/abhishekpcnair/keelson/issues/208)).

**Cause.** `make kind-up` downloads two pinned files: ArgoCD's `install.yaml` (from `raw.githubusercontent.com`) and metrics-server's `components.yaml` (from `github.com`).
The download failed. Usually this is a network problem, a proxy, or a short GitHub outage.

**Check.** Read the curl error just above the code. Then try the same host:

```sh
curl -fsSI https://raw.githubusercontent.com/ >/dev/null && echo reachable
```

**Fix.** Rerun `make kind-up`. If you are behind a proxy, set `HTTPS_PROXY` for the shell that runs it.
A different error, a sha256 mismatch, has no code: it means the pinned file changed, and the message says what to do.

## KSN-004: Applications did not become Synced and Healthy in time

Printed by `make e2e` (`tests/e2e/run.sh`). Seen in [#182](https://github.com/abhishekpcnair/keelson/issues/182): after 30 minutes, `istio` was still Progressing and `pipelines` and `workspaces` were Degraded.

**Cause.** At least one of Keelson's delivery objects was not ready before `E2E_TIMEOUT` (default `30m`).
Under ArgoCD these are Applications, and ready means `Synced` and `Healthy`. Under Flux they are Kustomizations and HelmReleases, and ready means the `Ready` condition is `True` for the current generation.
The message lists each object that is not ready, with its status. The script still calls all of them Applications.
Common reasons: low inotify limits (KSN-001), too little memory for Docker, or a slow first image pull.

**Check.** The script saves diagnostics in `.cache/e2e/diagnostics/`. Start with `pods-not-running.txt`, and with `applications.txt` (ArgoCD) or `flux-objects.txt` (Flux). Then, for ArgoCD:

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
kubectl get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded
```

For Flux:

```sh
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson
kubectl get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded
```

For an Application that is not ready, the ArgoCD UI, or `kubectl -n argocd describe applications.argoproj.io <name>`, shows which resource is not Healthy.
`make status` shows the same list, with a code for each Application that has a known problem. It reads ArgoCD only.
For a Flux object, read the `Ready` condition's message: `kubectl -n flux-system describe kustomizations.kustomize.toolkit.fluxcd.io <name>`.
It names the dependency that is not ready. While a health check runs, read the `Reconciling` and `Healthy` conditions instead: they say that health checks are running.
The resource is named once the check has failed: at the timeout (the Kustomization's `spec.timeout`, 5 minutes by default in Keelson), or earlier when a resource has failed.
Until then, `pods-not-running.txt` shows what the Kustomization waits for.

**Fix.** Fix the cause the diagnostics show, then rerun `make e2e`. It reinstalls in place.
If the install was only slow (pods still pulling images), rerun with a longer wait, for example `E2E_TIMEOUT=45m make e2e MODULES=core`.

## KSN-005: no Keelson Applications found

Printed by `make status`. Not yet seen in a report.

**Cause.** No Application labelled `app.kubernetes.io/part-of=keelson` is in the ArgoCD namespace on the current kube context.
Usual reasons: the kube context points at another cluster, ArgoCD runs in a namespace other than `argocd`, or Keelson is not installed yet.
With a root Application, the children appear a few seconds after the root syncs.
`make status` reads ArgoCD only. An install with `gitops.engine: flux` has no Applications, so it always gets this code.

**Check.**

```sh
kubectl config current-context
kubectl get applications.argoproj.io -A -l app.kubernetes.io/part-of=keelson
```

For a Flux install, list its Kustomizations and HelmReleases:

```sh
kubectl get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -A -l app.kubernetes.io/part-of=keelson
```

**Fix.** Switch to the right context with `kubectl config use-context <name>`.
If the second command lists Applications in another namespace, run `ARGOCD_NS=<namespace> make status`.
If the Flux command lists objects, the install is there: `make status` cannot show a Flux install yet, so read that list.
If both list none, install Keelson ([quickstart](../quickstart-kind.md) or [ArgoCD setup](../argocd.md)).

## KSN-006: ArgoCD reports an error for an Application

Printed by `make status`. Not yet seen in a report.

**Cause.** The Application has an error condition, such as `ComparisonError` or `InvalidSpecError`.
ArgoCD could not fetch or render the source, or the Application spec is invalid.
A `SyncError` that follows a failed sync is reported as [KSN-007](#ksn-007-the-last-sync-of-an-application-failed), not here.
Usual reasons: the repo server cannot reach `github.com` or the chart registry (a proxy or a short outage), a pinned path or chart version does not exist, or the Application's project does not allow its destination.

**Check.** The message after the code is the condition. To see all of them:

```sh
kubectl -n argocd get applications.argoproj.io <name> -o jsonpath='{range .status.conditions[*]}{.type}: {.message}{"\n"}{end}'
```

**Fix.** For a network error, check that ArgoCD's repo server can reach the host in the message, then wait for the next refresh (about 3 minutes) or press Refresh in the ArgoCD UI.
For a path or version that does not exist, check the values you changed against [the values reference](../reference/values.md).
For a project error, check that the `keelson` AppProject exists and was not changed by hand.

## KSN-007: the last sync of an Application failed

Printed by `make status`. Not yet seen in a report.

**Cause.** The last sync operation ended `Failed` or `Error`, and the Application is not `Synced` and `Healthy`. ArgoCD applied the manifests, and the cluster refused at least one object.
The phase reads `Failed` only after the automatic retries ran out: Keelson sets 10 retries, about 30 minutes in all. While ArgoCD retries, the phase reads `Running` and `make status` shows the Application as in progress.
Usual reasons: an admission webhook that is not ready yet (Istio, cert-manager, the profile controller), a missing CRD, or an object changed by hand that ArgoCD cannot update.

**Check.** The message after the code is the sync result. The full result names each object:

```sh
kubectl -n argocd get applications.argoproj.io <name> -o jsonpath='{.status.operationState.message}'
kubectl -n argocd get applications.argoproj.io <name> -o jsonpath='{range .status.operationState.syncResult.resources[?(@.status!="Synced")]}{.kind}/{.name}: {.message}{"\n"}{end}'
```

**Fix.** Fix the cause first: wait until the earlier wave is `Healthy` for a webhook or CRD, or fix the object the message names.
Then start a sync yourself. ArgoCD does not sync the same revision again on its own after a failed sync; it adds a `SyncError` condition "Failed last sync attempt to ..." instead (ArgoCD v3.6.2).
Press Sync in the ArgoCD UI, or run:

```sh
argocd app sync <name>
```

A new revision, such as an upgrade, starts a new automatic sync. Not yet verified end to end.

## KSN-008: an Application is Degraded

Printed by `make status`. Seen in [#182](https://github.com/abhishekpcnair/keelson/issues/182): `pipelines` and `workspaces` stayed Degraded on WSL with low inotify limits.

**Cause.** At least one resource of the Application is `Degraded`: usually a Deployment that did not become ready, or a Pod that crash-loops.
The message after the code names up to three Degraded resources.

**Check.** Look at the pods in the namespace the message names:

```sh
kubectl -n <namespace> get pods
kubectl -n <namespace> describe deployment <name>
kubectl get events -A --field-selector type=Warning --sort-by=.lastTimestamp | tail -20
```

Look for `ImagePullBackOff`, `CrashLoopBackOff`, `OOMKilled` or `FailedScheduling`.

**Fix.** Fix the cause the events show. On Kind, check the inotify limits first (KSN-001) and give Docker more memory.
`istio` can be `Degraded` for a short time while it starts; run `make status` again after a few minutes.

## KSN-009: an Application is not in sync

Printed by `make status`. Seen in the [dashboard](../modules/dashboard.md) and [workspaces](../modules/workspaces.md) modules before they ignored the aggregated ClusterRoles, and in [the upgrade guide](../upgrade.md) after a profile is removed.

**Cause.** The Application is `OutOfSync` (or its sync status is `Unknown`, or its health is `Missing`), and no sync is running.
Something in the cluster differs from what Keelson renders: a field that a controller fills at runtime, an object changed by hand, or an object that ArgoCD may not prune.
The message after the code names up to three resources that are out of sync.

**Check.** Show the difference:

```sh
kubectl -n argocd get applications.argoproj.io <name> -o jsonpath='{range .status.resources[?(@.status=="OutOfSync")]}{.kind}/{.name}{"\n"}{end}'
```

The ArgoCD UI shows the diff for each resource (App Diff).

**Fix.** If someone changed the object by hand, sync the Application from the ArgoCD UI to restore it.
`keelson-profiles` stays `OutOfSync` after you remove a profile from your values. This is expected: see [Remove a profile](../configuration/profiles.md#remove-a-profile).
If a controller keeps changing a field, open an issue with the diff: the module may need to ignore that field.

## KSN-010: pods run without the Istio sidecar

Printed by `make status`. Seen in [#143](https://github.com/abhishekpcnair/keelson/issues/143): pods in `kubeflow` started without the sidecar.

**Cause.** The pods of a Deployment run without an `istio-proxy` container, in a namespace labelled `istio-injection=enabled`.
The pod started before the Istio injection webhook (`istiod`) was ready, or before its namespace had the label.
Istio adds the sidecar only when a pod is created, so the pod never gets one.
Upstream's DestinationRules use Istio mTLS, so the gateway gets a `503` from such a pod, with `TLS_error WRONG_VERSION_NUMBER`.
Pods that opt out with `sidecar.istio.io/inject: "false"` are not reported; upstream opts out a few on purpose.
Namespaces without the `istio-injection=enabled` label are not checked. The label is not verified for profile namespaces.

**Check.** List the containers of the pods in the namespace the message names:

```sh
kubectl -n <namespace> get pods -o custom-columns='NAME:.metadata.name,CONTAINERS:.spec.containers[*].name,INIT:.spec.initContainers[*].name'
kubectl -n istio-system get pods -l app=istiod
```

**Fix.** Wait until `istiod` is ready. Then restart the Deployment, so its new pods get the sidecar:

```sh
kubectl -n <namespace> rollout restart deployment/<name>
```

`make status` only reads; it never runs this command for you.

## KSN-011: a CRD or PVC has no Prune=false live

Printed by `tests/e2e/prune_protection.sh` (#166), step 1. Not yet seen in a real run.

**Cause.** A CRD or PVC that a Keelson Application tracks has no `Prune=false` in `argocd.argoproj.io/sync-options` on the live object. ArgoCD would prune it. Common reasons: `argocd.pruneProtection` is off, the module file's `keep` list misses the kind, or the Application has not synced since the upgrade to v0.5.

**Check.**

```sh
kubectl get crd viewers.kubeflow.org -o jsonpath='{.metadata.annotations}'
kubectl -n argocd get applications.argoproj.io pipelines -o jsonpath='{.status.sync.status}'
```

**Fix.** Turn `argocd.pruneProtection` on, let the Application sync, then rerun the script. If the kind is missing from `keep`, `make kustomize-check` names the module.

## KSN-012: ArgoCD pruned a kept object, or did not report it

Printed by `tests/e2e/prune_protection.sh` (#166), steps 2 and 4. Seen in the first two CI runs of PR #329: an earlier version of the test expected `ignored (no prune)` for the CRD `viewers.kubeflow.org`, but ArgoCD never tracks a CRD, so it reported none (#334). The test now only checks that the CRD still exists.

**Cause.** After a CRD or PVC with `Prune=false` left the `pipelines` source, ArgoCD deleted it. Or, for the PVC, its sync result did not say `ignored (no prune)`, or the Application did not mark it `requiresPruning`. The CRD gets no such check: ArgoCD never puts its tracking annotation on a CRD, so a CRD that leaves the source is no longer the Application's. In step 4, `pipelines` did not get back to Synced and Healthy after the rollback.

**Check.** Read `.cache/e2e/diagnostics/prune-protection/pipelines-application.json`: `.status.operationState.syncResult.resources` and `.status.resources`.

**Fix.** Report it on #166 with the diagnostics. Do not turn `argocd.pruneProtection` off to make the test pass.

## Add a code

1. Use the next free number in place of `KSN-NNN`. Never reuse a number, even a retired one.
2. Add a section here, in number order, with **Cause.**, **Check.** and **Fix.** Say where the failure was seen.
3. Print it from the script with the helper in `hack/lib/ksn.sh`:

   ```sh
   die "$(ksn KSN-NNN "what went wrong, with the values you found")"
   ```

4. Only user-facing scripts print codes. They are listed in `USER_FACING` in `hack/check_error_codes.py`. Add a new script there.
5. Run `make error-codes`.

To retire a code, keep its section, replace the body with a line that starts with **Retired.**, and say why.
