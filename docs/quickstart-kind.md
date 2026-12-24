# Quickstart: Keelson on Kind

Install Keelson on a Kind cluster on your laptop, with one command.

You get the **core** modules (cert-manager, Istio, oauth2-proxy, Dex and the Kubeflow namespaces and roles), the **dashboard**,
**workspaces** and **pipelines** modules. That is 14 ArgoCD Applications.
See [What is not here yet](#what-is-not-here-yet).

Use Kind for trying Keelson and for development only. For a real cluster, see the [AKS guide](guides/aks.md).

## Before you start

You need these tools on your `PATH`:

| Tool | Version |
|---|---|
| Docker (or Podman) | Running. For Podman, set `KIND_EXPERIMENTAL_PROVIDER=podman`. |
| `kind` | v0.33.0 or newer |
| `kubectl` | v1.37.0 is the version CI uses. Stay within one minor version of it. |
| `helm` | v4.x |
| `git`, `make` | Any recent version |
| `curl` | 7.71.0 or later (kind-up uses `--retry-all-errors`) |
| `python3` | Any recent version, with the `venv` module (Debian and Ubuntu: `python3-venv`) and network access for `pip`. `make e2e` and `make demo` make virtual environments. |

The scripts never download tools and never use `sudo`.

Plan for RAM. This install needs about 16 GB for Docker: Pipelines alone needs about 3.5 GiB of RAM and 35 GB of disk.
CI runs it on a runner with 16 GB RAM and 4 CPUs.
On a smaller machine, see [Smaller machines: the lite profile](#smaller-machines-the-lite-profile).
On Linux, `make kind-up` stops when the inotify limits are below upstream's values (`fs.inotify.max_user_instances=2280`, `fs.inotify.max_user_watches=1255360`) and prints the `sysctl` commands. Below them, `istio-cni-node` crash-loops and the install never gets Healthy.

On Kind, oauth2-proxy also runs `docker.io/bitnamisecure/kubectl:latest` (upstream's `cluster-jwks-proxy`). Upstream does not pin that tag, and the release SBOMs do not cover it.

## 1. Get the code

```sh
git clone https://github.com/abhishekpcnair/keelson.git
cd keelson
```

## 2. Check your machine

```sh
make doctor
```

It changes nothing, needs no cluster and takes a few seconds. It prints one line per check, and a `fix:` line under each problem:

```text
ok    kind v0.33.0 (upstream uses v0.33.0)
warn  docker memory 8 GB, below the 16 GB a full install needs (make e2e MODULES=core needs less)
      fix: give docker more memory (Docker Desktop: Settings, Resources; WSL: see the .wslconfig snippet below)
FAIL  inotify instances=128 watches=128412, below upstream's 2280 and 1255360: istio-cni-node crash-loops
      fix: sudo sysctl -w fs.inotify.max_user_instances=2280 fs.inotify.max_user_watches=1255360
```

It checks kind, kubectl, helm, git, curl, python3 and `sha256sum` (or `shasum`), and their versions where it matters. It also checks that Docker or Podman runs, the memory Docker has (16 GB),
the free disk under Docker's data root (35 GB), that port 8080 is free, and the inotify limits.
Fix every `FAIL` before step 3. A `FAIL` makes it exit with an error. A `warn` does not: a smaller install, such as `make e2e MODULES=core`, can still work.
`make kind-up` runs `make doctor` first and stops on a `FAIL`. `KIND_UP_ALLOW_LOW_INOTIFY=1` turns the inotify `FAIL` into a `warn` in both.
From `make kind-up`, a missing Python `venv` module is a `warn`, because only `make e2e` needs it.
`make kind-up` fetches the upstream cache before doctor runs, so a missing `git`, `python3` or PyYAML shows a plain error there. Run `make doctor` on its own first.

On WSL, `make doctor` also prints a `.wslconfig` memory setting and an `/etc/sysctl.d/99-keelson.conf` file.
Use them: `sysctl -w` is lost after `wsl --shutdown`. The WSL output is not yet verified end to end.

## 3. Run the demo

```sh
make demo
```

This is the whole install. It creates the cluster, installs Keelson, waits until every Application is Healthy,
then starts a notebook and runs one sample pipeline. It keeps both, so you have something to look at.
While it waits, it prints how many Applications are Healthy and the time so far.
It ends with a banner like this:

```text
  Open      http://localhost:8080
  Log in    user@example.com / 12341234   (static Kind user; never use it on a shared cluster)
  Notebook  http://localhost:8080/workspaces/  namespace kubeflow-user-example-com, workspace "test"
  Run       http://localhost:8080/pipeline/#/runs  experiment "v2-pipeline-test"
```

Open the URL. oauth2-proxy sends you to the Dex login page. Log in with the static user from the banner.
This user is for Kind and development only. To use your own identity provider, see [Authentication](configuration/authentication.md).

You can run `make demo` again safely. Each run adds one pipeline run.
`make demo` stops if the cluster already has Keelson from another install: a Helm install from `make e2e`, or the
`keelson` Application from [Install Keelson](#install-keelson). Run `make kind-down` first. The same holds the other way: run `make kind-down`
before `make e2e` on a cluster that `make demo` made.
If it fails, the message says which step failed. [What `make demo` does](#what-make-demo-does) lists each step,
so you can look at that part or run the rest by hand.

## 4. Stop and clean up

`make demo` leaves a port-forward to the gateway on `localhost:8080` running in the background. It holds port 8080, so stop it before `make e2e`:

```sh
make demo-stop
```

The cluster stays. Delete it:

```sh
make kind-down
```

## What `make demo` does

These are the steps of `make demo` ([`hack/demo.sh`](https://github.com/abhishekpcnair/keelson/blob/main/hack/demo.sh)), so you can see each part or run it by hand.
One step differs: `make demo` installs your local folder, and the steps below install from GitHub (see [Install Keelson](#install-keelson)).
Use them on a new cluster. Don't mix them with `make demo` or `make e2e` on one cluster.
Run them from the repository folder.

### Create the cluster

```sh
make kind-up
kubectl config use-context kind-keelson
```

This creates a Kind cluster named `keelson` with 1 control-plane node and 2 workers.
It installs ArgoCD `v3.6.7`, metrics-server, and the ArgoCD health checks that Keelson needs.
The kubectl context is `kind-keelson`.
The first run also fetches the upstream Kubeflow manifests into `.cache/upstream/`.
It pulls the ArgoCD images inside each Kind node first, one at a time, and retries each pull for a few minutes when a registry limits pulls.
It sets ArgoCD's image pull policy to `IfNotPresent`, so the cluster uses the pulled images. Not yet verified end to end.
It also pulls the notebook image of the test Workspace ([Start a workspace](#start-a-workspace)) into each worker node: about 1.2 GiB per worker, 2.4 GiB in total.
Set `KIND_UP_WORKSPACE_IMAGES=0` to skip this pull. Not yet verified end to end.
If a rollout fails, `make kind-up` prints what went wrong and saves it to `.cache/e2e/diagnostics/kind-up/`.
If a command prints an error code such as `KSN-001`, look it up in [Error codes](troubleshooting/codes.md).
When the cluster already exists, `make kind-up` does not switch the context, so the second command does it.

### Install Keelson

Install through a root Application. This is one ArgoCD Application that renders the Keelson chart.
ArgoCD then creates the module Applications in sync-wave order, so Istio is ready before the Kubeflow pods start
([ArgoCD setup](argocd.md#install-with-a-root-application-recommended)).

ArgoCD reads the chart from GitHub, not from your folder. Pin the commit it reads to the one you cloned:

```sh
REV="$(git rev-parse HEAD)"
git branch -r --contains "$REV"   # prints a remote branch when GitHub has this commit
```

A local commit or a fork's commit does not resolve, and local changes in your folder are not used.
To try local changes, use `make demo` or `make e2e`: they install your folder through a registry inside the cluster, or with Helm.
You can use another commit SHA or a release tag, but never a branch: a branch moves, and your install then changes without you.
This page describes the chart on `main`; an older release can have fewer modules.

```sh
kubectl apply -f - <<EOF
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: keelson
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/abhishekpcnair/keelson
    path: charts/keelson
    targetRevision: $REV
    helm:
      valuesObject:
        platform: kind
  destination:
    server: https://kubernetes.default.svc
    namespace: argocd
  syncPolicy:
    automated: { prune: true, selfHeal: true }
EOF
```

`platform: kind` selects the Kind overlays of the upstream manifests. Every other value has its default.

CI installs through a root Application on every push to `main`, with the chart from a registry inside the cluster
(`E2E_INSTALL=root-app`, see [`tests/e2e/README.md`](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/README.md)).
`make demo` installs the same way: your local folder through that registry, with [`tests/golden/kind-core/values.yaml`](https://github.com/abhishekpcnair/keelson/blob/main/tests/golden/kind-core/values.yaml), as a root Application named `keelson-root`.
A plain `helm upgrade --install` of the chart can start Pipelines pods before Istio is ready ([Istio sidecar](modules/pipelines.md#istio-sidecar)); its status is in the [verification ledger](verification.md).

### Wait until the Applications are Healthy

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson -w
```

`-w` prints each change. Press Ctrl-C when all 14 Applications show `Synced` and `Healthy`.
They appear wave by wave, so the list is shorter at first. `istio` can show `Degraded` for a short time while it starts.
The root Application `keelson` has no `part-of` label, so it is not in the list. It shows `Healthy` when all 14 are Healthy.
This needs the health check that `make kind-up` installs ([ArgoCD setup](argocd.md#apply-the-health-checks)).
Use the full name `applications.argoproj.io`: Pipelines installs a second `Application` kind (`applications.app.k8s.io`), and plain `applications` can pick that one.

`make status` shows the same list by sync wave, with an [error code](troubleshooting/codes.md#check-an-install-make-status) for each known problem. It only reads from the cluster.

### Open the dashboard

Forward the Istio gateway to your machine. It keeps its terminal busy, so run the next steps in a second terminal:

```sh
kubectl port-forward -n istio-system svc/istio-ingressgateway 8080:80
```

Open `http://localhost:8080` and log in as `user@example.com` with password `12341234`.
The Kubeflow central dashboard opens. CI checks this login and the dashboard on every run.
If you turn the dashboard module off, there is no web app at `/`, and the gateway answers `403 RBAC: access denied`.
A new user has no namespace yet. The next step makes one.

### Make a profile namespace

Run this step and the next two in one shell: they use `$TAG`.
Kubeflow gives each user a namespace through a `Profile`. On a git checkout, use upstream's test Profile.
It makes `kubeflow-user-example-com`, owned by `user@example.com`:

```sh
TAG="$(make -s print-tag)"   # the pinned Kubeflow release, for example 26.10.0
kubectl apply -k ".cache/upstream/$TAG/common/user-namespace/base"
kubectl -n kubeflow-user-example-com get serviceaccount default-editor
```

The last command fails until the profile controller has made the namespace; run it again after a few seconds.
Reload the dashboard: it now shows the namespace. On a real cluster you list profiles in the `profiles` value ([Profiles](configuration/profiles.md)).

### Start a workspace

Workspaces (Notebooks v2) run in a profile namespace. Start upstream's test Workspace, a JupyterLab:

```sh
kubectl apply -f ".cache/upstream/$TAG/tests/workspace.test.kubeflow-user-example-com.yaml"
kubectl -n kubeflow-user-example-com get workspace test -o jsonpath='{.status.state}{"\n"}'
```

Run the second command until it prints `Running`. After `make kind-up` the image is already on the workers.
It can still show `Error` for a short time while JupyterLab starts and the readiness probe fails.
If you skipped the pre-pull (`KIND_UP_WORKSPACE_IMAGES=0`), it can also show `Error` while the image pulls.
`make e2e` counts both as still starting and waits up to 15 minutes. Not yet verified end to end.
If it stays `Error` longer, see [Workspaces](modules/workspaces.md).
Open it from `http://localhost:8080/workspaces/`. Delete it when you are done:

```sh
kubectl delete -f ".cache/upstream/$TAG/tests/workspace.test.kubeflow-user-example-com.yaml"
```

### Run a sample pipeline

Run upstream's pipeline test in the profile namespace. It uses the KFP SDK version that upstream's CI pins,
and it needs the port-forward on `localhost:8080`:

```sh
kubectl -n kubeflow-user-example-com get secret mlpipeline-minio-artifact   # run again until it succeeds
python3 -m venv .cache/kfp-venv
.cache/kfp-venv/bin/pip install "kfp==2.18.0" "kfp-kubernetes==2.18.0"
TOKEN="$(kubectl -n kubeflow-user-example-com create token default-editor)"
.cache/kfp-venv/bin/python ".cache/upstream/$TAG/tests/pipeline_v2_test.py" run_pipeline "$TOKEN" kubeflow-user-example-com \
  && echo "pipeline run succeeded"
```

The first command checks for the object-store Secret that Pipelines gives each profile.
The test submits a small v2 pipeline and waits up to about 5 minutes for the run.
It prints `pipeline run succeeded` when the run succeeds; otherwise it exits with an error.
The run shows at `http://localhost:8080/pipeline/`. If `/pipeline` returns `503`, see [Istio sidecar](modules/pipelines.md#istio-sidecar).
The bundled MySQL and SeaweedFS of Pipelines are for evaluation only ([Pipelines](modules/pipelines.md)).

## Run the checks

`make e2e` installs your local folder, waits for the Applications and runs the smoke test of each module.
It is for working on Keelson ([`tests/e2e/README.md`](https://github.com/abhishekpcnair/keelson/blob/main/tests/e2e/README.md)):

```sh
make kind-up
make e2e MODULES=core
```

If a check fails, it writes logs to `.cache/e2e/diagnostics/`.

### Running `make e2e` after the manual path or `make demo`

`make e2e` needs port 8080, and it cannot take over Applications that a root Application made.
Free the port: press Ctrl-C on your port-forward, or run `make demo-stop`.
Then start from a new cluster: `make kind-down`, then `make kind-up`.
Otherwise `make e2e` fails with "port-forward exited", or its Helm install fails.

Add `KEEP=1` to keep the gateway port-forward open after the checks pass:

```sh
KEEP=1 make e2e MODULES=core
```

The script prints the URL to open. With `domain` set, as in `MODULES=tls`, the Gateway serves only that domain.
Add the printed line to your hosts file, then open `https://kubeflow.test:8080/`. Or use the printed `curl` line,
which needs no hosts change:

```sh
curl -k --connect-to ::127.0.0.1:8080 https://kubeflow.test:8080/
```

This is not yet verified end to end.

If a check fails, the script writes logs to `.cache/e2e/diagnostics/`.

## Try it with Flux

Flux support is experimental, and `make demo` needs ArgoCD. On a new Kind cluster, this installs your local folder with Flux and runs the core checks:

```sh
KEELSON_ENGINE=flux make kind-up
E2E_ENGINE=flux make e2e MODULES=core
```

CI runs the same two commands. To install by hand, and to see what works, read [Flux setup](flux.md).

## Smaller machines: the lite profile

The lite profile is for smaller machines, such as a laptop or WSL, where the VM gets half of the host's RAM
by default. Memory is not yet measured, so this page does not yet say how much RAM it needs (see
[Memory](#memory) below).

It leaves out one module: Pipelines. `make demo` has no lite option yet, because its last step runs a pipeline.
Use the manual path in [What `make demo` does](#what-make-demo-does) or `make e2e` below.
[Run a sample pipeline](#run-a-sample-pipeline) does not apply.

For the manual path, add `modules.pipelines.enabled: false` to the values in [Install Keelson](#install-keelson):

```yaml
      valuesObject:
        platform: kind
        modules:
          pipelines:
            enabled: false
```

Then follow the steps through [Start a workspace](#start-a-workspace). The wait shows 13 Applications, not 14.
[Make a profile namespace](#make-a-profile-namespace) still makes the profile by hand.

To run the checks in one command instead:

```sh
make e2e MODULES=lite
```

Run it on a new cluster, not after the manual path. If you already installed Keelson, run `make kind-down` and
`make kind-up` first, and stop the port-forward on port 8080. See
[Running `make e2e` after the manual path or `make demo`](#running-make-e2e-after-the-manual-path-or-make-demo).

`make e2e MODULES=lite` does not install the values above. It installs
[`tests/golden/kind-lite/values.yaml`](https://github.com/abhishekpcnair/keelson/blob/main/tests/golden/kind-lite/values.yaml): the same Pipelines setting, plus
the profile `kubeflow-user-example-com` through the `profiles` value and an e2e label on profile namespaces.
The CI release matrix on `integration/v0.5` runs that file too. After the smoke tests pass, it logs `kubectl top nodes` and the summed pod memory (`kubectl top pods -A --sum`).

### Memory

Not yet measured. This page will give the measured figures, with the date and the run, once there is a
green `lite` run in CI and a run on an 8 to 12 GB WSL machine. Until then, there is no estimate here.

### Known limit

The dashboard menu still shows the Pipelines entries, and they open an error page. Ignore them.
[#216](https://github.com/abhishekpcnair/keelson/issues/216) (planned, opt-in) may hide menu entries of
disabled modules.

The lite profile passes in the CI release matrix, by `helm install` and through the root Application. Its memory figure is not yet verified end to end.

## Clean up

```sh
make kind-down
```

This deletes the Kind cluster.

## What is not here yet

The Kind install above leaves these modules off. They install nothing until you turn them on in your values file:

- Knative and KServe: [Knative](modules/knative.md), [KServe](modules/kserve.md)
- Katib: [Katib](modules/katib.md)
- Trainer: [Trainer](modules/trainer.md)
- Spark Operator: [Spark Operator](modules/spark.md)
- MLflow: [MLflow](modules/mlflow.md) (each profile opts in)
- Hub (Model Registry and Model Catalog): [Hub](modules/hub.md)

These are not available:

| Part | Status |
|---|---|
| A copy of artifacts to a remote object store | Deferred: a second proof gate waits for upstream `27.03` ([roadmap](roadmap.md#v04-proof-and-day-2-safety), [ADR 0007](adr/0007-external-object-store.md), [#38](https://github.com/abhishekpcnair/keelson/issues/38)) |
| PostgreSQL for Pipelines | Waits for upstream ([design 0001, §3](design/0001-architecture.md#3-goals-and-non-goals), [#40](https://github.com/abhishekpcnair/keelson/issues/40)) |
| Airflow, Keycloak, Authentik | Non-goals ([roadmap](roadmap.md#v10-definition)) |
