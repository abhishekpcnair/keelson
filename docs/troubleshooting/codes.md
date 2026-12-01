# Error codes

Some Keelson scripts print an error code when they stop. A code looks like this:

```text
error: KSN-001: inotify limits are too low (instances=128, watches=524288): ... (docs: docs/troubleshooting/codes.md#ksn-001)
```

Find the code on this page. Each code has a cause, a way to check it, and a fix.

Today these scripts print codes: `make kind-up`, the wait in `make e2e` (`tests/e2e/run.sh`) and `tests/e2e/prune_protection.sh`.
Smoke tests do not print codes. Their messages name the check that failed.

A code never changes its meaning. Codes are never reused or renumbered. A code that is no longer printed stays on this page, marked retired.

The codes in `make kind-up` and `make e2e` are not yet verified end to end: no real failure has printed one yet.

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

To keep them after a restart, put the same two settings in `/etc/sysctl.d/99-kind.conf`.
On WSL, run the commands inside the WSL distribution.
`KIND_UP_ALLOW_LOW_INOTIFY=1 make kind-up` creates the cluster anyway, but expect the install to time out (KSN-004).

## KSN-002: a workload did not become ready during kind-up

Printed by `make kind-up`. Seen in [#145](https://github.com/abhishekpcnair/keelson/issues/145): `argocd-redis` did not start in 10 minutes, in CI. A rerun passed.

**Cause.** An ArgoCD or metrics-server workload did not finish its rollout in time.
Usual reasons: a slow or failed image pull, or too little memory or CPU for Docker.

**Check.** `make kind-up` prints `describe` for the workload and its pods, and the recent events, just above the code.
It also saves them in `.cache/e2e/diagnostics/kind-up/`. Look for `ErrImagePull`, `ImagePullBackOff`, `FailedScheduling` or `OOMKilled`.

```sh
kubectl --context kind-keelson -n argocd get pods
kubectl --context kind-keelson -n kube-system get pods -l k8s-app=metrics-server
```

If you set `CLUSTER_NAME`, use `kind-$CLUSTER_NAME` in place of `kind-keelson`.

**Fix.** Rerun `make kind-up`. It is safe to rerun, and a slow image pull often passes the second time.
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

**Cause.** At least one Keelson Application was not `Synced` and `Healthy` before `E2E_TIMEOUT` (default `30m`).
The message lists each Application that is not ready, with its sync and health status.
Common reasons: low inotify limits (KSN-001), too little memory for Docker, or a slow first image pull.

**Check.** The script saves diagnostics in `.cache/e2e/diagnostics/`. Start with `applications.txt` and `pods-not-running.txt`. Then:

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
kubectl get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded
```

For an Application that is not ready, the ArgoCD UI, or `kubectl -n argocd describe applications.argoproj.io <name>`, shows which resource is not Healthy.

**Fix.** Fix the cause the diagnostics show, then rerun `make e2e`. It reinstalls in place.
If the install was only slow (pods still pulling images), rerun with a longer wait, for example `E2E_TIMEOUT=45m make e2e MODULES=core`.

## KSN-010: a CRD or PVC has no Prune=false live

Printed by `tests/e2e/prune_protection.sh` (#166), step 1. Not yet seen in a real run.

**Cause.** A CRD or PVC that a Keelson Application tracks has no `Prune=false` in `argocd.argoproj.io/sync-options` on the live object. ArgoCD would prune it. Common reasons: `argocd.pruneProtection` is off, the module file's `keep` list misses the kind, or the Application has not synced since the upgrade to v0.5.

**Check.**

```sh
kubectl get crd viewers.kubeflow.org -o jsonpath='{.metadata.annotations}'
kubectl -n argocd get applications.argoproj.io pipelines -o jsonpath='{.status.sync.status}'
```

**Fix.** Turn `argocd.pruneProtection` on, let the Application sync, then rerun the script. If the kind is missing from `keep`, `make kustomize-check` names the module.

## KSN-011: ArgoCD pruned a kept object, or did not report it

Printed by `tests/e2e/prune_protection.sh` (#166), steps 2 and 4. Not yet seen in a real run.

**Cause.** After a CRD or PVC with `Prune=false` left the `pipelines` source, ArgoCD deleted it, or its sync result did not say `ignored (no prune)`, or the Application did not mark it `requiresPruning`. In step 4, `pipelines` did not get back to Synced and Healthy after the rollback.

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
