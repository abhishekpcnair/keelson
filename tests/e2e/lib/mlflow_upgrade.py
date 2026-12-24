#!/usr/bin/env python3
"""The MLflow part of the e2e upgrade test (#373), run by tests/e2e/lib/upgrade_hooks.sh.

  seed OUT NAMESPACE...   On the old release: through each namespace's MLflow server, create one
                          experiment and one FINISHED run with a param, a metric and a small
                          artifact, and read them back once. Write the list of seeded runs to OUT.
  read SEED               After the upgrade: wait for each Deployment mlflow, then read every run of
                          SEED back through the new server: same run ID and experiment, status, param,
                          metric and artifact bytes. Exit 1 on any difference.

Both log the MLflow server version (`mlflow.__version__` in the server's pod). Equal versions before and
after are fine: most releases do not move MLflow.

Every call runs inside the server's own pod (kubectl exec, localhost:5000), as tests/e2e/mlflow.py's
mlflow_call does, so it needs no gateway, Dex login or token. Standard library only: the seed step runs
before this commit's e2e venv exists.
"""
import base64
import hashlib
import json
import subprocess
import sys
import time
import uuid

PARAM = ("keelson.seed", "373")
METRIC = ("keelson_seed_metric", 0.373)
ARTIFACT = "keelson-seed.txt"
READ_TIMEOUT_SECONDS = 300   # the new server can still be starting right after Healthy
ROLLOUT_TIMEOUT = "600s"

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


def parse_http(out):
    """(status, body bytes) from POD_HTTP's output."""
    status, _, body = out.strip().partition("\n")
    if not status.isdigit():
        raise Problem(f"unexpected output from the in-pod call: {out[:200]!r}")
    return int(status), base64.b64decode(body.strip() or "")


def pod_http(ns, method, path, body=b"", ctype="application/json"):
    """(status, body bytes) from the MLflow server of ns, called inside its pod. path is under /mlflow/<ns>/."""
    url = f"http://localhost:5000/mlflow/{ns}/{path}"
    rc, out, err = kubectl("-n", ns, "exec", "deploy/mlflow", "-c", "mlflow", "--", "python", "-c", POD_HTTP,
                           method, url, base64.b64encode(body).decode() if body else "", ctype)
    if rc:
        raise Problem(f"{ns}: kubectl exec for {method} {path}: {err.strip()[:300]}")
    return parse_http(out)


def api(ns, method, endpoint, payload=None):
    """JSON from api/2.0/mlflow/<endpoint>; a status other than 200 is a Problem."""
    body = json.dumps(payload).encode() if payload is not None else b""
    status, out = pod_http(ns, method, f"api/2.0/mlflow/{endpoint}", body)
    if status != 200:
        raise Problem(f"{ns}: {method} {endpoint}: {status} {out[:200]!r}")
    return json.loads(out or b"{}")


def artifact_path(entry):
    return (f"api/2.0/mlflow-artifacts/artifacts/{entry['experiment_id']}/{entry['run_id']}"
            f"/artifacts/{entry['artifact']}")


def server_version(ns):
    rc, out, err = kubectl("-n", ns, "exec", "deploy/mlflow", "-c", "mlflow", "--", "python", "-c",
                           "import mlflow; print(mlflow.__version__)")
    return out.strip() if rc == 0 and out.strip() else f"unknown ({err.strip()[:120]})"


def run_problems(entry, run, artifact):
    """What differs between the seed entry and a runs/get answer plus the artifact bytes. Empty: the same."""
    out = []
    info, data = run.get("info") or {}, run.get("data") or {}
    for key in ("run_id", "experiment_id", "status"):
        if info.get(key) != entry[key]:
            out.append(f"{key} is {info.get(key)!r}, seeded {entry[key]!r}")
    params = {p.get("key"): p.get("value") for p in data.get("params") or []}
    for key, value in entry["params"].items():
        if params.get(key) != value:
            out.append(f"param {key} is {params.get(key)!r}, seeded {value!r}")
    metrics = {m.get("key"): m.get("value") for m in data.get("metrics") or []}
    for key, value in entry["metrics"].items():
        if metrics.get(key) != value:
            out.append(f"metric {key} is {metrics.get(key)!r}, seeded {value!r}")
    if artifact is None:
        out.append(f"artifact {entry['artifact']} is missing")
    elif hashlib.sha256(artifact).hexdigest() != entry["artifact_sha256"]:
        out.append(f"artifact {entry['artifact']} has other bytes ({len(artifact)} bytes)")
    return out


def read_one(ns, entry):
    """(runs/get answer, artifact bytes or None) through the server of ns."""
    run = api(ns, "GET", f"runs/get?run_id={entry['run_id']}")["run"]
    status, body = pod_http(ns, "GET", artifact_path(entry), ctype="application/octet-stream")
    return run, (body if status == 200 else None)


def seed_one(ns):
    name = f"keelson-upgrade-seed-{uuid.uuid4().hex[:8]}"
    exp = api(ns, "POST", "experiments/create", {"name": name})["experiment_id"]
    now = int(time.time() * 1000)
    run_id = api(ns, "POST", "runs/create", {"experiment_id": exp, "start_time": now,
                                             "run_name": "keelson-upgrade-seed"})["run"]["info"]["run_id"]
    api(ns, "POST", "runs/log-parameter", {"run_id": run_id, "key": PARAM[0], "value": PARAM[1]})
    api(ns, "POST", "runs/log-metric", {"run_id": run_id, "key": METRIC[0], "value": METRIC[1],
                                        "timestamp": now, "step": 0})
    content = f"seeded on the old release, run {run_id}\n".encode()
    entry = {"namespace": ns, "experiment_name": name, "experiment_id": exp, "run_id": run_id,
             "status": "FINISHED", "params": {PARAM[0]: PARAM[1]}, "metrics": {METRIC[0]: METRIC[1]},
             "artifact": ARTIFACT, "artifact_sha256": hashlib.sha256(content).hexdigest()}
    status, out = pod_http(ns, "PUT", artifact_path(entry), content, "application/octet-stream")
    if status != 200:
        raise Problem(f"{ns}: PUT artifact {ARTIFACT}: {status} {out[:200]!r}")
    api(ns, "POST", "runs/update", {"run_id": run_id, "status": "FINISHED", "end_time": int(time.time() * 1000)})
    # Read it back on the old server too, so a seed bug can't pass for a lost run after the upgrade.
    problems = run_problems(entry, *read_one(ns, entry))
    if problems:
        raise Problem(f"{ns}: run {run_id} does not read back on the old release: {'; '.join(problems)}")
    entry["version_before"] = server_version(ns)
    return entry


def seed(out_file, namespaces):
    entries = []
    for ns in namespaces:
        entry = seed_one(ns)
        log(f"mlflow seed: {ns}: experiment {entry['experiment_id']} ({entry['experiment_name']}), run "
            f"{entry['run_id']}, param, metric and artifact {ARTIFACT}; MLflow {entry['version_before']}")
        entries.append(entry)
    with open(out_file, "w") as f:
        json.dump(entries, f, indent=1)


def read(seed_file):
    with open(seed_file) as f:
        entries = json.load(f).get("mlflow") or []
    if not entries:
        raise Problem(f"{seed_file} has no MLflow runs")
    failed = []
    for entry in entries:
        ns = entry["namespace"]
        rc, _, err = kubectl("-n", ns, "rollout", "status", "deployment/mlflow", f"--timeout={ROLLOUT_TIMEOUT}",
                             timeout=660)
        if rc:
            failed.append(f"{ns}: Deployment mlflow is not rolled out: {err.strip()[:200]}")
            continue
        deadline, last = time.time() + READ_TIMEOUT_SECONDS, ""
        while True:
            try:
                run, artifact = read_one(ns, entry)
                break
            except Problem as e:
                last = str(e)
            if time.time() > deadline:
                run = None
                break
            time.sleep(10)
        after = server_version(ns)
        moved = "unchanged" if after == entry.get("version_before") else "upgraded"
        log(f"mlflow version: {ns}: {entry.get('version_before')} before, {after} after ({moved})")
        if run is None:
            failed.append(f"{ns}: run {entry['run_id']} not readable after {READ_TIMEOUT_SECONDS}s: {last}")
            continue
        problems = run_problems(entry, run, artifact)
        if problems:
            failed.append(f"{ns}: run {entry['run_id']}: {'; '.join(problems)}")
        else:
            log(f"ok   mlflow read-back: {ns}: run {entry['run_id']} with its param, metric and artifact")
    for line in failed:
        log(f"FAIL mlflow read-back: {line}")
    return 1 if failed else 0


def main(argv):
    try:
        if len(argv) >= 3 and argv[0] == "seed":
            seed(argv[1], argv[2:])
            return 0
        if len(argv) == 2 and argv[0] == "read":
            return read(argv[1])
    except Problem as e:
        log(f"FAIL {e}")
        return 1
    print("usage: mlflow_upgrade.py seed OUT NAMESPACE... | read SEED", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
