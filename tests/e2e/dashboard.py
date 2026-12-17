#!/usr/bin/env python3
"""Smoke test for the dashboard module (issue #7).

Assumes a running Keelson install with the istio-ingressgateway port-forwarded to
KEELSON_ENDPOINT (default http://localhost:8080), as upstream's tests do, and kubectl
pointing at the cluster. When `domain` is set, the Gateway serves only that domain, and
KEELSON_ENDPOINT is http(s)://<domain>:<port> (tests/e2e/lib.sh, #230): every connection to <domain>,
on any port, goes to 127.0.0.1:<port>. With GATEWAY_TLS=1 certificates are not verified (the tls
scope's certificate is self-signed).

Dex login uses upstream's DexSessionManager from
.cache/upstream/<tag>/tests/dex_login_test.py (imported, not copied: CLAUDE.md rule 1).

Checks:
  1. GET / returns 200 HTML (the dashboard, reached through oauth2-proxy).
  2. GET /api/workgroup/env-info returns JSON whose `user` is the Dex user, which proves
     the kubeflow-userid header path through Istio. A `403 RBAC: access denied` right after the
     login is retried (5 tries, 5 s apart, never silent; #139). Any other status fails at once.
  3. Every PodDefault webhook has a non-empty caBundle, and still has one after a forced
     sync of the `dashboard` Application (a sync re-applies the upstream caBundle: "", so this
     is what proves RespectIgnoreDifferences works); the Application stays Synced.
  4. GET /api/dashboard-links equals data.links of the live ConfigMap kubeflow/dashboard-config, and
     that equals the menu Keelson rendered: the value of the dashboard Application's patch on
     /data/links when it has one, else restated/dashboard-links.yaml (upstream's). Parsed JSON, never
     bytes: the patch's JSON has sorted keys (#216, ruling point 5).
"""
import importlib.util
import json
import os
import pathlib
import socket
import subprocess
import sys
import time
import urllib.parse

import requests
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
TAG = yaml.safe_load((ROOT / "charts/keelson/values.yaml").read_text())["upstream"]["manifestsRef"]
UPSTREAM_TESTS = ROOT / ".cache/upstream" / TAG / "tests"
ENDPOINT = os.environ.get("KEELSON_ENDPOINT", "http://localhost:8080")
DEX_USER = os.environ.get("KEELSON_DEX_USER", "user@example.com")      # upstream static test user (Kind only)
DEX_PASSWORD = os.environ.get("KEELSON_DEX_PASSWORD", "12341234")      # upstream default; not a Keelson secret
ARGOCD_NS = os.environ.get("KEELSON_ARGOCD_NAMESPACE", "argocd")
WEBHOOK = "poddefaults-webhook-mutating-webhook-configuration"
SYNC_TIMEOUT_SECONDS = int(os.environ.get("KEELSON_SYNC_TIMEOUT_SECONDS", "300"))
ENV_INFO_TRIES = 5
ENV_INFO_WAIT_SECONDS = 5
GATEWAY_DENY_BODY = "RBAC: access denied"
GATEWAY_TLS = os.environ.get("GATEWAY_TLS") == "1"
VERIFY_TLS = not GATEWAY_TLS


def load_upstream_dex():
    path = UPSTREAM_TESTS / "dex_login_test.py"
    if not path.exists():
        sys.exit(f"{path} not found; run 'make upstream-cache'")
    spec = importlib.util.spec_from_file_location("upstream_dex_login_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DexSessionManager


def route_to_port_forward(endpoint, getaddrinfo=socket.getaddrinfo):
    """Return a getaddrinfo that sends <endpoint host>, on any port, to 127.0.0.1:<endpoint port>.

    The same as curl --connect-to ::127.0.0.1:<port> in tests/e2e/lib.sh (#230): TLS SNI and the
    Host header keep the domain, and a redirect to https://<domain>/ (port 443) reaches the
    port-forward too.
    """
    url = urllib.parse.urlsplit(endpoint)
    host, port = url.hostname, url.port

    def local_getaddrinfo(h, p, *args, **kwargs):
        if h == host:
            return getaddrinfo("127.0.0.1", port, *args, **kwargs)
        return getaddrinfo(h, p, *args, **kwargs)

    return local_getaddrinfo


def kubectl(*args):
    return subprocess.run(["kubectl", *args], check=True, capture_output=True, text=True).stdout.strip()


def ca_bundles():
    """caBundle of every webhook, from -o json so an empty value on any webhook shows up."""
    cfg = json.loads(kubectl("get", "mutatingwebhookconfiguration", WEBHOOK, "-o", "json"))
    return [w.get("clientConfig", {}).get("caBundle", "") for w in cfg.get("webhooks", [])]


def app(jsonpath):
    return kubectl("-n", ARGOCD_NS, "get", "applications.argoproj.io", "dashboard", "-o", f"jsonpath={jsonpath}")


def expected_links(spec, restated_text):
    """(parsed menu, where it comes from): the Application's /data/links patch on ConfigMap
    dashboard-config, else the `links` of restated/dashboard-links.yaml (#216)."""
    for p in ((spec.get("source") or {}).get("kustomize") or {}).get("patches") or []:
        if (p.get("target") or {}).get("name") == "dashboard-config":
            for op in yaml.safe_load(p.get("patch") or "") or []:
                if op.get("path") == "/data/links":
                    return json.loads(op["value"]), "the dashboard Application's patch"
    return json.loads(yaml.safe_load(restated_text)["links"]), "restated/dashboard-links.yaml"


SMOKE_USER = "keelson-dashboard-smoke"


def force_sync():
    """Start a sync of the dashboard Application and wait until that sync has finished.

    Wait first until no operation runs (ArgoCD refuses a new operation while one is in progress).
    Then find our own operation by initiatedBy.username and a new start time.
    """
    deadline = time.time() + SYNC_TIMEOUT_SECONDS
    while app("{.status.operationState.phase}") == "Running" and time.time() < deadline:
        time.sleep(5)
    if app("{.status.operationState.phase}") == "Running":
        return "Blocked: an earlier ArgoCD operation was still running after the timeout"
    before = app("{.status.operationState.startedAt}")
    kubectl("-n", ARGOCD_NS, "patch", "applications.argoproj.io", "dashboard", "--type", "merge", "-p",
            json.dumps({"operation": {"initiatedBy": {"username": SMOKE_USER},
                                      "sync": {"revision": app("{.spec.source.targetRevision}")}}}))
    while time.time() < deadline:
        user = app("{.status.operationState.operation.initiatedBy.username}")
        phase, started = app("{.status.operationState.phase}"), app("{.status.operationState.startedAt}")
        # A new start time too: an operation left by an earlier smoke run has our username already.
        if user == SMOKE_USER and started != before and phase in ("Succeeded", "Failed", "Error"):
            return phase
        time.sleep(5)
    return "Timeout"


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        sys.exit(1)


def get_json(r):
    try:
        return r.json()
    except ValueError:
        return {}


def get_env_info(get, sleep=time.sleep, tries=ENV_INFO_TRIES, wait=ENV_INFO_WAIT_SECONDS):
    """GET env-info once, retrying only a gateway `403 RBAC: access denied` (#139).

    `get` is a no-argument callable that returns a requests-like response. Returns
    (response, number of tries). Every retry prints a WARN line, and a retry that
    ended in 200 also writes a GitHub annotation, so a flake is never silent.
    Any other status, and a 403 with another body, is returned at once.
    """
    statuses = []
    for n in range(1, tries + 1):
        r = get()
        statuses.append(r.status_code)
        if r.status_code != 403 or r.text.strip() != GATEWAY_DENY_BODY:
            break
        if n < tries:
            print(f"WARN env-info try {n}/{tries}: 403 {GATEWAY_DENY_BODY}", flush=True)
            sleep(wait)
    else:
        h = r.headers
        print(f"env-info statuses: {statuses}; last: server={h.get('server')!r} "
              f"www-authenticate={h.get('www-authenticate')!r} content-type={h.get('content-type')!r}", flush=True)
        return r, tries
    if r.status_code != 200:
        h = r.headers
        print(f"env-info {r.status_code}: content-type={h.get('content-type')!r} "
              f"www-authenticate={h.get('www-authenticate')!r} server={h.get('server')!r} "
              f"body={r.text[:200]!r}", flush=True)
    elif n > 1:
        print(f"WARN env-info needed {n} tries", flush=True)
        print(f"::warning title=dashboard env-info needed {n} tries::see #139", flush=True)
    return r, n


def main():
    if urllib.parse.urlsplit(ENDPOINT).hostname not in ("localhost", "127.0.0.1"):
        socket.getaddrinfo = route_to_port_forward(ENDPOINT)
    cookies = load_upstream_dex()(ENDPOINT, DEX_USER, DEX_PASSWORD,
                                  skip_tls_verify=not VERIFY_TLS).get_session_cookies()
    check(bool(cookies), "Dex login returned session cookies")
    headers = {"Cookie": cookies}

    # allow_redirects=False: a redirect to the Dex login page would otherwise look like a 200.
    r = requests.get(f"{ENDPOINT}/", headers=headers, timeout=15, allow_redirects=False, verify=VERIFY_TLS)
    check(r.status_code == 200 and "text/html" in r.headers.get("content-type", ""),
          f"GET / -> {r.status_code} {r.headers.get('content-type', '')}")

    r, env_tries = get_env_info(
        lambda: requests.get(f"{ENDPOINT}/api/workgroup/env-info", headers=headers, timeout=15, allow_redirects=False,
                             verify=VERIFY_TLS))
    user = get_json(r).get("user") if r.status_code == 200 else None
    check(user == DEX_USER, f"GET /api/workgroup/env-info -> {r.status_code}, user={user!r}")

    bundles = ca_bundles()
    check(bool(bundles) and all(bundles), f"caBundle injected by cert-manager on all {len(bundles)} webhook(s)")
    phase = force_sync()
    check(phase == "Succeeded", f"forced sync of the dashboard Application: {phase}")
    bundles = ca_bundles()
    check(bool(bundles) and all(bundles), "caBundle still set on every webhook after the forced sync")
    sync = app("{.status.sync.status}")
    check(sync == "Synced", f"dashboard Application sync status: {sync}")

    spec = json.loads(kubectl("-n", ARGOCD_NS, "get", "applications.argoproj.io", "dashboard", "-o", "json"))["spec"]
    want, source = expected_links(spec, (ROOT / "charts/keelson/restated/dashboard-links.yaml").read_text())
    live = json.loads(kubectl("-n", "kubeflow", "get", "configmap", "dashboard-config", "-o", "jsonpath={.data.links}"))
    check(live == want, f"ConfigMap dashboard-config links equal {source}")
    r = requests.get(f"{ENDPOINT}/api/dashboard-links", headers=headers, timeout=15, allow_redirects=False,
                     verify=VERIFY_TLS)
    check(r.status_code == 200 and get_json(r) == live,
          f"GET /api/dashboard-links -> {r.status_code}, equal to the live ConfigMap: {get_json(r) == live}")
    print(json.dumps({"dashboard-smoke": "passed", "env-info-tries": env_tries, "menu": source}))


if __name__ == "__main__":
    main()
