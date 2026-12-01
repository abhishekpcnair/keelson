# Client tools in a Workspace

This page shows how to use three Python client tools from a Kubeflow Workspace:
the KFP SDK, Kale and the Kubeflow SDK.

Keelson installs nothing for these tools. They are `pip` packages that you install in your own Workspace.
Each section is a documented recipe, not tested in CI. None of the steps are verified end to end yet.
A manual run on Kind is owed and listed in [#185](https://github.com/abhishekpcnair/keelson/issues/185).

## Versions

Pin every package. These are the versions for upstream Kubeflow `26.10.0`.

| Package | Pin | Where the pin comes from |
|---|---|---|
| `kfp`, `kfp-kubernetes` | `2.18.0` | Upstream CI installs these at `26.10.0` (`.github/workflows/pipeline_test.yaml`). Pipelines is `2.18.0`. |
| `kubeflow` (Kubeflow SDK) | `0.4.1` | Upstream's `tests/trainer_test.sh` installs `kubeflow` unpinned with `kubeflow-trainer-api==2.4.0`. That resolves to `0.4.1`, because `kubeflow` `0.5.0` needs `kubeflow-trainer-api<2.4`. Keelson's trainer smoke test uses the same pins. |
| `kubeflow-trainer-api` | `2.4.0` | Upstream's `tests/trainer_test.sh`. Trainer is `v2.4.0`. |
| `kubeflow-kale` | `2.3.0` | The newest Kale release on 2026-12-01. It needs `kfp[kubernetes]>=2.16.0` and Python 3.11 or newer. Upstream does not test Kale. |

`pip install --dry-run` resolves all five pins together (checked on 2026-12-01 with Python 3.12 and 3.13, without a cluster).
`kfp==2.18.0` then pulls `kfp-server-api` `2.18.2`, because `kfp` asks only for `>=2.18.0` of it.

The default image of the `jupyterlab` WorkspaceKind is `ghcr.io/kubeflow/kubeflow/notebook-servers/jupyter-scipy:v1.11.1`.
Its build files (tag `v1.11.1` of `github.com/kubeflow/notebooks`) set JupyterLab `4.5.7` and Python `3.12.13`,
and install `kfp==2.16.1` and `kubeflow==0.4.0`. The pins above replace these two in your home directory.

## Install the packages

Open a terminal in a Workspace of kind `jupyterlab` with the `jupyter-scipy:v1.11.1` image. Then run:

```sh
pip install --user kfp==2.18.0 kfp-kubernetes==2.18.0 kubeflow==0.4.1 kubeflow-trainer-api==2.4.0 kubeflow-kale==2.3.0
```

`--user` installs into `/home/jovyan/.local`. The home volume keeps it when the Workspace restarts.
Stop and start the Workspace once, so that JupyterLab loads the Kale extension.
If you change the Workspace to an image with a different Python version, run the `pip` line again.

The Workspace needs network access to PyPI.

## What the default Workspace can reach

The upstream `jupyterlab` WorkspaceKind that Keelson installs gives the Workspace's ServiceAccount no roles
(`serviceAccount.clusterRoles: []`). It also does not mount a token for the Pipelines API.
So code in a Workspace cannot call the Pipelines API or create a TrainJob until you add access.

- For Pipelines, the recipes below compile in the Workspace and upload in the Pipelines web app. This needs no extra access.
- For the Kubeflow SDK, give the Workspace's ServiceAccount a role. See [Kubeflow SDK](#kubeflow-sdk-run-a-trainjob).

Upstream's own Workspace pipeline test uses a different WorkspaceKind (`tests/workspacekind.test.yaml`).
It sets the Pod label `access-ml-pipeline: "true"`, grants `kubeflow-pipelines-view` and `kubeflow-pipelines-edit`,
and adds a PodDefault (`tests/poddefaults.access-ml-pipeline.kubeflow-user-example-com.yaml`) that mounts a Pipelines token.
Keelson does not ship this WorkspaceKind or the PodDefault.
To use your own kinds, see [Choose WorkspaceKinds](../modules/workspaces.md#choose-workspacekinds).

## KFP SDK: compile a pipeline

Save this as `hello.py` in the Workspace:

```python
from kfp import compiler, dsl

@dsl.component(base_image="python:3.12.13-slim")
def say(text: str) -> str:
    print(text)
    return text

@dsl.pipeline(name="hello")
def hello(text: str = "hello from a Workspace"):
    say(text=text)

compiler.Compiler().compile(hello, "hello.yaml")
```

Run `python hello.py`. Download `hello.yaml` from the JupyterLab file browser.
In the Kubeflow dashboard, open **Pipelines**, choose **Upload pipeline**, and upload the file.
Then create a run in your namespace.

Set `base_image` to a pinned tag. Without it, KFP picks a default image for you.
The step installs `kfp` from PyPI when it starts, so step Pods need network access to PyPI.

## Kale: turn a notebook into a pipeline

Kale is a JupyterLab extension. It reads tags on notebook cells and writes a KFP pipeline.
The cell tags are `imports`, `functions`, `pipeline-parameters`, `pipeline-metrics`, `step:<name>` and `skip`.
You can tag cells in the Kale panel in the left sidebar.

Each pipeline step runs in a container image. Kale's default is `python:3.12`, which is not pinned.
Set a pinned image, then compile from a terminal in the Workspace, in the notebook's folder:

```sh
cd "$(dirname my-notebook.ipynb)"
export KALE_DEFAULT_BASE_IMAGE=python:3.12.13-slim
~/.local/bin/kale --nb my-notebook.ipynb --pipeline_name my-notebook
```

Kale writes `.kale/my-notebook.kale.py` and `.kale/my-notebook.pipeline.yaml` in the current directory.
Upload `.kale/my-notebook.pipeline.yaml` in the Pipelines web app, as in the KFP example.
The file browser hides `.kale`. Copy the file out first: `cp .kale/my-notebook.pipeline.yaml .`.

Each step installs `kubeflow-kale==2.3.0`, `kfp>=2.0.0` and the packages your notebook imports from PyPI when it starts.
So the step Pods need network access to PyPI. Kale writes `kfp>=2.0.0` itself; you cannot pin it from the notebook.

The **Compile and Run** button and `kale --run_pipeline` call the Pipelines API from the Workspace.
They fail with the default WorkspaceKind. See [What the default Workspace can reach](#what-the-default-workspace-can-reach).

## Kubeflow SDK: run a TrainJob

This needs the `trainer` module. See [Trainer](../modules/trainer.md).

Give the Workspace's ServiceAccount the `kubeflow-trainer-edit` role in your namespace.
Start the Workspace first: its status reports the ServiceAccount name.
Run this outside the Workspace, as someone who can create RoleBindings there (on Kind, your own `kubectl`):

```sh
NS=kubeflow-user-example-com
WS=my-workspace
SA="$(kubectl -n "$NS" get workspace "$WS" -o jsonpath='{.status.podTemplatePod.serviceAccountName}')"
test -n "$SA"
kubectl -n "$NS" create rolebinding "$WS-trainer-edit" \
  --clusterrole=kubeflow-trainer-edit --serviceaccount="$NS:$SA"
```

Then, in a notebook in the Workspace:

```python
from kubeflow.trainer import CustomTrainer, TrainerClient

def train():
    import torch
    print("torch", torch.__version__)

client = TrainerClient()
for runtime in client.list_runtimes():
    print(runtime.name)

job = client.train(
    runtime=client.get_runtime("torch-distributed"),
    trainer=CustomTrainer(func=train, num_nodes=1),
)
client.wait_for_job_status(job, timeout=1800)
```

The client uses the Workspace's ServiceAccount and namespace.
The `torch-distributed` runtime pulls `pytorch/pytorch:2.15.0-cuda13.4-cudnn9-runtime`, which is several GB.
The first run is slow because of this pull. That is why the example waits up to 1800 seconds.

## When upstream moves

These pins belong to `26.10.0`. On each upstream bump, the maintainers read them again
(step 5f of `.claude/commands/upstream-bump.md`) and update this page.
