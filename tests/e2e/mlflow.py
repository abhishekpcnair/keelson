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
"""
import importlib.util
import json
import os
import pathlib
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
    print('{"mlflow-smoke": "passed"}')


if __name__ == "__main__":
    main()
