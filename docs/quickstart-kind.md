# Quickstart: Keelson on Kind

Install Keelson on a Kind cluster on your laptop.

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
On Linux, `make kind-up` stops when the inotify limits are below upstream's values (`fs.inotify.max_user_instances=2280`, `fs.inotify.max_user_watches=1255360`) and prints the `sysctl` commands. Below them, `istio-cni-node` crash-loops and the install never gets Healthy.

On Kind, oauth2-proxy also runs `docker.io/bitnamisecure/kubectl:latest` (upstream's `cluster-jwks-proxy`). Upstream does not pin that tag, and the release SBOMs do not cover it.

## The short way: `make demo`

After step 1, one command does steps 2 to 8 for you:

```sh
make demo
```

It runs `make kind-up` and switches to the `kind-keelson` context. It installs Keelson from your folder through a root
Application, as `E2E_INSTALL=root-app make e2e` does, and prints how many Applications are Healthy while it waits.
Then it makes upstream's test profile, starts the test Workspace and runs one sample pipeline. It keeps them.
At the end it leaves a gateway port-forward on `localhost:8080` running in the background, and prints the URL,
the login and where the notebook and the run are. You can run it again safely. Each run adds one pipeline run.

Stop the port-forward with `make demo-stop`. The cluster stays until `make kind-down`.
The port-forward holds port 8080, so run `make demo-stop` before `make e2e` or step 5.
`make demo` stops if the cluster already has Keelson from another install: a Helm install from `make e2e`, or the
`keelson` Application from step 3. Run `make kind-down` first. The same holds the other way: run `make kind-down`
before `make e2e` on a cluster that `make demo` made.

`make demo` is not yet verified end to end.

## 1. Get the code

```sh
git clone https://github.com/abhishekpcnair/keelson.git
cd keelson
```

Check your machine. Fix every `FAIL` before step 2:

```sh
make doctor
```

It needs no cluster and takes a few seconds.
It changes nothing. It prints one line per check, and a `fix:` line under each problem:

```text
ok    kind v0.33.0 (upstream uses v0.33.0)
warn  docker memory 8 GB, below the 16 GB a full install needs (make e2e MODULES=core needs less)
      fix: give docker more memory (Docker Desktop: Settings, Resources; WSL: see the .wslconfig snippet below)
FAIL  inotify instances=128 watches=128412, below upstream's 2280 and 1255360: istio-cni-node crash-loops
      fix: sudo sysctl -w fs.inotify.max_user_instances=2280 fs.inotify.max_user_watches=1255360
```

It checks kind, kubectl, helm, git, curl, python3 and `sha256sum` (or `shasum`), and their versions where it matters. It also checks that Docker or Podman runs, the memory Docker has (16 GB),
the free disk under Docker's data root (35 GB), that port 8080 is free, and the inotify limits.
A `FAIL` makes it exit with an error. A `warn` does not: a smaller install, such as `make e2e MODULES=core`, can still work.
`make kind-up` runs `make doctor` first and stops on a `FAIL`. `KIND_UP_ALLOW_LOW_INOTIFY=1` turns the inotify `FAIL` into a `warn` in both.
From `make kind-up`, a missing Python `venv` module is a `warn`, because only `make e2e` needs it.
`make kind-up` fetches the upstream cache before doctor runs, so a missing `git`, `python3` or PyYAML shows a plain error there. Run `make doctor` on its own first.

On WSL, `make doctor` also prints a `.wslconfig` memory setting and an `/etc/sysctl.d/99-keelson.conf` file.
Use them: `sysctl -w` is lost after `wsl --shutdown`. The WSL output is not yet verified end to end.

## 2. Create the cluster

```sh
make kind-up
```

This creates a Kind cluster named `keelson` with 1 control-plane node and 2 workers.
It installs ArgoCD `v3.6.2`, metrics-server, and the ArgoCD health checks that Keelson needs.
The kubectl context is `kind-keelson`.
It pulls the ArgoCD images inside each Kind node first, one at a time, and retries each pull for a few minutes when a registry limits pulls.
It sets ArgoCD's image pull policy to `IfNotPresent`, so the cluster uses the pulled images. Not yet verified end to end.
If a rollout fails, `make kind-up` prints what went wrong and saves it to `.cache/e2e/diagnostics/kind-up/`.
If a command prints an error code such as `KSN-001`, look it up in [Error codes](troubleshooting/codes.md).
When the cluster already exists, `make kind-up` does not switch the context. Switch it yourself, so that the next steps use this cluster:

```sh
kubectl config use-context kind-keelson
```

The first run fetches the upstream Kubeflow manifests into `.cache/upstream/`. You can run the command again safely.

## 3. Install Keelson

Install through a root Application. A root Application is one ArgoCD Application that renders the Keelson chart.
ArgoCD then creates the module Applications in sync-wave order, so Istio is ready before the Kubeflow pods start
([ArgoCD setup](argocd.md#install-with-a-root-application-recommended)).

ArgoCD reads the chart from GitHub, not from your folder. Choose the Keelson commit it reads. This takes the commit you cloned:

```sh
REV="$(git rev-parse HEAD)"   # the commit SHA of your clone
```

The commit must be on GitHub in this repository. A local commit or a fork's commit does not resolve.
`git branch -r --contains "$REV"` prints a remote branch when it is there.
You can choose another commit SHA or a release tag, but never a branch: a branch moves, and the install then changes
without you. This page describes the chart on `main`; an older release can have fewer modules.
Local changes in your folder are not used. To try them, use [`make e2e`](#run-the-checks-in-one-command).

Apply the root Application:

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
ArgoCD then installs Kubeflow from the pinned upstream release.

This install with a git source is not yet verified end to end. CI tests an equivalent root Application with the chart
from a registry inside the cluster (`E2E_INSTALL=root-app`, see [`tests/e2e/README.md`](../tests/e2e/README.md)).

### Alternative: plain Helm

You can also install the chart straight from your folder:

```sh
helm upgrade --install keelson charts/keelson -n argocd -f tests/golden/kind-core/values.yaml
```

The kind-core values also add an e2e test label to profile namespaces.
Helm then creates every Application at once, and the sync waves do not order them.
Some Pipelines pods can start before Istio is ready, and `/pipeline` then returns `503`.
The fix is a restart of those Deployments, see [Istio sidecar](modules/pipelines.md#istio-sidecar).

## 4. Wait until the Applications are Healthy

```sh
kubectl -n argocd get applications.argoproj.io -l app.kubernetes.io/part-of=keelson
```

Run it again every minute. Wait until all 14 Applications show `Synced` and `Healthy`.
With the root Application they appear wave by wave, so the list is shorter at first.
The root Application `keelson` itself has no `part-of` label and is not in this list. It shows `Healthy` when all 14 are Healthy (this needs the health check from `make kind-up`, see [ArgoCD setup](argocd.md#apply-the-health-checks)).
Use the full name `applications.argoproj.io`: Pipelines installs a second `Application` kind (`applications.app.k8s.io`), and plain `applications` can pick that one.
The core modules are in [`docs/modules/core.md`](modules/core.md). The dashboard is in [`docs/modules/dashboard.md`](modules/dashboard.md), Workspaces in [`docs/modules/workspaces.md`](modules/workspaces.md) and Pipelines in [`docs/modules/pipelines.md`](modules/pipelines.md).

`istio` can show `Degraded` for a short time while it starts. This is normal.
After a plain Helm install, `/pipeline` can return `503` later. See [Istio sidecar](modules/pipelines.md#istio-sidecar).

## 5. Open the dashboard

Forward the Istio gateway to your machine:

```sh
kubectl port-forward -n istio-system svc/istio-ingressgateway 8080:80
```

Open `http://localhost:8080` in a browser. oauth2-proxy sends you to the Dex login page.

Log in with the upstream static user:

| Field | Value |
|---|---|
| Email | `user@example.com` |
| Password | `12341234` |

This user is for Kind and development only. Never use it on a shared cluster.
To use your own identity provider, see [Authentication](configuration/authentication.md).

After the login, the Kubeflow central dashboard opens. CI checks this login and the dashboard on every run.

A new user has no namespace yet. Step 6 makes one.

If you turn the dashboard module off, there is no web app at `/`, and the gateway answers `403 RBAC: access denied`.
See the notes in [`docs/modules/core.md`](modules/core.md).

## 6. Make a profile namespace

The port-forward from step 5 keeps its terminal busy, and step 8 needs it. Run steps 6 to 8 in a second terminal,
in the repository folder, and in one shell: steps 7 and 8 use `$TAG` from step 6.

Kubeflow gives each user a namespace through a `Profile`. On a real cluster you list profiles in the
`profiles` value ([Profiles](configuration/profiles.md)). That needs a published Keelson chart, so on a git
checkout use upstream's test Profile instead. It makes `kubeflow-user-example-com`, owned by `user@example.com`:

```sh
TAG="$(awk '/^upstream:/{u=1; next} /^[^[:space:]#]/{u=0} u && $1=="manifestsRef:"{gsub(/"/,"",$2); print $2; exit}' charts/keelson/values.yaml)"   # the pinned Kubeflow release
kubectl apply -k ".cache/upstream/$TAG/common/user-namespace/base"
kubectl -n kubeflow-user-example-com get serviceaccount default-editor
```

`make kind-up` fetched `.cache/upstream/$TAG`. The last command fails until the profile controller has made the
namespace; run it again after a few seconds. Reload the dashboard: it should now show the namespace.

## 7. Start a workspace

Workspaces (Notebooks v2) run in a profile namespace. Start upstream's test Workspace, a JupyterLab:

```sh
kubectl apply -f ".cache/upstream/$TAG/tests/workspace.test.kubeflow-user-example-com.yaml"
kubectl -n kubeflow-user-example-com get workspace test -o jsonpath='{.status.state}{"\n"}'
```

Run the second command until it prints `Running`. The first start pulls a large image and can take several
minutes. It can show `Error` for up to 3 minutes while the readiness probe waits. If it stays `Error` longer, see
[Workspaces](modules/workspaces.md).
The dashboard menu links to `/workspaces/`, where you can open it. See [Workspaces](modules/workspaces.md).

Delete it when you are done:

```sh
kubectl delete -f ".cache/upstream/$TAG/tests/workspace.test.kubeflow-user-example-com.yaml"
```

## 8. Run a sample pipeline

Run upstream's pipeline test in the profile namespace. It uses the KFP SDK at the version upstream's CI pins,
and it talks to Kubeflow Pipelines through the gateway on `localhost:8080`, so keep the port-forward from step 5 open:

```sh
kubectl -n kubeflow-user-example-com get secret mlpipeline-minio-artifact   # run again until it succeeds
python3 -m venv .cache/kfp-venv
.cache/kfp-venv/bin/pip install "kfp==2.18.0" "kfp-kubernetes==2.18.0"
TOKEN="$(kubectl -n kubeflow-user-example-com create token default-editor)"
.cache/kfp-venv/bin/python ".cache/upstream/$TAG/tests/pipeline_v2_test.py" run_pipeline "$TOKEN" kubeflow-user-example-com
```

The first command checks that the Pipelines profile controller has given the namespace its object-store Secret.
The test then submits a small v2 pipeline and waits for the run. It prints no success message: it exits with
code 0 when the run succeeded, and with 1 when the run failed or did not finish within about 5 minutes. The run also shows in the Pipelines UI at
`http://localhost:8080/pipeline/`. If `/pipeline` returns `503`, see [Istio sidecar](modules/pipelines.md#istio-sidecar).
Pipelines is described in [Pipelines](modules/pipelines.md). Its bundled MySQL and SeaweedFS are for evaluation only.

## Run the checks in one command

Steps 3, 4 and 6 to 8 have a shortcut. This command installs Keelson, waits for the Applications and runs the smoke tests:

```sh
make e2e MODULES=core
```

It installs your local folder with the plain Helm alternative of step 3, and restarts any Pipelines Deployment
that started without the Istio sidecar. Then it runs step 4 and the smoke test of each module, which includes steps 6, 7 and 8.
To install through a root Application instead, as CI does on `main`, run `E2E_INSTALL=root-app make e2e MODULES=core`.
That mode serves your local chart from a registry inside the cluster, so it tests your local changes too.
It forwards the gateway to port 8080 for its smoke tests, and several of them need port 8080 (they use upstream's tests).
Stop the port-forward from step 5 first (press Ctrl-C), or the command fails with "port-forward exited".

Run it instead of steps 3 to 8, not after them. Its Helm install cannot take over the Applications that the root
Application from step 3 made. If you already did step 3, run `make kind-down` and `make kind-up` first.

Add `KEEP=1` to keep the gateway port-forward open after the checks pass:

```sh
KEEP=1 make e2e MODULES=core
```

If a check fails, the script writes logs to `.cache/e2e/diagnostics/`.

## Clean up

```sh
make kind-down
```

This deletes the Kind cluster.

## What is not here yet

| Part | Status |
|---|---|
| KServe, Katib, Trainer, Model Registry | v0.2 and later ([design 0001, §3](design/0001-architecture.md#3-goals-and-non-goals)) |

This page grows as each later module lands on `main`.
