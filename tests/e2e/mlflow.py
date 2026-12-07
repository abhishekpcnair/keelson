#!/usr/bin/env python3
"""Smoke test for the mlflow module (issue #161, ADR 0009).

Assumes a running Keelson install from the `mlflow-profiles` golden values (profiles
kubeflow-user-example-com, owner user@example.com, and mlflow-other, owner
other@example.com, both with mlflow.enabled), the istio-ingressgateway port-forwarded to
KEELSON_ENDPOINT (default http://localhost:8080), and kubectl pointing at the cluster.

Dex login uses upstream's DexSessionManager from
.cache/upstream/<tag>/tests/dex_login_test.py (imported, not copied: CLAUDE.md rule 1).

Checks:
  1. Deployment mlflow is Ready in both namespaces, and its pod has the istio-proxy sidecar
     (the profile's AuthorizationPolicies only work with it).
  2. GET /mlflow/<own>/ returns 200 HTML; /mlflow/<own> redirects to it.
  3. experiments/create and experiments/get-by-name work under the prefix.
  4. runs/create, then PUT and GET of an artifact under the prefixed
     mlflow-artifacts route return the same bytes.
  5. Denied: user@example.com gets 403 from the other profile's MLflow, and a request
     without a session cookie is redirected to login, not served.
  6. The ArgoCD Applications mlflow-* are Synced and Healthy.

Pipelines link (#220; the scenario sets mlflow.trackPipelines on OWN only). Needs kfp, so
mlflow.sh runs this file in a venv with the kfp pin of tests/e2e/pipelines.sh. The pipeline is
hello_world_pipeline from upstream's tests/pipeline_v2_test.py (imported, not copied), run with
caching off, so every task really runs its driver and launcher.
  7. ml-pipeline-api-server mounts /config/config.json (subPath), and after the runs its log has
     no plugins.mlflow parse error. Sidecar kubeflow/keelson-ml-pipeline-mlflow lists OWN's MLflow
     host and not OTHER's (#220 amendment 23).
  8. Linked (OWN): the run and every task succeed, although the launcher's MLflow calls are
     denied (step pods have no sidecar). Task states are polled for up to TASK_SETTLE_SECONDS after
     the run is SUCCEEDED; a task not SUCCEEDED then fails (#220 amendment 28).
     plugins_output.mlflow has entries.root_run_id and state PLUGIN_SUCCEEDED. OWN's MLflow has
     experiment KFP-Default with a run tagged kfp.pipeline_run_id = that run, in a terminal state.
     The API server log since the first run has no 'OnBeforeRunCreation failed for run "<that run>"',
     and no more 'sync skipped|failed' lines (they carry no run ID) than unlinked runs (one).
     No MLflow line in the run's driver and launcher pod logs (label pipeline/runid) shows a
     timeout, so the denied calls fail fast (#220 amendment 20). The unlinked run goes first, so
     the linked run does not pay for a cold scheduler; more than LINK_MARGIN_SECONDS slower than
     the unlinked run fails, as a coarse guard only.
  9. Unlinked (OTHER): the run and every task succeed, plugins_output.mlflow.state is
     PLUGIN_FAILED, and the API server logs "endpoint must be set" for it (the warning the docs promise), and OTHER's MLflow
     has no KFP-Default.
 10. With the link on, a pod without a sidecar in OTHER still gets 403 from
     /mlflow/<OWN>/api/2.0/mlflow/experiments/search, the path the new policy opens (#220
     amendment 18). Image busybox:1.36, as in the proof gate.
MLflow is read from inside its own pod (kubectl exec, localhost:5000), so checks 8 and 9 do not
depend on the gateway or on a Dex user for OTHER. Never through /health (#220 amendment 19).
"""
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid

import requests
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
TAG = yaml.safe_load((ROOT / "charts/keelson/values.yaml").read_text())["upstream"]["manifestsRef"]
UPSTREAM_TESTS = ROOT / ".cache/upstream" / TAG / "tests"
ENDPOINT = os.environ.get("KEELSON_ENDPOINT", "http://localhost:8080")
USER = os.environ.get("KEELSON_DEX_USER", "user@example.com")            # upstream static test user (Kind only)
PASSWORD = os.environ.get("KEELSON_DEX_PASSWORD", "12341234")            # upstream default; not a Keelson secret
OWN = os.environ.get("KEELSON_MLFLOW_PROFILE", "kubeflow-user-example-com")
OTHER = os.environ.get("KEELSON_MLFLOW_OTHER_PROFILE", "mlflow-other")
ARGOCD_NS = os.environ.get("KEELSON_ARGOCD_NAMESPACE", "argocd")
WAIT_SECONDS = int(os.environ.get("KEELSON_MLFLOW_TIMEOUT_SECONDS", "900"))   # the -full image is large
LINKED = os.environ.get("KEELSON_MLFLOW_LINKED_PROFILE", OWN)      # mlflow.trackPipelines: true
UNLINKED = OTHER                                                     # mlflow.enabled only
UNLINKED_RUNS = 1   # runs step 7 makes in UNLINKED; each may log one "sync skipped|failed" line
LINK_MARGIN_SECONDS = int(os.environ.get("KEELSON_MLFLOW_LINK_MARGIN_SECONDS", "90"))
RUN_TIMEOUT_SECONDS = int(os.environ.get("KEELSON_MLFLOW_RUN_TIMEOUT_SECONDS", "900"))
TASK_SETTLE_SECONDS = 60   # #220 amendment 28: task states may lag the run state
MLFLOW_TERMINAL = ("FINISHED", "FAILED", "KILLED")
PROBE_IMAGE = "busybox:1.36"   # the #220 proof gate image; no image the mlflow row pulls is known to have wget


def load_upstream_dex():
    path = UPSTREAM_TESTS / "dex_login_test.py"
    if not path.exists():
        sys.exit(f"{path} not found; run 'make upstream-cache'")
    spec = importlib.util.spec_from_file_location("upstream_dex_login_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DexSessionManager


def kubectl(*args, check=True):
    r = subprocess.run(["kubectl", *args], capture_output=True, text=True)
    if check and r.returncode:
        fail(f"kubectl {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def dump():
    for ns in (OWN, OTHER):
        for args in (("describe", "pod", "-l", "app.kubernetes.io/name=mlflow"),
                     ("logs", "-l", "app.kubernetes.io/name=mlflow", "--all-containers", "--tail=200"),
                     ("get", "authorizationpolicies.security.istio.io", "-o", "yaml")):
            print(f"--- kubectl -n {ns} {' '.join(args)}", file=sys.stderr)
            r = subprocess.run(["kubectl", "-n", ns, *args], capture_output=True, text=True)
            print(r.stdout + r.stderr, file=sys.stderr)
    r = subprocess.run(["kubectl", "-n", "kubeflow", "get", "sidecars.networking.istio.io", "-o", "yaml"],
                       capture_output=True, text=True)
    print("--- kubectl -n kubeflow get sidecars -o yaml\n" + r.stdout + r.stderr, file=sys.stderr)
    # #220 amendment 17: a 403 from MLflow shows up here.
    r = subprocess.run(["kubectl", "-n", "kubeflow", "logs", "deploy/ml-pipeline", "-c", "ml-pipeline-api-server",
                        "--tail=2000"], capture_output=True, text=True)
    lines = [line for line in (r.stdout + r.stderr).splitlines() if "mlflow" in line.lower()]
    print("--- ml-pipeline-api-server log lines with 'mlflow' (last 50)", file=sys.stderr)
    print("\n".join(lines[-50:]), file=sys.stderr)


def fail(msg):
    print("FAIL " + msg)
    dump()
    sys.exit(1)


def check(ok, msg):
    if not ok:
        fail(msg)
    print("ok   " + msg)


def wait_ready(ns):
    r = subprocess.run(["kubectl", "-n", ns, "rollout", "status", "deployment/mlflow", f"--timeout={WAIT_SECONDS}s"],
                       capture_output=True, text=True)
    return r.returncode == 0


def has_sidecar(ns):
    pods = json.loads(kubectl("-n", ns, "get", "pods", "-l", "app.kubernetes.io/name=mlflow", "-o", "json"))
    running = [p for p in pods["items"] if p.get("status", {}).get("phase") == "Running"]
    names = [{c["name"] for c in p["spec"].get("containers", []) + p["spec"].get("initContainers", [])} for p in running]
    return bool(names) and all("istio-proxy" in n for n in names)


def api(session, method, profile, path, **kw):
    return session.request(method, f"{ENDPOINT}/mlflow/{profile}/{path}", timeout=30, allow_redirects=False, **kw)


def wait_until(seconds, what, fn):
    deadline = time.time() + seconds
    while True:
        out = fn()
        if out:
            return out
        if time.time() > deadline:
            fail(f"timed out after {seconds}s waiting for {what}")
        time.sleep(5)


def mlflow_call(ns, method, path, body=None):
    """(status, JSON body) from the MLflow server of ns, called from inside its own pod."""
    code = ("import json,sys,urllib.request as u,urllib.error as e\n"
            "d=sys.argv[3].encode() if sys.argv[3] else None\n"
            "q=u.Request(sys.argv[2],data=d,method=sys.argv[1],headers={'Content-Type':'application/json'})\n"
            "try:\n r=u.urlopen(q,timeout=20);print(r.status);print(r.read().decode())\n"
            "except e.HTTPError as x:\n print(x.code);print(x.read().decode())\n")
    url = f"http://localhost:5000/mlflow/{ns}/api/2.0/mlflow/{path}"
    out = kubectl("-n", ns, "exec", "deploy/mlflow", "-c", "mlflow", "--", "python", "-c", code,
                  method, url, json.dumps(body) if body is not None else "")
    status, _, text = out.partition("\n")
    try:
        return int(status), json.loads(text or "{}")
    except ValueError:
        return int(status) if status.isdigit() else 0, {"raw": text[:300]}


def upstream_pipeline():
    path = UPSTREAM_TESTS / "pipeline_v2_test.py"
    if not path.exists():
        sys.exit(f"{path} not found; run 'make upstream-cache'")
    spec = importlib.util.spec_from_file_location("upstream_pipeline_v2_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.hello_world_pipeline


def run_pipeline(ns):
    """Run upstream's hello-world pipeline in ns with caching off. Returns (run id, seconds, run JSON, start ms)."""
    try:
        return _run_pipeline(ns)
    except Exception as e:   # kfp ApiException, the wait timeout: fail() so dump() runs (amendment 17)
        fail(f"{ns}: running the pipeline: {type(e).__name__}: {e}")


def _run_pipeline(ns):
    import kfp
    wait_until(300, f"Secret mlpipeline-minio-artifact in {ns} (the KFP profile controller creates it)",
               lambda: kubectl("-n", ns, "get", "secret", "mlpipeline-minio-artifact", "-o", "name", check=False))
    token = kubectl("-n", ns, "create", "token", "default-editor")
    client = kfp.Client(host=f"{ENDPOINT}/pipeline", existing_token=token)
    start = time.time()
    run = client.create_run_from_pipeline_func(upstream_pipeline(), arguments={}, namespace=ns,
                                               run_name=f"keelson-e2e-mlflow-{uuid.uuid4().hex[:6]}",
                                               experiment_name="keelson-e2e-mlflow", enable_caching=False)
    client.wait_for_run_completion(run.run_id, timeout=RUN_TIMEOUT_SECONDS)
    took = time.time() - start

    def get():
        r = requests.get(f"{ENDPOINT}/pipeline/apis/v2beta1/runs/{run.run_id}",
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        check(r.status_code == 200, f"{ns}: GET run {run.run_id}: {r.status_code}")
        return r.json()
    # #220 amendment 28: poll, not a fixed sleep. check_run still fails on a task not SUCCEEDED at the end.
    deadline, detail = time.time() + TASK_SETTLE_SECONDS, get()
    while detail.get("state") == "SUCCEEDED" and time.time() < deadline \
            and not all(st == "SUCCEEDED" for _, st in tasks_of(detail)):
        time.sleep(5)
        detail = get()
    return run.run_id, took, detail, int(start * 1000)


def tasks_of(detail):
    # A list, not a dict: driver and executor rows can share a display name.
    return [(t.get("display_name", t.get("task_id")), t.get("state"))
            for t in (detail.get("run_details") or {}).get("task_details") or []]


def check_run(ns, run_id, took, detail):
    tasks = tasks_of(detail)
    plugin = (detail.get("plugins_output") or {}).get("mlflow") or {}
    print(f"info {ns}: run {run_id} took {took:.0f}s; tasks {tasks}; MLflow plugin output "
          f"{plugin.get('state', 'none')} {plugin.get('state_message', '')[:200]}")
    check(detail.get("state") == "SUCCEEDED", f"{ns}: the pipeline run succeeded ({detail.get('state')})")
    check(tasks and all(st == "SUCCEEDED" for _, st in tasks), f"{ns}: every task succeeded ({tasks})")
    return plugin


def mlflow_timeouts(ns, run_id):
    """MLflow lines with a timeout in the logs of the run's driver and launcher pods."""
    sel = f"pipeline/runid={run_id}"
    pods = kubectl("-n", ns, "get", "pods", "-l", sel, "-o", "name")
    check(bool(pods), f"8. {ns}: the run's pods ({sel}) are still there to read")
    logs = kubectl("-n", ns, "logs", "-l", sel, "--all-containers", "--prefix", "--tail=-1", "--max-log-requests=20")
    lines = [line for line in logs.splitlines() if "mlflow" in line.lower()]
    print(f"info {ns}: {len(lines)} MLflow lines in the run's pod logs; first: {lines[:3]}")
    return [line for line in lines
            if any(t in line.lower() for t in ("context deadline exceeded", "timeout", "client.timeout"))]


def no_sidecar_probe(ns, url):
    """Output of wget from a pod without a sidecar in ns."""
    name = f"keelson-e2e-deny-{uuid.uuid4().hex[:6]}"
    kubectl("-n", ns, "run", name, f"--image={PROBE_IMAGE}", "--restart=Never",
            "--annotations=sidecar.istio.io/inject=false", "--command", "--",
            "sh", "-c", f"wget -S -O- -T 10 '{url}' 2>&1; echo rc=$?")
    try:
        wait_until(300, f"pod {ns}/{name} to finish", lambda: kubectl(
            "-n", ns, "get", "pod", name, "-o", "jsonpath={.status.phase}", check=False) in ("Succeeded", "Failed"))
        return kubectl("-n", ns, "logs", name)
    finally:
        kubectl("-n", ns, "delete", "pod", name, "--wait=false", check=False)


def pipelines_link():
    dep = json.loads(kubectl("-n", "kubeflow", "get", "deployment", "ml-pipeline", "-o", "json"))
    api_c = [c for c in dep["spec"]["template"]["spec"]["containers"] if c["name"] == "ml-pipeline-api-server"]
    mounts = {m["mountPath"]: m for m in (api_c[0].get("volumeMounts") or [])} if api_c else {}
    check(mounts.get("/config/config.json", {}).get("subPath") == "config.json",
          "7. ml-pipeline-api-server mounts /config/config.json with subPath")
    r = subprocess.run(["kubectl", "-n", "kubeflow", "rollout", "status", "deployment/ml-pipeline", "--timeout=600s"],
                       capture_output=True, text=True)
    check(r.returncode == 0, f"7. Deployment ml-pipeline is rolled out: {r.stderr.strip()[:200]}")
    hosts = kubectl("-n", "kubeflow", "get", "sidecars.networking.istio.io", "keelson-ml-pipeline-mlflow",
                    "-o", "jsonpath={.spec.egress[*].hosts}", check=False)
    check(f"{LINKED}/mlflow.{LINKED}.svc.cluster.local" in hosts and f"/mlflow.{UNLINKED}." not in hosts,
          f"7. Sidecar kubeflow/keelson-ml-pipeline-mlflow has {LINKED}'s MLflow host only: {hosts}")

    # Unlinked first: the cold scheduler and image pulls then slow it, not the linked run.
    unlinked_id, unlinked_s, unlinked, first = run_pipeline(UNLINKED)
    unlinked_plugin = check_run(UNLINKED, unlinked_id, unlinked_s, unlinked)
    linked_id, linked_s, linked, linked_start = run_pipeline(LINKED)
    linked_plugin = check_run(LINKED, linked_id, linked_s, linked)

    logs = kubectl("-n", "kubeflow", "logs", "deploy/ml-pipeline", "-c", "ml-pipeline-api-server", "--tail=-1")
    # Upstream's config errors: "failed to ...", "invalid plugins.mlflow ...", "plugins.mlflow.endpoint ... must use
    # http or https". "plugins.mlflow endpoint must be set" is expected, from unlinked runs.
    bad = [line for line in logs.splitlines()
           if "plugins.mlflow" in line and ("failed to" in line or "invalid" in line or "must " in line)
           and "endpoint must be set" not in line]
    check(not bad, f"7. no plugins.mlflow config error in the API server log ({bad[:2]})")

    # #220 amendment 28: the per-run proof is from the API (root_run_id, state); the log lines cross-check it.
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(first / 1000 - 5))
    logs = kubectl("-n", "kubeflow", "logs", "deploy/ml-pipeline", "-c", "ml-pipeline-api-server", f"--since-time={since}")
    before = [line for line in logs.splitlines() if f'OnBeforeRunCreation failed for run "{linked_id}"' in line]
    check(not before, f"8. {LINKED}: no OnBeforeRunCreation failure for run {linked_id} ({before[:1]})")
    check("root_run_id" in (linked_plugin.get("entries") or {}),
          f"8. {LINKED}: plugins_output.mlflow.entries has root_run_id ({sorted(linked_plugin.get('entries') or {})})")
    check(linked_plugin.get("state") == "PLUGIN_SUCCEEDED",
          f"8. {LINKED}: plugins_output.mlflow.state is PLUGIN_SUCCEEDED ({linked_plugin.get('state')} "
          f"{linked_plugin.get('state_message', '')[:200]})")
    syncs = [line for line in logs.splitlines() if re.search(r"sync (skipped|failed)", line)]
    print(f"info API server 'sync skipped|failed' lines since {since}: {syncs}")
    check(len(syncs) <= UNLINKED_RUNS,
          f"8. at most {UNLINKED_RUNS} 'sync skipped|failed' line(s), one per unlinked run ({len(syncs)})")
    slow = mlflow_timeouts(LINKED, linked_id)
    check(not slow, f"8. {LINKED}: no MLflow call in the run's pods timed out; denied calls fail fast "
          f"(amendment 20; a timeout means stop and report on #220): {slow[:3]}")

    st, exp = mlflow_call(LINKED, "GET", "experiments/get-by-name?experiment_name=KFP-Default")
    check(st == 200, f"8. {LINKED}: MLflow has experiment KFP-Default ({st} {str(exp)[:200]})")
    exp_id = exp["experiment"]["experiment_id"]
    search = {"experiment_ids": [exp_id], "filter": f"tags.`kfp.pipeline_run_id` = '{linked_id}'", "max_results": 5}

    def parent_runs():
        st, body = mlflow_call(LINKED, "POST", "runs/search", search)
        return [r for r in body.get("runs", []) if r["info"]["start_time"] >= linked_start - 60000
                and r["info"].get("status") in MLFLOW_TERMINAL] if st == 200 else []
    runs = wait_until(120, f"a terminal MLflow run tagged kfp.pipeline_run_id={linked_id} in {LINKED}", parent_runs)
    check(len(runs) >= 1, f"8. {LINKED}: MLflow run {runs[0]['info']['run_id']} is tagged kfp.pipeline_run_id={linked_id} "
          f"and is {runs[0]['info']['status']}")
    print(f"info duration: linked {linked_s:.0f}s, unlinked {unlinked_s:.0f}s")
    check(linked_s <= unlinked_s + LINK_MARGIN_SECONDS,
          f"8. coarse guard: the linked run is at most {LINK_MARGIN_SECONDS}s slower than the unlinked run "
          f"({linked_s:.0f}s vs {unlinked_s:.0f}s; slower means stop and report on #220, amendment 20)")

    # KFP 2.18.0 writes "endpoint must be set" at create time, then the terminal sync replaces state_message
    # with "MLflow terminal sync skipped: missing parent root_run_id" (handler.go:242-249). So the state comes
    # from the API and the reason from the create-time log line of this run.
    check(unlinked_plugin.get("state") == "PLUGIN_FAILED",
          f"9. {UNLINKED} (not linked): plugins_output.mlflow is PLUGIN_FAILED "
          f"({unlinked_plugin.get('state')} {unlinked_plugin.get('state_message', '')[:200]})")
    reason = [line for line in logs.splitlines()
              if f'OnBeforeRunCreation failed for run "{unlinked_id}"' in line and "endpoint must be set" in line]
    check(reason, f"9. {UNLINKED} (not linked): the API server logged 'endpoint must be set' for run {unlinked_id}")
    st, body = mlflow_call(UNLINKED, "GET", "experiments/get-by-name?experiment_name=KFP-Default")
    check(st == 404, f"9. {UNLINKED} (not linked): MLflow has no KFP-Default experiment ({st} {str(body)[:120]})")

    url = f"http://mlflow.{LINKED}.svc.cluster.local:5000/mlflow/{LINKED}/api/2.0/mlflow/experiments/search?max_results=1"
    out = no_sidecar_probe(UNLINKED, url)
    check("403" in out and "rc=0" not in out,
          f"10. a pod without a sidecar in {UNLINKED} gets 403 from {LINKED}'s MLflow API: {out.strip()[-200:]}")


def main():
    for ns in (OWN, OTHER):
        check(wait_ready(ns), f"Deployment mlflow is Ready in {ns}")
        check(has_sidecar(ns), f"the mlflow pod in {ns} has the istio-proxy sidecar")

    s = requests.Session()
    s.headers["Cookie"] = load_upstream_dex()(ENDPOINT, USER, PASSWORD).get_session_cookies()
    check(bool(s.headers["Cookie"]), "Dex login returned session cookies")

    r = api(s, "GET", OWN, "")
    check(r.status_code == 200 and "html" in r.headers.get("content-type", ""), f"GET /mlflow/{OWN}/: {r.status_code}")
    r = s.get(f"{ENDPOINT}/mlflow/{OWN}", timeout=30, allow_redirects=False)
    check(r.status_code in (301, 302, 307, 308) and r.headers.get("location", "").endswith(f"/mlflow/{OWN}/"),
          f"GET /mlflow/{OWN} redirects to /mlflow/{OWN}/: {r.status_code} {r.headers.get('location')}")

    name = f"keelson-e2e-{uuid.uuid4().hex[:8]}"
    r = api(s, "POST", OWN, "api/2.0/mlflow/experiments/create", json={"name": name})
    check(r.status_code == 200 and r.json().get("experiment_id"), f"experiments/create: {r.status_code} {r.text[:200]}")
    exp = r.json()["experiment_id"]
    r = api(s, "GET", OWN, "api/2.0/mlflow/experiments/get-by-name", params={"experiment_name": name})
    check(r.status_code == 200 and r.json()["experiment"]["experiment_id"] == exp, f"experiments/get-by-name: {r.status_code}")

    r = api(s, "POST", OWN, "api/2.0/mlflow/runs/create", json={"experiment_id": exp, "start_time": int(time.time() * 1000)})
    check(r.status_code == 200, f"runs/create: {r.status_code} {r.text[:200]}")
    run = r.json()["run"]["info"]["run_id"]
    body = f"hello from {name}\n".encode()
    path = f"api/2.0/mlflow-artifacts/artifacts/{exp}/{run}/artifacts/hello.txt"
    r = api(s, "PUT", OWN, path, data=body)
    check(r.status_code == 200, f"PUT artifact under the prefix: {r.status_code} {r.text[:200]}")
    r = api(s, "GET", OWN, path)
    check(r.status_code == 200 and r.content == body, f"GET artifact returns its bytes: {r.status_code}")

    r = api(s, "POST", OTHER, "api/2.0/mlflow/experiments/create", json={"name": name})
    check(r.status_code == 403, f"{USER} is denied in {OTHER}: {r.status_code} {r.text[:100]}")
    r = requests.get(f"{ENDPOINT}/mlflow/{OWN}/", timeout=30, allow_redirects=False)
    # oauth2-proxy redirects a browser to login; it may answer 401 or 403 to a client without HTML Accept.
    check(r.status_code in (302, 303, 307, 401, 403), f"no session cookie: redirected to login, not served ({r.status_code})")

    for ns in (OWN, OTHER):
        app = f"mlflow-{ns}"
        st = json.loads(kubectl("-n", ARGOCD_NS, "get", "applications.argoproj.io", app, "-o", "json"))["status"]
        sync, health = st["sync"]["status"], st["health"]["status"]
        check((sync, health) == ("Synced", "Healthy"), f"{app}: {sync}/{health}")
    pipelines_link()
    print('{"mlflow-smoke": "passed"}')


if __name__ == "__main__":
    main()
