# E2E tests

The harness installs Keelson into a cluster that already runs ArgoCD. It waits until every Keelson Application is Synced and Healthy. Then it runs each enabled module's smoke test.

## Run it locally

```sh
make kind-up             # Kind cluster + pinned ArgoCD (see CONTRIBUTING.md)
make e2e MODULES=core    # install, wait for Healthy, smoke tests
make kind-down
```

`make e2e` runs `tests/e2e/run.sh <MODULES>`. Extra arguments after `MODULES` go to `helm upgrade --install`, for example `tests/e2e/run.sh core --set ...`.

A full Kubeflow install needs about 16 GB of RAM. On a smaller machine, run only `MODULES=core`, and use CI for anything heavier: add the `needs-e2e` label to the PR, or start the release matrix by hand (see [Release matrix](#release-matrix-183)).

## Cleanup helper

Scripts that create state in the cluster or start a process register the cleanup with `on_exit <command>` (from `lib.sh`). Each call adds to one list, and all the commands run in reverse order when the script exits, even on failure. Example: `on_exit 'kubectl delete -f "$fixture" --ignore-not-found'` before the `apply`.

Don't set a raw `trap ... EXIT` in a script that sources `lib.sh`: a raw EXIT trap and `on_exit` replace each other, whichever runs second wins, and `port_forward_gateway` calls `on_exit` (#226). A cleanup function reads the exit code from `E2E_EXIT_RC`, not `$?`, and doesn't call `exit`; the script keeps its exit code after the cleanups run. `tests/e2e/test_lib_exit.sh` (run by `make rules`) checks this.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `E2E_TIMEOUT` | `30m` | How long to wait for Synced + Healthy. Takes an `s`, `m` or `h` suffix. |
| `KEEP` | `0` | `1` keeps a gateway port-forward on `localhost:$GATEWAY_PORT` open after a passing run, so you can look around. Press Ctrl-C to stop it. It forwards the port from [Reaching the gateway](#reaching-the-gateway) and prints the URL to open. With `domain` set, it also prints a hosts-file line and a `curl` line (#244). |
| `GATEWAY_PORT` | `8080` | Local port for the gateway port-forward. `dex-login.sh` needs `8080`. |
| `E2E_ENGINE` | `argocd` | The GitOps engine under test: `argocd` or `flux`. Any other value is an error. Under `flux` the `core`, `profiles`, `tls` and `private` scopes run, with `E2E_INSTALL=helm`. See [Engine interface](#engine-interface) and [The Flux adapter](#the-flux-adapter). It is not `E2E_INSTALL`: that one says how the chart gets in. |
| `E2E_INSTALL` | `helm` | `helm` runs `helm upgrade --install`. `root-app` installs through a root ArgoCD Application that pulls the chart from an in-cluster OCI registry, then asserts the sync-wave order. CI uses `root-app` on `main` and nightly; PRs use `helm`. The release matrix sets it per scope. `helmrelease` (#441) is for `E2E_ENGINE=flux` only: see [The Flux adapter](#the-flux-adapter). |
| `E2E_GIT_TOKEN` | | `MODULES=private` only: a GitHub token, the password of the Git Secret (#445). It needs no scope. CI passes the job's token to this scope only. |
| `E2E_REG_PORT` | `5555` | Local port for the push to the in-cluster registry (`root-app` mode, and `MODULES=profiles` in `helm` mode). |
| `KEELSON_WORKSPACE_PULL_ERROR_GRACE` | `300` | Seconds `workspaces.sh` waits while a container of the Workspace Pod waits with `ErrImagePull`, `ImagePullBackOff`, `InvalidImageName` or `ErrImageNeverPull` (#276). A Pod that is still pulling, scheduling or starting counts as Pending; `CrashLoopBackOff` fails at once. `KEELSON_WORKSPACE_ERROR_GRACE` (`180`) times a non-zero exit code, `CreateContainerConfigError`, `CreateContainerError`, `RunContainerError`, a container that is not ready after a restart, and any other `Error`. The rules are in `lib/workspace_state.py`. It logs `Workspace test is Running after <N>s (time to Running)` and `workspace image: <the kubelet's Pulled message>`. Not yet verified end to end. |
| `KIND_UP_WORKSPACE_IMAGES` | `1`, or `0` when `CI=true` | Read by `make kind-up`. `1` pre-pulls the notebook image of upstream's test Workspace into each worker node, and logs `pulled <image> on <node> in <N>s` (#276). `0` skips it. Unset, a problem only warns. The `kind` job sets `1`. The release matrix leaves it unset, so kind-up skips it there; its upgrade scope still pre-pulls (see the upgrade test's limits). Not yet verified end to end. |

## Reaching the gateway

Smoke tests reach the Istio gateway through `port_forward_gateway` (from `lib.sh`). It reads `domain` and `tls.issuer` from the release (`helm get values keelson`), or from the root Application `keelson-root` when there is no release (`E2E_INSTALL=root-app`). It then sets how to call the gateway (#230):

| Values | Forwards | `GATEWAY_BASE` | `GATEWAY_CURL` |
|---|---|---|---|
| no `domain` | port 80 | `http://localhost:$GATEWAY_PORT` | nothing |
| `domain` set, `tls.issuer` is `none` or `external` | port 80 | `http://<domain>:$GATEWAY_PORT` | `--connect-to ::127.0.0.1:$GATEWAY_PORT` |
| `domain` set, `tls.issuer` is `selfsigned`, `letsencrypt` or `existing` | port 443 | `https://<domain>:$GATEWAY_PORT` | `-k --connect-to ::127.0.0.1:$GATEWAY_PORT` |

With `domain` set, the Gateway serves only `<domain>`, so `http://localhost` gets no route. The request must carry the domain as its Host, and `--connect-to` sends it to the port-forward. The domain is also added to `NO_PROXY` and `no_proxy`, so a proxy in your shell does not take the request.

`KEEP=1` forwards the same port. With `domain` set, it prints three things: the URL, such as `https://kubeflow.test:8080/`; a line for your hosts file, such as `127.0.0.1 kubeflow.test`; and a `curl` line that needs no hosts change. The script never edits the hosts file. On WSL with a Windows browser, add the line to `C:\Windows\System32\drivers\etc\hosts`. In a second terminal behind a proxy, add `--noproxy kubeflow.test` to the printed `curl` line. With `auth.dex.connectors`, the login goes to `<domain>` on port 443 or 80, so a browser login through the kept forward does not work. This is not yet verified end to end.

Call the gateway the same way in a new smoke test, for example `curl -s ${GATEWAY_CURL[@]+"${GATEWAY_CURL[@]}"} "$GATEWAY_BASE/"`. `GATEWAY_CURL` is an array, so it is not exported. `GATEWAY_BASE`, `GATEWAY_TLS` and `GATEWAY_LOCALHOST` (`1` or `0`) are. `dashboard.py` reads them too. With `E2E_INSTALL=root-app`, the tests fail when the root Application can't be read; they don't fall back to `localhost`.

Upstream's own tests hard-code `http://localhost:8080`. So with `domain` set (the `tls` scope) these steps are skipped with a log line: `dex-login.sh` (`dashboard.py` still does a Dex login), steps 1 and 2 of `pipelines.sh`, and upstream's `workspaces_test.sh` in step 4 of `workspaces.sh`. In their place, `gateway_authz_check` (from `lib.sh`) checks the Pipelines and Workspaces APIs at `$GATEWAY_BASE`: 200 with a `default-editor` token from the profile, 403 with a token from namespace `default`. No pipeline runs in the `tls` scope. The `core` scope runs upstream's tests. This is not yet verified end to end.

## Engine interface

The harness asks the GitOps engine what is installed and whether it is ready. It does this only through the `engine_*` functions (#383, ADR 0012). `lib.sh` sources `lib/engine.sh`, which loads `lib/engine_<E2E_ENGINE>.sh`. That is `lib/engine_argocd.sh` or `lib/engine_flux.sh`. Both have the same functions.

| Function | What it does |
|---|---|
| `engine_namespace [values file...]` | Prints the namespace of the Keelson release and its delivery objects. With files, it reads them (the last file wins). `run.sh` exports that answer as `E2E_ENGINE_NS`. |
| `engine_preflight` | Fails when the engine is not installed in the cluster. |
| `engine_install [helm args...]` | Installs the chart under test, the `E2E_INSTALL` way. |
| `engine_expected [helm args...]` | Prints how many objects `engine_status` must list. |
| `engine_status [name]` | Prints one line per object: `name module state revision detail`. `state` is `ready`, `progress` or `failed`. `detail` is engine text for the log (ArgoCD: `Synced/Healthy`). It fails when the API server does not answer. |
| `engine_ready <name> <seconds>` | Waits until the object is `ready`. |
| `engine_sync <name> <seconds>` | Forces a sync and returns only after this request has finished. It fails when the sync fails or does not finish in time. |
| `engine_modules` | Prints the `keelson.io/module` label of each object, one per line. |
| `engine_ordered` | True when the engine orders the install, so a pod without a sidecar is a failure and not a restart. |
| `engine_module_patches <module>` | Prints the patches the engine applies to the module, as a JSON list of `{target, patch}`. |
| `engine_root_values` | Prints the values of a root install as JSON. It fails when there is none. |
| `engine_info_check` | Checks the Docs, Troubleshooting and Stability rows (`lib/app_info.py`). An engine without them prints `not applicable: <reason>`. |
| `engine_order_check` | Checks the install order (ArgoCD: `lib/wave_order.py`, Flux: `lib/flux_order.py`). It prints `not applicable: <reason>` for a `helm` install under ArgoCD. |
| `engine_register_registry` | Lets the engine pull from the in-cluster registry. `e2e_registry_push` calls it. |
| `engine_self_source_args` | Prints the `helm` arguments that point component objects at the pushed chart, one per line. |
| `engine_settle` | After an upgrade, waits until the engine works on the new chart. |
| `engine_objects_json` | Prints the engine's Keelson delivery objects as a JSON list, for the upgrade snapshot. |
| `engine_module_namespaces <module>` | Prints the namespaces the module's objects deploy to, on one line. |
| `engine_diagnostics <dir> [name...]` | Writes the engine's objects and controller log into `<dir>` and prints a short table. |

A shell script calls a function after `source lib.sh`. A Python test calls the wrapper:

```sh
tests/e2e/lib/engine_cli.sh engine_status dashboard
```

Some scripts still read ArgoCD Applications directly. `lib/argocd_only.txt` lists them. `run.sh` refuses to run a listed smoke test or hook under another engine, with `not ported to engine <name>`. A wrapper counts with its file of the same name (`profiles.sh` with `profiles.py`). `tests/e2e/test_engine_reads.sh` fails when a direct read appears in any other file, and when a listed file no longer has one. Offline tests of the functions: `tests/e2e/test_engine_argocd.sh`.

### The Flux adapter

`lib/engine_flux.sh` reads Flux Kustomizations and HelmReleases (#391). Its offline tests use a stub `kubectl` (`tests/e2e/test_engine_flux.sh`, `tests/e2e/test_flux_order.py`). On a cluster, the scopes `core:helm@flux` (#394), and `profiles:helm@flux` and `tls:helm@flux`, which have HelmReleases (#395), run it. For example: `KEELSON_ENGINE=flux make kind-up`, then `E2E_ENGINE=flux make e2e MODULES=core`.

| Function | Under Flux |
|---|---|
| `engine_namespace` | `gitops.flux.namespace`, default `flux-system`. |
| `engine_preflight` | source-controller, kustomize-controller and helm-controller are Ready. It logs their image tags. |
| `engine_install` | `helm upgrade --install` with `--set gitops.engine=flux`. `E2E_INSTALL=root-app` fails with `not supported yet`. With `E2E_INSTALL=helmrelease` (#441) it pushes the chart under test to the in-cluster registry and applies the `OCIRepository` and `HelmRelease` example of `docs/flux.md`. `lib/engine_flux_parent.py` changes only `url`, `ref.tag`, `insecure` and `spec.values`, and the log prints the applied objects. The values are the scenario plus `keelson.selfSource.repoURL` and `insecure`; `targetRevision` stays empty, as a user leaves it. It returns when the HelmRelease is Ready and the Helm release exists. Extra helm arguments and another namespace than `flux-system` fail. |
| `engine_expected` | Counts the Kustomizations and HelmReleases of the release that have the Keelson label. |
| `engine_status` | `ready` means the `Ready` condition is `True` and `observedGeneration` equals `generation`. `detail` is `<Ready status>/<reason>`, for example `False/DependencyNotReady`. |
| `engine_sync` | Sets `reconcile.fluxcd.io/requestedAt`, and for a HelmRelease also `reconcile.fluxcd.io/forceAt`. See below. |
| `engine_ordered` | Always true. `dependsOn` orders a `helm` install too, so a pod without a sidecar is a failure. |
| `engine_info_check` | Prints `not applicable: Flux objects carry no info rows`. |
| `engine_register_registry` | Does nothing. Flux needs no repository Secret. |
| `engine_self_source_args` | Adds `--set keelson.selfSource.insecure=true`: the e2e registry serves plain HTTP. |
| `engine_root_values`, `engine_module_namespaces` | Fail. There is no root install, and the MLflow upgrade test is not ported. |
| `engine_settle [chart version] [chart url] [upstream tag]` | Waits until an `OCIRepository` with that URL and version and a `GitRepository` with that tag exist, every Keelson object reads them, and no other Keelson source is left. The default is the chart under test. `E2E_SETTLE_TIMEOUT` defaults to `5m` here. |
| `engine_converged [chart version] [chart url] [upstream tag]` | Flux only. True when the above holds, every source and object is Ready, every Kustomization has applied `<upstream tag>@...` and every HelmRelease chart `<chart version>+...`. If not, it prints what is missing. |
| `engine_objects_json` | Also lists the `GitRepository` and `OCIRepository` objects. |
| `engine_diagnostics` | Writes `flux-objects.txt`, `kustomizations.yaml`, `helmreleases.yaml`, `flux-sources.yaml` and the log of each of the three controllers. |

`engine_sync` returns only after three things. The controller handled this request (`status.lastHandledReconcileAt`). The newest `status.history` entry changed. The object is Ready. The second one matters: the controller also marks a request as handled when a dependency was not ready and it applied nothing. A HelmRelease in sync runs no Helm action on a plain request, so `forceAt` forces one upgrade. The annotation is written with `--field-manager=keelson-e2e`: a parent Kustomization removes what a field manager named `kubectl...` wrote to its children.

Before it sends the request, `engine_sync` waits for a reconcile that is running. An object with `Reconciling` and reason `ProgressingWithRetry` is not running one: its last try failed and it waits for the next. The timeout message of this wait shows the `Ready` detail.

A forced sync is a weaker test under Flux than under ArgoCD. ArgoCD applies every object again. Flux writes only what drifted. A test that must see one object rewritten has to change that object first. So check 3 of `dashboard.py` (the webhook `caBundle` survives a forced sync) first breaks a label on the webhook under Flux, and checks after the sync that the label is back.

The order check (`lib/flux_order.py`) takes each `dependsOn` edge and compares first-success times: the dependency must not be later than the dependent. For a Kustomization that time is the earliest `firstReconciled` of a `status.history` entry with `lastReconciledStatus: ReconciliationSucceeded`. For a HelmRelease it is `lastDeployed` of the release with status `deployed`. That is when the Helm action started, not when it succeeded. It is not `firstDeployed`: Helm copies that from the first try, also when that try failed. A `superseded` release does not count, because Helm also marks a release superseded after a failure. So the check is for a fresh install: after an upgrade, the deployed release is the upgrade. It does not read the `Ready` condition's `lastTransitionTime`: every reconcile resets that. An object with no successful entry is an error, and so is a run with no edge. History keeps five entries, so `run.sh` runs the check right after the wait. The table's `after install` column is the first success in seconds after the oldest object was created: the time to healthy of a Kustomization. A HelmRelease shows `-` there, because its time is the start of the Helm action.

### Flux checks and Flux in CI

`tests/e2e/flux_checks.sh` runs the checks in `tests/e2e/flux/` that are for the job's scope (`E2E_SCOPE`). [`flux/README.md`](flux/README.md) lists all of them and says how to add one. `hack/e2e_matrix.py` puts the script last in the follow-on checks of every `@flux` scope. It fails when no check ran for the scope, so a green Flux job means that a check ran. The two checks of #395:

| Check | Scopes | What it shows |
|---|---|---|
| `flux/20-profile-added.sh` | `profiles` | A profile added to a running install settles (ADR 0012 point 6). It suspends `keelson-profiles` first, so the access release must fail and retry. It prints the number of failed tries and the time to Ready. |
| `flux/90-data-safety.sh` | `core`, `profiles`, `tls` | The data-loss table (ADR 0012 point 3), except two rows: `flux uninstall`, and an object of a kept kind (CRD, PVC, Namespace) that leaves the upstream source. It records UIDs, then compares them after each step. A step names each generated object that it expects to be renamed; any other missing object fails. It runs the suspend commands as the ADR prints them. It ends with `helm uninstall keelson`, so it runs last. |

The scope `private:helm@flux` (#445) is the `profiles` scenario with two logins. `lib/private_sources.sh` turns on basic auth in the e2e registry, with a password made in the run. Before the install it shows that a pull of the chart gets `401` without a login. The Git Secret holds `E2E_GIT_TOKEN`. Upstream's repository is public, so the Git half proves only that Flux reads the Secret and that a wrong one fails the source. `flux/70-private-sources.sh` then swaps in wrong passwords. Its output, and every diagnostics file, is searched for both passwords. To run it by hand, with a GitHub token that has no permissions:

```sh
E2E_GIT_TOKEN="$TOKEN" E2E_ENGINE=flux make e2e MODULES=private
E2E_ENGINE=flux E2E_SCOPE=private:helm@flux tests/e2e/flux_checks.sh
```

A push to `main` runs `profiles:helm@flux` and `tls:helm@flux` (`PUSH_FLUX` in `hack/e2e_matrix.py`), in the same `setup` and `release` jobs. `tag-release.yaml` tags a release commit only when the whole push run of this workflow passed, so both scopes gate tags.

A pull request runs `core:helm@flux` when it changes a Flux template (`charts/keelson/templates/_flux*`, `flux*.yaml`), a module file, `tests/e2e/lib/engine*`, `hack/kind-up.sh`, or the Flux checks and order check. It needs no label. The list is `PR_FLUX_PATHS` in `hack/e2e_matrix.py`. The scope runs in the `release` job of the release matrix, on a fresh runner with no image cache. To run it by hand, start the workflow with scopes `["core:helm@flux"]`.

## Root-Application mode (`E2E_INSTALL=root-app`)

1. `tests/e2e/registry.yaml` deploys a test-only OCI registry (`registry:2.8.3`, pinned by digest) in `e2e-registry`.
2. The chart under test is packaged as `<Chart.version>-e2e.<unix-time>.g<short-sha>` and pushed to it.
3. A test-only repository Secret tells ArgoCD about the registry over plain HTTP.
4. A root Application `keelson-root` (project `default`) renders the chart with the same values as `helm` mode.
5. After every Application is Synced and Healthy, the harness checks that no Application in a higher wave started its first deploy before every lower-wave Application had finished. On failure it prints a table of wave, application, start and end times.

The `kind` job uses `root-app` on `main` and nightly. To run it from a branch, start the release matrix with a `root-app` scope, for example `gh workflow run e2e.yaml --ref <branch> -f scopes='["profiles:root-app"]'`.

## Scenarios

Each `MODULES` value installs a golden scenario's `values.yaml`, so e2e installs exactly what the snapshot shows:

| `MODULES` | Values file |
|---|---|
| `core` | `tests/golden/kind-core/values.yaml` |
| `profiles` | `tests/golden/profiles/values.yaml`: `core` plus a `keelson-profiles` component Application (ADR 0004) |
| `lite` | `tests/golden/kind-lite/values.yaml`: `profiles` with `modules.pipelines.enabled: false`, for smaller machines (#205). Uses the in-cluster registry like `profiles`. After the smoke tests it logs `kubectl top nodes` and the `kubectl top pods -A --sum` total; that step never fails. Memory not yet measured. Only the release matrix runs this scope in CI, on `integration/v0.5`. |
| `external-mysql` | `tests/golden/pipelines-external-mysql/values.yaml`: `database.mode: external` (#39). `tests/e2e/db-mysql.sh` first runs upstream's MySQL base in `e2e-db` and makes the Secret `kfp-db`. Right after all Applications are Healthy, and before the smoke tests, `db-mysql.sh check` prints the MySQL pod's restart count, waits up to 120 s for `mysqladmin ping`, and checks the KFP databases. If the check fails, it prints the pods, `describe`, the previous container log and the Warning events (#234). Offline test: `tests/e2e/test_db_mysql_check.sh`. Only the release matrix runs this scope in CI. |
| `mlflow` | `tests/golden/mlflow-profiles/values.yaml`: `profiles` plus an MLflow server in two profiles (#161). Uses the in-cluster registry like `profiles`. ArgoCD pulls the MLflow chart from ghcr.io, and the nodes pull `ghcr.io/mlflow/mlflow:v3.19.0-full`, a large image: set `E2E_TIMEOUT=45m`. Only the release matrix runs this scope in CI. |
| `katib` | `tests/golden/katib/values.yaml`: `core` plus the opt-in `katib` module (#158). `pipelines`, `workspaces` and `workspace-kinds` are off: one add-on per Kind run. `tests/e2e/katib.sh` runs upstream's `tests/katib_test.sh` unchanged. Only the release matrix runs this scope in CI (see below). |
| `katib-external-db` | `tests/golden/katib-external-mysql/values.yaml`: `katib` with `database.external.katib.enabled` (#167). `db-mysql.sh katib` first runs upstream's MySQL base in `e2e-db`, makes the database `katib` and the Secret `katib-db`. After Healthy, `db-mysql.sh check-katib` checks that bundled Katib MySQL is gone, that `katib-db-manager` points at the scenario's host, and that it made the table `observation_logs`. Then `katib.sh` runs as for `katib`, but skips the wait on bundled `katib-mysql`, which is gone. The `integration/v0.5` release matrix runs its `helm` install. |
| `trainer` | `tests/golden/trainer/values.yaml`: `core` plus the opt-in `trainer` module (#159). `tests/e2e/trainer.sh` runs upstream's `tests/trainer_test.sh` unchanged. Only the release matrix runs this scope in CI (see below). |
| `spark` | `tests/golden/spark-operator/values.yaml`: `core` plus the opt-in `spark-operator` module (#206). `tests/e2e/spark.sh` runs upstream's `tests/spark_test.sh` unchanged, within `SPARK_TIMEOUT` (600 s), and checks its log for a `Succeeded` driver. The nodes pull `spark:3.5.2` from Docker Hub. Step 6 forces a sync and checks that the Application stays Synced (no webhook `caBundle` drift). Only the release matrix runs this scope in CI. It was dispatched on the PR branch (#206), and the next release branch must list it. |
| `dashboard-links` | `tests/e2e/scenarios/dashboard-links/values.yaml`: `core` with `dashboard.hideDisabledModules` and one external link (#216). `dashboard.py` check 4 compares the served menu with the dashboard Application's patch. Run it with a manual `e2e` run, scope `dashboard-links:helm`; no default list has it. |
| `tls` | `tests/golden/kind-core/values.yaml` plus `tests/e2e/scenarios/tls-selfsigned/values.yaml`, merged into `.cache/e2e/tls-fresh-values.yaml`: a fresh install with `tls.issuer: selfsigned` and the `keelson-tls` component Application from the start (#23). Run `tests/e2e/tls_selfsigned.sh` after it for the HTTPS checks. |
| `knative` | `tests/golden/knative/values.yaml`: `core` plus the opt-in `knative-serving` and `cluster-local-gateway` modules (#156, ADR 0008). `knative.sh` runs upstream's `knative_serving_helm_smoke_test.sh` unchanged, and accepts only its 403 check getting 200, because the `base` local gateway does not check JWTs. CI does not run this scope yet; run it locally. |
| `kserve` | `tests/golden/kserve/values.yaml`: `knative` plus the opt-in `kserve` and `kserve-ui` modules (#157, ADR 0008). After `knative.sh`, `kserve.sh` checks that the KServe controller log has no `won't watch serving.knative.dev/v1/Service` line: after a `helm` install it prints a `::warning`, restarts `kserve-controller-manager` once and checks again; after `root-app` the line fails the row (#265). No run has found the line yet, so the restart is not yet verified end to end. Its ART dry run (#223) waits up to 2 minutes for KServe's webhook to answer, for the case where the controller was just restarted (#351). It then runs upstream's `tests/kserve_test.sh` unchanged, with pinned Python packages in `.cache/e2e/kserve-venv`. It needs `localhost:8080`, a free `localhost:8081`, and egress to `storage.googleapis.com`, Docker Hub, `gcr.io` and `ghcr.io`. It accepts only test 5 getting 404 with and without a token: on `base` that test reaches a Gateway port with no routes, so it checks nothing about auth. Upstream tests 6 (namespace isolation) and 7 (Standard mode) then do not run, so cluster-local auth is not tested, and the wrapper prints a `note` line ([#172](https://github.com/abhishekpcnair/keelson/issues/172), [#262](https://github.com/abhishekpcnair/keelson/issues/262)). A 200 in test 2b (the host route with a token) must carry a prediction, or the row fails. Upstream also accepts 404 or 503 there. `kserve.sh` then sends the same request for up to 60 s, before upstream deletes the InferenceService, and needs a 200 with a prediction. The `ok` line says how long that took; without a prediction the row fails and prints the last status and the diagnostics group described next (#265). In [run 51613488035](https://github.com/abhishekpcnair/keelson/actions/runs/51613488035) a 404 became a prediction after 2 s. The failure has only run against stubs. If test 2b races upstream's policy poll, it runs upstream's script once more with a `::warning`. Before that re-run, and before a second race fails the row, it prints a `kserve 2b race diagnostics (#265)` group: the gateway's access-log lines for the 404 on the host route, a fresh request's status, `server` header and body (labelled `now`), and the `isvc-sklearn` route objects. Upstream's poll throws away the original 404 body, so the access log is the record of who answered; this output is not yet verified end to end ([#265](https://github.com/abhishekpcnair/keelson/issues/265)). The host route check does not print the next group. Any other failure of upstream's script prints a `kserve InferenceService diagnostics (#265)` group: the controller check, its log lines, and the test profile's events and objects. Only the release matrix runs this scope in CI (see below). |
| `kserve-jwt` | `tests/golden/kserve-jwt/values.yaml`: `kserve` with `auth.clusterLocalGateway.requireJwt` (#172), so `cluster-local-gateway` runs upstream's `m2m-auth` overlay. `knative.sh` and `kserve.sh` see RequestAuthentication `istio-system/cluster-local-gateway-jwt` and accept no failure: upstream's knative script must pass, and `kserve_test.sh` must pass tests 1 to 7. The host route check after test 2b is the same as in `kserve`. A request with a token to `cluster-local-gateway` still gets 404 (no routes on that port, #262), so test 6 passes on "not 200" and does not show namespace isolation. Only the release matrix runs this scope in CI. |
| `hub` | `tests/golden/hub/values.yaml`: `core` plus the opt-in `model-catalog` and `model-registry` modules (#162), with the registry in profile `ml-team`. Like `profiles`, it serves the chart under test from the in-cluster registry. `profiles.py` and `model-registry.sh` use `ml-team`. `model-registry.sh` also checks the REST API `/api/model_registry/` through the gateway (#173): 200 for a `default-editor` token from `ml-team` and for the Dex user (its owner), 403 for the default token of namespace `default`. Run it alone on a fresh cluster: the registry UI requests 2Gi of memory. A re-run also needs a fresh cluster: upstream's test 2 creates the model `test-model`, and a second run may fail on that name. CI does not run this scope; run it locally. |
| `hub-external-db` | `tests/golden/hub-external-db/values.yaml`: `hub` with both Hub databases on an external PostgreSQL server (#169). See below. The release matrix runs `hub-external-db:helm` from `integration/v0.5`. |
| `all` | Not yet. Fails with a message until a broader scenario exists. |

### Katib (`MODULES=katib`)

Run these on a machine with Docker. We estimate it needs about 16 GB of RAM; this is not measured yet.

```sh
make kind-up
make upstream-cache TAG=26.10.0
make e2e MODULES=katib                       # helm install
tests/e2e/pss.sh                             # profile namespace still baseline with Katib on
make kind-down && make kind-up
E2E_INSTALL=root-app make e2e MODULES=katib  # wave order: katib (40) after dashboard
make kind-down
```

CI's `e2e` job runs only `core` and `profiles`, so a green CI check does not test Katib. For a PR that changes Katib, this local run is the e2e gate: hold the merge until it passes.

Allow about 10 minutes for the two trials and the `pytorch-mnist-cpu` image pull. Upstream's script waits only 60 seconds for the Experiment to run and for the trials to be created. If that wait fails, report it on #158; don't change the script.

### Katib on external MySQL (`MODULES=katib-external-db`)

Not yet verified end to end. Run these on a machine with Docker, as for `katib`:

```sh
make kind-up
make upstream-cache TAG=26.10.0
make e2e MODULES=katib-external-db
tests/e2e/pss.sh
make kind-down && make kind-up
E2E_INSTALL=root-app make e2e MODULES=katib-external-db
make kind-down
```

Allow about 12 minutes: MySQL in `e2e-db`, then the two trials. The trials succeed only if db-manager writes and reads their metrics, so they exercise the external database. One green `helm` run (here or in the release matrix) gates the merge of #167. If it fails, report it on #167; don't guess a patch.

### Trainer (`MODULES=trainer`)

Run these on a machine with Docker and about 20 GB of RAM:

```sh
make upstream-cache
make kind-up
make e2e MODULES=trainer                       # helm install
make kind-down && make kind-up
E2E_INSTALL=root-app make e2e MODULES=trainer  # wave order: trainer (40) after kubeflow-namespace
make kind-down
```

In the helm-install run the Trainer pod may start before `istiod` is ready; `trainer.sh` then restarts only the Trainer controller once (step 0b), and under `root-app` a missing label is a failure.

`trainer.sh` first pulls the `torch-distributed` runtime image (several GB) on every worker node. It waits up to `TRAINER_PULL_TIMEOUT` seconds (default `1200`), and stops at once if a pull Pod fails. Upstream's script then waits only 300 seconds for the TrainJob. If that wait fails, report it on #159; don't change the script.

### Hub on an external database (`MODULES=hub-external-db`)

Not yet verified end to end. `tests/e2e/db-postgres.sh` runs upstream's PostgreSQL base in `e2e-db`
and makes the Secrets from upstream's own Secret. After Healthy, `check` makes sure the bundled
databases are gone and both databases have tables; after the smoke tests, that both have rows.

```sh
make kind-up
make upstream-cache TAG=26.10.0
make e2e MODULES=hub-external-db
make kind-down && make kind-up
E2E_INSTALL=root-app make e2e MODULES=hub-external-db
make kind-down
```

Hold the #169 merge until it passes. If it fails, post `.cache/e2e/diagnostics/` on #169.

## Extra checks

`auth_oidc.sh` runs after `make e2e MODULES=core`, on the same cluster (CI runs it as the next step). It upgrades the release with `tests/e2e/scenarios/auth-oidc/values.yaml`: one OIDC connector whose issuer is the Kind API server. The script applies upstream's own `unauthenticated-oidc-viewer` binding (from the upstream cache), so that Dex can read the issuer documents. It waits until Dex runs the new config (the `keelson.io/dex-config` hash) and the `dex` Application is Synced and Healthy, then checks the log of those pods for a `config connector` line and no `Failed to open connector` line. On failure it writes the Dex log, the Deployment, the Application and the events to `.cache/e2e/diagnostics/auth-oidc/`. A Ready Dex pod is not enough: Dex starts even when a connector fails to open. It deletes the test objects and upgrades the release back to the core values at the end.

Set `AUTH_OIDC_ISSUER` to try another issuer. A bad URL makes the script fail at step 5. You can run the script again, because step 3 waits for the pods of the new config hash.

`tls_selfsigned.sh` also runs after `make e2e` (`MODULES=core` or `MODULES=tls`), on the same cluster (CI runs it after `auth_oidc.sh` on pull requests). It upgrades the release with `tests/e2e/scenarios/tls-selfsigned/values.yaml`: `domain: kubeflow.test` and `tls.issuer: selfsigned`. The `keelson-tls` component Application pulls the chart under test, so the script pushes it to the in-cluster registry first, unless the release already sets `keelson.selfSource`. It checks three things:
1. The `keelson-tls` Application is Synced and Healthy, and the `Certificate` `keelson-tls` is Ready.
2. `curl -k --resolve kubeflow.test:8443:127.0.0.1` over a port-forward to the gateway's port 443 gets oauth2-proxy's sign-in page (or a redirect to `/oauth2/start`). Kind has no load balancer IP.
3. `openssl s_client` shows the SAN `DNS:kubeflow.test`.

On failure it writes diagnostics to `.cache/e2e/diagnostics/tls-selfsigned/`. At the end it upgrades the release back to the values it had before, and deletes the `Certificate` and the Secret. Set `TLS_PORT` to use another local port.

`prune_protection.sh` (#166) runs after `make e2e` with `pipelines` on, on a `kind-*` context only (CI runs it last on pull requests). Step 1 checks that every CRD and PVC a Keelson Application tracks has `Prune=false` live (KSN-011). Step 2 upgrades the release with `tests/e2e/fixtures/prune-protection-override.yaml`, which takes `seaweedfs-pvc` and the CRD `viewers.kubeflow.org` out of the `pipelines` source. After the next sync, both must still exist (KSN-012). The PVC must show `ignored (no prune)` and be marked `requiresPruning`. The CRD drops out of the Application instead: ArgoCD v3.6.3 never puts its tracking annotation on a CRD, so it never prunes one, and `Prune=false` is a second guard. Step 3 prints the gap between the next syncs. By default it stops after two (`PRUNE_OBSERVE`, default 600 s). With `PRUNE_STEADY=1` it waits until the gap stops growing (up to 960 s) and prints the steady-state interval (Advisor amendment 5). CI leaves it off: it was measured in runs 49905781512 and 49915341293 (one sync every 300 s). Step 4 rolls the release back and waits until `pipelines` is Synced and Healthy and lists both objects again. Diagnostics: `.cache/e2e/diagnostics/prune-protection/`.

Owner's run for #166 (verified on `379376d`, see `docs/verification.md`):

```sh
make kind-up
make upstream-cache TAG=26.10.0
make e2e MODULES=core
tests/e2e/prune_protection.sh
make kind-down && make kind-up
E2E_UPGRADE_FROM=v0.4.0 make e2e-upgrade MODULES=core   # live CRDs and PVCs get the annotation on upgrade
tests/e2e/prune_protection.sh
make kind-down && make kind-up
make e2e MODULES=hub
tests/e2e/hub-profile-move.sh   # the PVC stays in the old profile namespace (#170; see "Hub profile move" below)
make kind-down
```

### Groups (`groups.sh`, #66)

`groups.sh` runs after `make e2e MODULES=profiles`, on the same cluster. It needs the `keelson.selfSource` override that `run.sh` sets for that scope.
1. `idp-keycloak.sh` starts upstream's test Keycloak from `.cache/upstream/<tag>/tests/keycloak` (`keycloak.yaml` and `realm.json` only). It adds a throwaway admin with a random password, and uses the admin API to allow the Dex callback and turn off PKCE for the client.
2. The release is upgraded with `tests/e2e/scenarios/groups/values.yaml`: a Dex `oidc` connector to Keycloak, and a profile `keelson-e2e-groups` with `groups: [kubeflow-users]` and another owner. The script waits until the oauth2-proxy Deployment has `OAUTH2_PROXY_OIDC_ISSUER_URL=http://kubeflow.example.com/dex` and its Application is `Synced/Healthy` (#257).
3. `kubectl auth can-i create pods` is `yes` for `user@example.com` with the group, and `no` without it.
4. m2m: a pod in the namespace (the registry image from `registry.yaml`, pinned by digest) calls itself through its Service. A malformed token must get `401`. A service-account token must not.
5. `groups.py` logs in through Dex and Keycloak. The Workspaces API gives `200`, and the dashboard does not list the namespace (the documented caveat).
6. It adds a second group to the user and logs in again. It prints the Workspaces status for the comma-joined groups header (#28) as a `comma-caveat` JSON line. This step records the result. It does not fail on it.

`groups.py` resolves `kubeflow.example.com` and the Keycloak host to `127.0.0.1` itself, so you don't need to change `/etc/hosts`. On failure it writes diagnostics to `.cache/e2e/diagnostics/groups/`. At the end it deletes the test objects and the test profile, and upgrades the release back to the values it had before.

```sh
make e2e MODULES=profiles && tests/e2e/groups.sh
```

The `kind` job does not run `groups.sh`: it starts Keycloak and logs in twice, which adds a lot to the `profiles` job. The release matrix runs it after `profiles:helm`. Run that scope for each release (`docs/release-checklist.md`) and for any PR that changes group access.

### Hub profile move (`hub-profile-move.sh`, #170)

`hub-profile-move.sh` runs after `make e2e MODULES=hub` (helm install mode), on the same cluster.
The numbers match the `1/7` to `7/7` lines in the log.
1. PVC `metadata-postgres` in `ml-team` has `Prune=false,Delete=false`.
2. It creates the registered model `keelson-e2e-170` over a port-forward.
3. It upgrades with the installed profiles plus `tests/e2e/scenarios/hub-move/values.yaml`, which moves the registry to `ml-team-2`.
4. In `ml-team`, the Deployments are gone. The PVC stays, with the same UID, and the Application lists it with `requiresPruning`. After 90 seconds (`SELF_HEAL_WAIT`) the last operation is `Succeeded` and the Application is `Healthy`. It logs the `status.history` count, its highest id and the last operation start, before and after, and in how many 5-second samples an operation was `Running`.
5. It adds `resources-finalizer.argocd.argoproj.io` and deletes the Application. Both PVCs stay; the Deployments in `ml-team-2` are gone.
6. It upgrades back. The registry runs in `ml-team` on the same PVC and lists `keelson-e2e-170` again.
7. It deletes the test-only PVC and Profile in `ml-team-2`. The Application ends `Synced/Healthy`.

Diagnostics go to `.cache/e2e/diagnostics/hub-profile-move/`. On any exit it upgrades the release back and never deletes the PVC in `ml-team`. You can run it twice in a row. The release matrix runs it after `hub:helm`.

## Release matrix (#183)

The `release` job in `.github/workflows/e2e.yaml` runs one scope per fresh runner. A scope is `<module>:<install>`: a `MODULES` value and an `E2E_INSTALL` value (`helm` or `root-app`; `helmrelease` only with `@flux`, as `profiles:helmrelease@flux`, which is on the `integration/v0.6.1` list). Each runner does `make kind-up`, `make e2e`, then the follow-on checks of its scope. One failing scope does not stop the others.

| Scope | Follow-on checks |
|---|---|
| `profiles:helm` | `pss.sh`, `auth_oidc.sh`, `groups.sh` |
| `profiles:root-app` | `pss.sh` |
| `tls:helm` | `tls_selfsigned.sh` |
| `hub:helm` | `hub-profile-move.sh` |
| `kserve:helm` | `kserve_domain.sh` (#164): upgrades the release with `domain: kubeflow.test` (`scenarios/kserve-domain/values.yaml`). It checks Knative's `config-domain`, KServe's `ingressDomain`, and the Route URL of a test Knative Service. It prints the Route's `Ready` condition as a `note` only. It restores the installed values at the end. |
| `lite:<install>` | `pss.sh` |
| `upgrade:<install>` | none; runs `make e2e-upgrade` instead of `make e2e` ([Upgrade test](#upgrade-test-191)) |
| `upgrade:helm@flux` | none, also no `flux_checks.sh`: the scope ends on the old release ([Under Flux](#under-flux-448)) |
| `upgrade-pin:helm@flux` | none; the same test with the old side on upstream `26.10.0-rc1` (matrix field `from_ref`). Flux only. The v0.7.0 bump PR removes it: from then on two releases have different upstream tags by themselves |
| `upgrade-mlflow:<install>` | none; runs `make e2e-upgrade MODULES=mlflow` (#373). In no default list: start it by hand. The runner frees disk first, as for `mlflow` |
| any other | none; `run.sh` runs the modules' smoke tests |

`auth_oidc.sh`, `groups.sh`, `tls_selfsigned.sh`, `kserve_domain.sh` and `hub-profile-move.sh` upgrade the Helm release, so they run only after a `helm` install. For `mlflow` and `hub`, the runner frees disk before `kind-up`.

Two ways to start it:
- **By hand**, on any branch or tag. `scopes` is a JSON list; the default is `["profiles:root-app"]`, which is what a manual run did before. `timeout` sets `E2E_TIMEOUT` (default `30m`, at most `100m`, because the job stops after 120 minutes; at most `45m` when the scopes include `upgrade:<install>` or `upgrade-mlflow:<install>`, whose job stops after 160 minutes; at most `40m` for an upgrade scope with `@flux`, which waits three times).
  ```sh
  gh workflow run e2e.yaml --ref integration/v0.2 -f scopes='["kserve:helm","kserve:root-app"]'
  ```
- **The `e2e-release` label** on a PR. It runs the default list of the PR's branch, from `hack/e2e_matrix.py`. A release PR from an `integration/v0.x` branch into `main` uses its head branch's list. A PR between integration branches uses its base branch's list. A new push re-runs it while the label is on.

| Branch | Default scopes |
|---|---|
| `main` | `profiles:helm`, `profiles:root-app`, `external-mysql:helm`, `tls:helm` |
| `integration/v0.2` | the `main` list, plus `knative`, `kserve`, `katib` and `trainer`, each in `helm` and `root-app` |
| `integration/v0.3`, `integration/v0.4` | the `integration/v0.2` list, plus `mlflow` and `hub`, each in `helm` and `root-app` |
| `integration/v0.5` | the `integration/v0.4` list, plus `katib-external-db:helm` (#167), `lite:helm` and `lite:root-app` (#205) |
| `integration/v0.5.1` | the `integration/v0.5` list, plus `kserve-jwt:helm` and `kserve-jwt:root-app` (#172) |
| `integration/v0.6` | the `integration/v0.5.1` list, plus `spark:helm` and `spark:root-app` (#206) |
| `integration/v0.6.1` | the `integration/v0.6` list, plus `upgrade:helm@flux` and `upgrade-pin:helm@flux` (#448) |
| `integration/v0.6.2` | the `integration/v0.6.1` list, plus `private:helm@flux` (#445) |

Every list has `upgrade:root-app` once.

The `setup` job checks every scope against the `MODULES` cases of `run.sh` on the tested commit. A module the branch doesn't have fails there, before any runner starts. Another base branch has no default list; start the matrix by hand.

### Knative (`knative.sh`, #156)

`run.sh` runs `knative.sh` for `MODULES=knative`. If the `kubeflow-user-example-com` namespace is missing, it applies upstream's example Profile first. It deletes its ksvc and AuthorizationPolicy on exit, even when the test fails.

## ArgoCD image cache (#250)

Some GitHub runners get `429 toomanyrequests: Data limit exceeded` from public.ecr.aws for ArgoCD's redis image. Retries can't get past a per-IP data quota. So the `kind` job in `.github/workflows/e2e.yaml` keeps the bytes of the three ArgoCD images (argocd, dex, redis) between runs with `actions/cache`.

- **Restore:** every run of the `kind` job (pull requests, `main`, nightly). `make kind-up` imports each cached image into each Kind node with `ctr images import`, then checks its digest. On a mismatch it deletes the image and pulls it. The import uses the snapshotter of the node's CRI (from `containerd config dump`, default `overlayfs`), as `kind load` does.
- **Save:** only on a push to `main`, after `make kind-up` worked, and only when every image has an entry. Pull requests never save.
- **Fallback:** a miss, a failed import or a wrong digest falls back to the pull with retries (#228). A cache problem never fails the job.
- **Off:** the `release` job (the release matrix, by hand or with the `e2e-release` label) never uses the cache. It is the release's do-not-tag proof, so it must show that the upstream registries serve every image.

The cache holds each image under its upstream reference, for the node's platform only. No image reference changes, and there is no mirror registry. The key is the month (UTC), the node platform, the sha256 of the pinned ArgoCD `install.yaml` and the sha256 of its image references (`hack/image_cache_key.sh`). A new ArgoCD pin gives a new key.

The digest check compares the image with the digest upstream served when the entry was saved. It does not ask the registry again. Upstream can rebuild a tag under the same name (the Docker official `redis` image is rebuilt when its base image changes). The month in the key makes `main` save a fresh entry from an upstream pull at least once a month. Early in a month, pull requests miss until the first `main` run saves.

To tell a cold run from a cached one, read the `make kind-up` log or the job's summary. It ends with one line:

```text
==> image cache: off (cold run); 9 pulled from the upstream registries
==> image cache: on; 9 restored from the cache, 0 pulled, 0 exported
```

On a miss, the first node pulls and exports each image, and the other nodes import that export. So a `kind` run on a pull request also tests the export and the import. Kind deletes the compressed layers after a pull (`discard_unpacked_layers = true`), and the export needs them, so the first node fetches them again with `ctr content fetch` before it exports. A miss run asks the registry for each image twice, not three times (once per node) as a cold run does. A failed fetch or export only skips the cache, and the log line says why. `IMAGE_CACHE_DIR` turns it on outside CI too; leave it unset for a normal `make kind-up`. Not yet verified end to end. Offline test: `hack/test_image_cache.sh` (run by `make rules`).

Which Kubeflow images CI could cache as well is an open investigation (#252). `make image-sizes` measures the compressed size of each e2e scope's images; the numbers and the proposed rule are in [the image size report](../../docs/decisions/2026-12-07-e2e-image-sizes.md). It needs network access and is not part of `make verify`.

## Local image cache for Kind (`KIND_CACHE=1`, #251)

`make kind-down` deletes the Kind nodes and every image in them. So each new cluster downloads many GB again. On your own laptop, you can keep those images in a local cache:

```sh
make kind-up KIND_CACHE=1
make e2e MODULES=core
make kind-down          # the cache stays
make kind-cache-down    # deletes the cache
```

It is off unless `KIND_CACHE=1`. It is for development only. Never use it for a proof run: the run that lifts "Not yet verified end to end", or any release proof. Those must show that the upstream registries serve every image. CI never uses it, and `hack/check_rules.py` (K1) keeps `KIND_CACHE` out of the chart, the modules, the golden tests, rendered output and the workflows.

How it works:
- `make kind-up` starts one `registry:2` pull-through proxy container per upstream registry, for example `keelson-cache-quay-io` for `quay.io`. The image is pinned by tag and digest, the same pin as `tests/e2e/registry.yaml`. Each proxy keeps the image bytes in a volume with the same name. Proxies and volumes survive `make kind-down`.
- In each node, it writes `/etc/containerd/certs.d/<registry>/hosts.toml`. It lists the proxy first and the upstream registry as the fallback. If a proxy is stopped or fails, containerd pulls from upstream.
- No image reference changes. Manifests keep the upstream registry, repository, tag and digest, and containerd checks every blob by digest.
- The registries are in `hack/kind_cache_registries.txt`, made from `hack/list_images.py`. After an upstream bump, `make kind-cache-registries-check` fails if the file is stale, and `make kind-cache-registries` rewrites it (both run `make chart-cache` first). A registry not in the file is pulled from upstream.
- A cache problem never fails `make kind-up`. It prints a warning, and that registry or node pulls from upstream. If no node gets the cache, the last cache line is a warning that the cache is not in use.
- The cluster config is the same with the cache on or off. The cache needs the node image to set containerd's registry `config_path` to `/etc/containerd/certs.d`. We expect this of the node images that upstream 26.10.0 pins (kind v0.33.0), but it is not yet verified end to end. `make kind-up` checks it in each node and skips the cache on a node without it. Check it by hand with `docker exec keelson-control-plane containerd config dump | grep config_path`.

To check that a cluster really pulls through the cache, look at a proxy's log. For example, after a second `make kind-up KIND_CACHE=1`, the `quay.io` proxy must show ArgoCD's pulls:

```bash
t="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; make kind-down && make kind-up KIND_CACHE=1
docker logs --since "$t" keelson-cache-quay-io 2>&1 | grep -c 'GET /v2/argoproj/argocd/'   # must be more than 0
```

The `config_path` line alone does not prove this. It shows the CRI registry setting, not the path a pull took.

To go back to a cold cluster, run `make kind-down && make kind-up` without `KIND_CACHE`. If you rerun `make kind-up` without it on a cluster made with the cache, it removes the cache files from the nodes and warns you. The images already in the nodes came through the cache, so that cluster still is not a proof.

Each `make e2e` log says whether the nodes use the cache (`hack/kind-cache-status.sh`): `image cache: off`, `image cache: ON ...` or `... pulled through it earlier`. Each node keeps a mark of a KIND_CACHE=1 run until `make kind-down`. For a proof run, set `E2E_PROOF=1`. Then `make e2e` fails unless every node is cold:

```sh
make kind-down && make kind-up && E2E_PROOF=1 make e2e MODULES=core
```

`registry:2` keeps each cached image for 7 days, then fetches it again on the next pull. Not yet verified end to end, including Podman (`KIND_EXPERIMENTAL_PROVIDER=podman`). Offline tests: `hack/test_kind_cache.sh` and `hack/test_kind_cache.py` (run by `make rules`).

After `make kind-cache-down`, a running cluster still tries each deleted proxy first and then pulls from upstream, until you rerun `make kind-up`.

## Upgrade test (#191)

`make e2e-upgrade` (`tests/e2e/upgrade.sh`) checks that a user can move from the last release to this commit without losing data:

1. It picks the newest release tag `vX.Y.Z` that is not above the chart version, and checks it out in `.cache/e2e/upgrade/<tag>`.
2. That tag's own `run.sh` installs the release and runs its smoke tests.
3. It seeds data on the old release (#236) and lists it in `seed.json`. With the `pipelines` Application, it runs upstream's `pipeline_v2_test.py run_pipeline` (a v2 run that ends `SUCCEEDED`) and records the new run's ID. With the Workspace CRD, it waits until the old smoke test's Workspace `test` and PVC `workspace-home-pvc` are deleted, applies upstream's test Workspace again and waits until the PVC is `Bound`. Both come from the tag's upstream cache. With `MODULES=mlflow` (#373), it also makes one experiment and one `FINISHED` run in each MLflow profile, through the tag's own MLflow server: a param, a metric and a small artifact. It reads the run back on the old server once, then lists it in `seed.json`, with the server version and the profile's `mlflow` PVC.
4. It records the CRDs, PVCs, Profiles and Keelson Applications in `before.json`, plus the Workspaces and the KFP runs of the profile that `seed.json` names (`GET /pipeline/apis/v2beta1/runs` with a `default-editor` token, retried for up to 300 s).
5. This commit's `run.sh` installs over it, with the tag's golden values file, the same file a user keeps. First it waits until ArgoCD works on the new chart: the root Application synced it, the Keelson components use it, and every Application was refreshed. Then it waits for Synced and Healthy.
6. It records `after.json` and compares. Then the new smoke tests run. The new `workspaces.sh` applies the same fixture and proves the kept Workspace reaches `Running`. With `MODULES=mlflow`, the compare also reads each seeded MLflow run back through the new server (`tests/e2e/lib/mlflow_upgrade.py read`). It waits up to 300 s for the Deployment `mlflow`, then picks one pod: `Ready`, not being deleted, of the newest ReplicaSet. Through that pod it retries for up to 300 s. It fails unless the run has the same ID, experiment, status, param and metric, is still `active` in an `active` experiment, the run's own artifact list has the file with its size, and the file has the same bytes. It also fails unless that pod runs the MLflow version of this commit's pin (`source.helm.version` in `charts/keelson/modules/mlflow.yaml`; MLflow's chart and app versions are the same), the Application `mlflow-<profile>` is synced to it, and the version before the upgrade is known. It logs the versions and the pod (name and UID) before and after, for example `mlflow version: kubeflow-user-example-com: 3.18.1 before, 3.19.0 after, expected 3.19.0 (upgraded)`. The same version on both sides passes when it is the pin: this commit did not move MLflow.

The compare fails on a CRD, PVC, Profile, Workspace or KFP run that is gone or has a new UID (a run's UID is its run ID). It fails on a PVC with a new `volumeName`, a Workspace with a new home volume, and a finished run with a new `state`. It fails when an object of `seed.json` is not in `before.json`, so it can't pass with nothing seeded. A new UID means the object was deleted and made again, so its data is gone. It also fails on an Application that is gone, unless `docs/upgrade.md` has a ``Removed Application `<name>` `` line under `### Unreleased` or under a newer release's notes. A PVC that was already being deleted before the upgrade, and any new object, are only listed.

```sh
make kind-up && E2E_INSTALL=root-app E2E_UPGRADE_FROM=v0.1.0-alpha.1 make e2e-upgrade MODULES=profiles
```

| Variable | Default | Meaning |
|---|---|---|
| `E2E_UPGRADE_FROM` | newest final tag | The tag to upgrade from. A prerelease is used only when you name it. With no tag, the test fails. |
| `E2E_INSTALL` | `helm` | The same mode for both installs. |
| `E2E_SETTLE_TIMEOUT` | `20m` | How long to wait until ArgoCD works on the new chart (step 5), in whole minutes. One budget for all of the step. |

Limits:
- Under ArgoCD the old release comes from its Git tag, not from `ghcr.io`. That test does not prove that the published chart can be pulled. Under Flux it comes from `ghcr.io`.
- ArgoCD and its health checks come from this commit's `make kind-up`. A user upgrades ArgoCD first too (step 2 of [the upgrade guide](../../docs/upgrade.md), #187).
- The old release runs with its own harness, bugs included. If it fails, pick another tag.
- `MODULES` is `profiles` (the default), `core` or `mlflow`. The tag's `run.sh` must have that `MODULES` value and its golden values file, or the test stops before it installs anything.
- With `mlflow`, the read-back is the proof that MLflow's database migration finished. The test does not try a downgrade or a restore, nor an external database. Set `E2E_TIMEOUT=45m`: the MLflow image is large.
- An `upgrade-mlflow` run pulls both MLflow `-full` images (the old pin and the new one) next to Kubeflow, so a full disk (`DiskPressure`, evicted pods, `ImagePullBackOff`) is a likely cause of a failure. Check the node conditions and events first. Such a failure is not a finding against the MLflow upgrade (#367).
- On a Kind cluster, it pre-pulls the old release's test Workspace image into the worker nodes before the old install, because that release's `workspaces.sh` allows only 180s of `Error` (#276). It does this in CI too, whatever `KIND_UP_WORKSPACE_IMAGES` says: the release matrix's upgrade scopes pull about 2.4 GiB there, one copy more than the test alone pulls. A failed pull only warns.

The data check (#236) is not yet verified end to end. It checks that the run and the volume are kept, not the files in the volume. The MLflow read-back (#373) passes in CI in both install modes, on SQLite ([verification ledger](../../docs/verification.md)):

```sh
make kind-up && E2E_TIMEOUT=45m make e2e-upgrade MODULES=mlflow
gh workflow run e2e.yaml --ref <branch> -f scopes='["upgrade-mlflow:helm","upgrade-mlflow:root-app"]' -f timeout=45m
```

### Under Flux (#448)

With `E2E_ENGINE=flux` the test differs in these points:

- **The old release comes from its registry.** Step 2 runs `helm upgrade --install keelson oci://<registry path of the tag's values.yaml> --version <tag>` with the tag's `tests/golden/profiles/values.yaml` and `--set gitops.engine=flux`. No old smoke tests run. It fails when the tag has no Flux engine.
- **The old side is proven before the upgrade.** The Helm release must have the chart version of the tag, and `engine_converged` must hold for that version, its registry URL and the old upstream tag. A `--set` that did not take effect cannot give a green run.
- **The snapshot is wider.** It also holds every Deployment, StatefulSet, DaemonSet and Namespace, the Flux objects, and the objects of the Helm release `keelson-profiles-access`. Each of these kinds, and each kind the compare already keeps, must keep its UID, and `before.json` must have at least one of each, so the compare cannot pass on an empty list. Of the Flux objects, only Kustomizations and HelmReleases must keep their UID. The sources (`GitRepository`, `OCIRepository`) are replaced by an upgrade, and the compare only lists that.
- **Step 5 settles on Flux.** `engine_settle` waits for the new sources. After the Ready wait, the compare first checks `engine_converged` for the chart under test and logs each object's revision.
- **Step 7, the way back.** `helm upgrade` to the old chart version with the old values, as in `docs/operations/failed-upgrade.md`. It settles on the old sources first, waits for `engine_converged`, then writes `back.json` and compares it with `before.json`. The way back starts from a finished upgrade.
- **The seeded Workspace stays for the way back.** `upgrade.sh` sets `KEELSON_WORKSPACE_KEEP=1` for step 5, so `workspaces.sh` does not delete the Workspace `test` and its PVC on exit. The compare after the way back excuses nothing: these objects must have their UID and volume. It does not check that the Workspace is Running again, and it reads no file from the volume.
- **`E2E_UPGRADE_FROM_REF`** (the `upgrade-pin` scope) puts the old side on another upstream tag, so the upgrade also replaces the upstream `GitRepository`. The values schema allows only final tags, so the two commands that install the old chart with this tag pass `--skip-schema-validation`: the first install and the way back. The chart under test never gets the flag, and `upgrade:helm@flux` never uses it. The compare of the upgrade then fails unless a Deployment has another image (`--images changed`), and the compare of the way back fails on any workload whose images differ from `before.json` (`--images same`). The variable is refused with another engine.
- **Waits.** Three waits of `E2E_TIMEOUT` each (whole minutes), and three settle steps.
- Only `MODULES=profiles` is ported. `core` and `mlflow` are refused at the start.

```sh
KEELSON_ENGINE=flux make kind-up && E2E_ENGINE=flux make e2e-upgrade MODULES=profiles
gh workflow run e2e.yaml --ref <branch> -f scopes='["upgrade:helm@flux","upgrade-pin:helm@flux"]' -f timeout=40m
```

On failure or timeout, the release matrix uploads `seed.json`, `before.json`, `after.json` and the old release's diagnostics. The upgrade passes in CI through the root Application, and with `helm` for `upgrade-mlflow`. The upload on a failure, and the `profiles` upgrade with `helm`, are not yet verified end to end.

## When it fails

`run.sh` exits non-zero and writes diagnostics to `.cache/e2e/diagnostics/`: Application status, pods that aren't running, events, and Dex, oauth2-proxy and engine controller logs. It also writes `dashboard-istio-proxy.log`, the sidecar log of the dashboard pod, for a 503 from the dashboard (#391). For gateway denials (#139) it also writes `istio-pods.txt`, `istiod.log`, `istio-ingressgateway.log` and `gateway-stats-<pod>.txt` (Envoy `rbac` counters; Istio does not expose `jwt_authn` or `ext_authz` filter stats by default). In CI they are uploaded as the `e2e-diagnostics` artifact (`e2e-diagnostics-<scope>` in the release matrix, with `:` as `-`, for example `e2e-diagnostics-upgrade-root-app`). For `external-mysql` and `katib-external-db` it also writes the `e2e-db` pods, events and MySQL logs (`e2e-db-*`). For `hub-external-db` it writes `e2e-db-pods.yaml`, `e2e-db-postgres.log`, `model-registry.log` and `model-catalog.log`. For `kserve` and `kserve-jwt` it writes `kserve-controller.log` and `kserve-controller-previous.log` (the KServe controller), `inferenceservices.yaml`, `kserve-pods.txt` and `knative-controller.log` (#265). Warning events about OOM kills (`SystemOOM`, `OOMKilling`), evictions and back-offs are printed to the job log under a `Warning events` header (#234). A green `external-mysql` run also logs the MySQL restart count after the smoke tests. Not yet verified end to end.

`make kind-up` writes diagnostics too (#145). When a `kubectl rollout status` fails, it prints `kubectl describe` for that workload and its pods, the namespace's events and the last 50 events of the cluster. It writes them to `.cache/e2e/diagnostics/kind-up/`. If it can't write there, it writes to a temporary directory and says which one. Then it fails as before. CI uploads them in the same `e2e-diagnostics` artifact. Offline test: `hack/test_kind_up_diagnostics.sh` (run by `make rules`).

`dashboard.py` retries `GET /api/workgroup/env-info` up to 5 times, 5 seconds apart, but only for `403 RBAC: access denied`. A retry is never silent: it prints a `WARN` line and a GitHub `::warning` annotation, and the final JSON line has `env-info-tries`. If the warning shows in 3 or more runs, open a product issue (see #139); the retry is not the fix. Unit test: `tests/e2e/test_dashboard_retry.py` (run by `make rules`).

`dex-login.sh` runs upstream's `dex_login_test.py` once, with no retry, after two gates. First, `kubectl rollout status deploy/dex` (120 s): upstream's test needs 2 Ready Dex pods. Second, after the gateway port-forward, `wait_gateway_dex_jwks` waits up to 150 s until every gateway pod's Envoy config holds every key id from `/dex/keys`; it logs one `gateway JWKS (#265)` line, and on a timeout it warns and runs the login anyway. When the login fails with `401` on the last hop after the login POST, the job log gets a `Dex login diagnostics (#265)` group of at most 100 lines; why and what it holds are in `tests/e2e/lib/dex_login.sh`. Unit test: `tests/e2e/test_dex_login.sh` (run by `make rules`); not yet verified end to end ([#265](https://github.com/abhishekpcnair/keelson/issues/265)).

## Add a smoke test for a module

1. Write `tests/e2e/<name>.sh`. Start it with `set -euo pipefail`, and `source` `lib.sh` for `log`, `fail`, `py`, `upstream_dir` and `port_forward_gateway`.
2. Set `smokeTest: tests/e2e/<name>.sh` in `charts/keelson/modules/<module>.yaml`. If the module has nothing to test beyond Healthy, use `smokeTest: none` with a comment that gives the reason.

Tests run after every Application is Healthy, in module wave order. A path shared by several modules runs once.

Prefer running upstream's own test from `.cache/upstream/<tag>/tests/` over writing a copy. `dex-login.sh` does this with `dex_login_test.py`. It needs something serving `/` behind the gateway, so the dashboard module wires it (#7): `tests/e2e/dashboard.sh` runs it first, then `dashboard.py`. Without the dashboard, core uses `auth-redirect.sh`. With the dashboard, `auth-redirect.sh` also requires oauth2-proxy's sign-in page on `GET /`.

`auth-redirect.sh` applies a test-only route, `tests/e2e/fixtures/protected-route.yaml`, and deletes it at the end. Core has no workload at `/`, and Envoy skips `ext_authz` for a request that matches no route, so the gateway answers `403 RBAC: access denied` there (#106). The route sends `/keelson-e2e/` to the Dex Service. Dex cannot return oauth2-proxy's sign-in form, so the form on that path proves that `ext_authz` answered. That gives a protected path that `ext_authz` checks.

## Component Applications and the in-cluster registry

A component Application (`keelson-profiles`) pulls this chart from `keelson.selfSource`. The chart under test is not published. So `MODULES=profiles` uses the same in-cluster registry as the root-Application mode (`tests/e2e/registry.yaml`, upstream `registry` image pinned by digest, `lib/root-app.sh`):
1. `e2e_registry_push` starts the registry, packages the chart at an exact pre-release version (`<version>-e2e.<unix-time>.g<commit>`) and pushes it.
2. It ends with `engine_register_registry`. For ArgoCD that creates the repository Secret for the registry. Only the harness makes this Secret. The chart never renders it.
3. The helm mode passes the arguments that `engine_self_source_args` prints: `--set keelson.selfSource.repoURL=… --set keelson.selfSource.targetRevision=…`. The root-Application mode puts the same override in the root Application's values.

The override exists only in the harness. No chart default or golden scenario sets `keelson.selfSource`, and `check_rules.py` is unchanged.

CI runs `profiles` on `main`, nightly (only when the repository variable `NIGHTLY_E2E` is `true`), and on PRs that change the profiles component, the component engine (`source.type: keelson`), the e2e harness or its workflow. Other PRs run `core`.
