# Error codes

Some Keelson scripts print an error code when they stop. A code looks like this:

```text
error: KSN-001: inotify limits are too low (instances=128, watches=524288): ... (docs: docs/troubleshooting/codes.md#ksn-001)
```

Find the code on this page. Each code has a cause, a way to check it, and a fix.

Today these scripts print codes: `make kind-up` and the wait in `make e2e` (`tests/e2e/run.sh`).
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
```

**Fix.** Rerun `make kind-up`. It is safe to rerun, and a slow image pull often passes the second time.
If the events show too little memory or CPU, give Docker more (about 16 GB of RAM for a full install).
If a pull keeps failing, check that Docker can reach the image registry named in the events.

## KSN-003: a pinned download failed

Printed by `make kind-up`. Seen in [#208](https://github.com/abhishekpcnair/keelson/issues/208): a GitHub download in CI failed with a curl error.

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

## KSN-005: sync waves did not hold back a later wave

Printed by `make e2e` with `E2E_INSTALL=root-app`, after every Application is Healthy. Seen in [#163](https://github.com/abhishekpcnair/keelson/issues/163): `pipelines` (wave 20) started before `keelson-profiles` (wave 10) had finished.

**Cause.** ArgoCD moved to the next sync wave before a child Application in the earlier wave had finished.
This happens when ArgoCD's health check for `Application` resources is missing, or is an older copy that reports a child as Healthy while its sync is still running.

**Check.** The script prints a table of wave, Application, start and end times just above the code. Then check that ArgoCD has Keelson's health checks (this script checks the `kind-keelson` cluster):

```sh
tests/e2e/check_kind_up_health.sh
```

**Fix.** Apply the health checks again (see [ArgoCD setup](../argocd.md#apply-the-health-checks)):

```sh
kubectl -n argocd patch configmap argocd-cm --type merge --patch-file hack/argocd/argocd-cm-health.yaml
```

The waves only matter on a fresh install. On Kind, start again: `make kind-down && make kind-up`, then `E2E_INSTALL=root-app make e2e`.
If the health checks are current and the order still fails, open an issue with the table.

## Add a code

1. Use the next free number. Never reuse a number, even a retired one.
2. Add a section here, in number order, with **Cause.**, **Check.** and **Fix.** Say where the failure was seen.
3. Print it from the script with the helper in `hack/lib/ksn.sh`:

   ```sh
   die "$(ksn KSN-006 "what went wrong, with the values you found")"
   ```

4. Only user-facing scripts print codes. They are listed in `USER_FACING` in `hack/check_error_codes.py`. Add a new script there.
5. Run `make error-codes`.

To retire a code, keep its section, replace the body with a line that starts with **Retired.**, and say why.
