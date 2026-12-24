#!/usr/bin/env python3
"""The MLflow part of the e2e upgrade test (#373), run by tests/e2e/lib/upgrade_hooks.sh.

  seed OUT NAMESPACE...   On the old release: through each namespace's MLflow server, create one
                          experiment and one FINISHED run with a param, a metric and a small
                          artifact, and read them back once. Write the list of seeded runs to OUT.
  read SEED --expect V    After the upgrade: wait for each Deployment mlflow, pick its pod (Ready, not
                          being deleted, of the newest ReplicaSet), and read every run of SEED back
                          through it: same run ID, experiment, status, param, metric, an entry in the
                          run's artifact list and the artifact's bytes. Fail unless that pod runs MLflow V
                          (this commit's chart pin) and the Application mlflow-<ns> is synced to V.

Both log the MLflow server version (`mlflow.__version__` in the picked pod) and the pod. Equal versions
before and after pass: they mean this commit did not move the pin. An unknown version fails.

Every call runs inside the server's own pod (kubectl exec, localhost:5000), as tests/e2e/mlflow.py's
mlflow_call does, so it needs no gateway, Dex login or token. Standard library only: the seed step runs
before this commit's e2e venv exists.
"""
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid

PARAM = ("keelson.seed", "373")
METRIC = ("keelson_seed_metric", 0.373)
ARTIFACT = "keelson-seed.txt"
READ_TIMEOUT_SECONDS = 300   # the new server can still be starting right after Healthy
ROLLOUT_TIMEOUT = "300s"
SELECTOR = "app.kubernetes.io/name=mlflow"
ARGOCD_NS = os.environ.get("ARGOCD_NS", "argocd")
_now, _sleep = time.monotonic, time.sleep   # replaced by the offline tests

# In-pod HTTP client: argv method, URL, base64 body ('' for none), Content-Type. Prints the status,
# then the base64 response body.
POD_HTTP = (
    "import base64,sys,urllib.request as u,urllib.error as e\n"
    "d=base64.b64decode(sys.argv[3]) if sys.argv[3] else None\n"
    "q=u.Request(sys.argv[2],data=d,method=sys.argv[1],headers={'Content-Type':sys.argv[4]})\n"
    "try:\n r=u.urlopen(q,timeout=20);s=r.status;b=r.read()\n"
    "except e.HTTPError as x:\n s=x.code;b=x.read()\n"
    "print(s);print(base64.b64encode(b).decode())\n")


class Problem(Exception):
    pass


def log(msg):
    print(msg, flush=True)


def kubectl(*args, timeout=120):
    try:
        r = subprocess.run(["kubectl", "--request-timeout=30s", *args], capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, "", f"kubectl {' '.join(args[:4])}: no answer in {timeout}s"
    return r.returncode, r.stdout, r.stderr


def get_json(ns, kind):
    rc, out, err = kubectl("-n", ns, "get", kind, "-l", SELECTOR, "-o", "json")
    if rc:
        raise Problem(f"{ns}: kubectl get {kind}: {err.strip()[:200]}")
    return json.loads(out)


def pick_pod(pods, replicasets):
    """(name, uid) of a Ready pod, not being deleted, of the newest ReplicaSet."""
    def revision(r):
        md = r["metadata"]
        return (int((md.get("annotations") or {}).get("deployment.kubernetes.io/revision") or 0),
                md.get("creationTimestamp") or "")
    if not replicasets.get("items"):
        raise Problem(f"no ReplicaSet with label {SELECTOR}")
    newest = max(replicasets["items"], key=revision)["metadata"]["name"]
    ok = []
    for p in pods.get("items") or []:
        md = p["metadata"]
        owners = {o.get("name") for o in md.get("ownerReferences") or [] if o.get("kind") == "ReplicaSet"}
        ready = any(c.get("type") == "Ready" and c.get("status") == "True"
                    for c in (p.get("status") or {}).get("conditions") or [])
        if newest in owners and ready and not md.get("deletionTimestamp"):
            ok.append((md["name"], md.get("uid", "")))
    if not ok:
        raise Problem(f"no Ready pod of ReplicaSet {newest} that is not being deleted")
    return sorted(ok)[0]


def current_pod(ns):
    try:
        return pick_pod(get_json(ns, "pods"), get_json(ns, "replicasets"))
    except Problem as e:
        raise Problem(f"{ns}: {e}") from None


def parse_http(out):
    """(status, body bytes) from POD_HTTP's output."""
    status, _, body = out.strip().partition("\n")
    if not status.isdigit():
        raise Problem(f"unexpected output from the in-pod call: {out[:200]!r}")
    return int(status), base64.b64decode(body.strip() or "")


def pod_http(ns, pod, method, path, body=b"", ctype="application/json"):
    """(status, body bytes) from the MLflow server in pod, called inside it. path is under /mlflow/<ns>/."""
    url = f"http://localhost:5000/mlflow/{ns}/{path}"
    rc, out, err = kubectl("-n", ns, "exec", f"pod/{pod}", "-c", "mlflow", "--", "python", "-c", POD_HTTP,
                           method, url, base64.b64encode(body).decode() if body else "", ctype)
    if rc:
        raise Problem(f"{ns}: kubectl exec in pod/{pod} for {method} {path}: {err.strip()[:300]}")
    return parse_http(out)


def api(ns, pod, method, endpoint, payload=None):
    """JSON from api/2.0/mlflow/<endpoint>; a status other than 200 is a Problem."""
    body = json.dumps(payload).encode() if payload is not None else b""
    status, out = pod_http(ns, pod, method, f"api/2.0/mlflow/{endpoint}", body)
    if status != 200:
        raise Problem(f"{ns}: {method} {endpoint}: {status} {out[:200]!r}")
    return json.loads(out or b"{}")


def artifact_path(entry):
    return (f"api/2.0/mlflow-artifacts/artifacts/{entry['experiment_id']}/{entry['run_id']}"
            f"/artifacts/{entry['artifact']}")


def server_version(ns, pod):
    rc, out, _ = kubectl("-n", ns, "exec", f"pod/{pod}", "-c", "mlflow", "--", "python", "-c",
                         "import mlflow; print(mlflow.__version__)")
    return out.strip() if rc == 0 and out.strip() else "unknown"


def app_revision(ns):
    rc, out, err = kubectl("-n", ARGOCD_NS, "get", "applications.argoproj.io", f"mlflow-{ns}",
                           "-o", "jsonpath={.status.sync.revision}")
    return out.strip() if rc == 0 else f"unknown ({err.strip()[:120]})"


def run_problems(entry, run, experiment, listing, artifact):
    """What differs from the seed entry. run: runs/get; experiment: experiments/get; listing: artifacts/list;
    artifact: the artifact's bytes, or None when the server answered 404. Empty: the same."""
    out = []
    info, data = run.get("info") or {}, run.get("data") or {}
    for key in ("run_id", "experiment_id", "status"):
        if info.get(key) != entry[key]:
            out.append(f"{key} is {info.get(key)!r}, seeded {entry[key]!r}")
    if info.get("lifecycle_stage") != "active":
        out.append(f"lifecycle_stage is {info.get('lifecycle_stage')!r}, seeded 'active'")
    if experiment.get("name") != entry["experiment_name"]:
        out.append(f"experiment {entry['experiment_id']} is named {experiment.get('name')!r}, "
                   f"seeded {entry['experiment_name']!r}")
    if experiment.get("lifecycle_stage") != "active":
        out.append(f"experiment {entry['experiment_id']} is {experiment.get('lifecycle_stage')!r}, not active")
    params = {p.get("key"): p.get("value") for p in data.get("params") or []}
    for key, value in entry["params"].items():
        if params.get(key) != value:
            out.append(f"param {key} is {params.get(key)!r}, seeded {value!r}")
    metrics = {m.get("key"): m.get("value") for m in data.get("metrics") or []}
    for key, value in entry["metrics"].items():
        if metrics.get(key) != value:
            out.append(f"metric {key} is {metrics.get(key)!r}, seeded {value!r}")
    # The run's own artifact location (artifact_uri) must list the file, with its size.
    files = {f.get("path"): f for f in listing.get("files") or []}
    listed = files.get(entry["artifact"])
    if listed is None:
        out.append(f"artifact {entry['artifact']} is not in the run's artifact list")
    elif int(listed.get("file_size") or -1) != entry["artifact_size"]:
        out.append(f"artifact {entry['artifact']} is in the run's artifact list with {listed.get('file_size')} "
                   f"bytes, seeded {entry['artifact_size']}")
    if artifact is None:
        out.append(f"artifact {entry['artifact']} is missing")
    elif hashlib.sha256(artifact).hexdigest() != entry["artifact_sha256"]:
        out.append(f"artifact {entry['artifact']} has other bytes ({len(artifact)} bytes)")
    return out


def read_one(ns, pod, entry):
    """Problems of the seeded run read through pod; [] when it reads back the same."""
    run = api(ns, pod, "GET", f"runs/get?run_id={entry['run_id']}")["run"]
    experiment = api(ns, pod, "GET", f"experiments/get?experiment_id={entry['experiment_id']}")["experiment"]
    listing = api(ns, pod, "GET", f"artifacts/list?run_id={entry['run_id']}")
    status, body = pod_http(ns, pod, "GET", artifact_path(entry), ctype="application/octet-stream")
    if status not in (200, 404):   # 404 is "missing"; anything else may pass, so retry it
        raise Problem(f"{ns}: GET artifact {entry['artifact']}: {status} {body[:200]!r}")
    return run_problems(entry, run, experiment, listing, body if status == 200 else None)


def seed_one(ns):
    pod, uid = current_pod(ns)
    name = f"keelson-upgrade-seed-{uuid.uuid4().hex[:8]}"
    exp = api(ns, pod, "POST", "experiments/create", {"name": name})["experiment_id"]
    now = int(time.time() * 1000)
    run_id = api(ns, pod, "POST", "runs/create", {"experiment_id": exp, "start_time": now,
                                                  "run_name": "keelson-upgrade-seed"})["run"]["info"]["run_id"]
    api(ns, pod, "POST", "runs/log-parameter", {"run_id": run_id, "key": PARAM[0], "value": PARAM[1]})
    api(ns, pod, "POST", "runs/log-metric", {"run_id": run_id, "key": METRIC[0], "value": METRIC[1],
                                             "timestamp": now, "step": 0})
    content = f"seeded on the old release, run {run_id}\n".encode()
    entry = {"namespace": ns, "experiment_name": name, "experiment_id": exp, "run_id": run_id,
             "status": "FINISHED", "params": {PARAM[0]: PARAM[1]}, "metrics": {METRIC[0]: METRIC[1]},
             "artifact": ARTIFACT, "artifact_size": len(content),
             "artifact_sha256": hashlib.sha256(content).hexdigest()}
    status, out = pod_http(ns, pod, "PUT", artifact_path(entry), content, "application/octet-stream")
    if status != 200:
        raise Problem(f"{ns}: PUT artifact {ARTIFACT}: {status} {out[:200]!r}")
    api(ns, pod, "POST", "runs/update", {"run_id": run_id, "status": "FINISHED",
                                         "end_time": int(time.time() * 1000)})
    # Read it back on the old server too, so a seed bug can't pass for a lost run after the upgrade.
    problems = read_one(ns, pod, entry)
    if problems:
        raise Problem(f"{ns}: run {run_id} does not read back on the old release: {'; '.join(problems)}")
    entry.update(version_before=server_version(ns, pod), pod_before=pod, pod_uid_before=uid)
    return entry


def seed(out_file, namespaces):
    entries = []
    for ns in namespaces:
        entry = seed_one(ns)
        log(f"mlflow seed: {ns}: experiment {entry['experiment_id']} ({entry['experiment_name']}), run "
            f"{entry['run_id']}, param, metric and artifact {ARTIFACT}; MLflow {entry['version_before']} "
            f"in pod {entry['pod_before']} ({entry['pod_uid_before']})")
        entries.append(entry)
    with open(out_file, "w") as f:
        json.dump(entries, f, indent=1)


def read_entry(entry, expect):
    """Failure lines for one seeded run; [] when it passed."""
    ns, failed = entry["namespace"], []
    rc, _, err = kubectl("-n", ns, "rollout", "status", "deployment/mlflow", f"--timeout={ROLLOUT_TIMEOUT}",
                         timeout=360)
    if rc:
        return [f"{ns}: Deployment mlflow is not rolled out: {err.strip()[:200]}"]
    deadline, pod, problems, last = _now() + READ_TIMEOUT_SECONDS, None, None, ""
    while True:
        try:
            pod, uid = current_pod(ns)
            problems = read_one(ns, pod, entry)
            if not problems:
                break
            last = "; ".join(problems)
        except (Problem, ValueError, KeyError) as e:
            problems, last = None, f"{type(e).__name__}: {e}" if not isinstance(e, Problem) else str(e)
        if _now() >= deadline:
            break
        _sleep(10)
    if pod is None:
        return [f"{ns}: no MLflow pod to read from after {READ_TIMEOUT_SECONDS}s: {last}"]
    before, after = entry.get("version_before", "unknown"), server_version(ns, pod)
    moved = ("pin unchanged" if before == after == expect else "upgraded" if after == expect
             else "not the expected version")
    log(f"mlflow version: {ns}: {before} before, {after} after, expected {expect} ({moved})")
    log(f"mlflow pod: {ns}: {entry.get('pod_before')} ({entry.get('pod_uid_before')}) before, {pod} ({uid}) after")
    if before == "unknown":
        failed.append(f"{ns}: the MLflow version before the upgrade is unknown")
    if after != expect:
        failed.append(f"{ns}: the server runs MLflow {after}, expected {expect} (this commit's chart pin)")
    revision = app_revision(ns)
    if revision != expect:
        failed.append(f"{ns}: Application mlflow-{ns} is synced to {revision}, expected {expect}")
    if problems is None:
        failed.append(f"{ns}: run {entry['run_id']} not readable after {READ_TIMEOUT_SECONDS}s: {last}")
    elif problems:
        failed.append(f"{ns}: run {entry['run_id']}: {'; '.join(problems)}")
    return failed


def read(seed_file, expect):
    with open(seed_file) as f:
        entries = json.load(f).get("mlflow") or []
    if not entries:
        raise Problem(f"{seed_file} has no MLflow runs")
    failed = []
    for entry in entries:
        lines = read_entry(entry, expect)
        if not lines:
            log(f"ok   mlflow read-back: {entry['namespace']}: run {entry['run_id']} with its param, metric and "
                f"artifact, on MLflow {expect}")
        failed += lines
    for line in failed:
        log(f"FAIL mlflow read-back: {line}")
    return 1 if failed else 0


def main(argv):
    try:
        if len(argv) >= 3 and argv[0] == "seed":
            seed(argv[1], argv[2:])
            return 0
        if len(argv) == 4 and argv[0] == "read" and argv[2] == "--expect" and argv[3]:
            return read(argv[1], argv[3])
    except Problem as e:
        log(f"FAIL {e}")
        return 1
    print("usage: mlflow_upgrade.py seed OUT NAMESPACE... | read SEED --expect VERSION", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
