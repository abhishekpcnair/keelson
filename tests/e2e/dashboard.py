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
     sync of `dashboard` (a sync re-applies the upstream caBundle: "", so this is what proves that
     the engine ignores the field); `dashboard` is still ready. Flux writes only what has drifted,
     so under Flux the check first breaks a label on the webhook, and the label must be back (#396).
  4. GET /api/dashboard-links equals data.links of the live ConfigMap kubeflow/dashboard-config, which
     equals the /data/links patch the engine applies to the module, else restated/dashboard-links.yaml. Parsed
     JSON, never bytes (#216, ruling point 5).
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
WEBHOOK = "poddefaults-webhook-mutating-webhook-configuration"
FLUX = os.environ.get("E2E_ENGINE") == "flux"
OWNER_LABEL = "kustomize.toolkit.fluxcd.io/name"   # Flux sets it on every object it applies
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


def owner_label(value=None):
    """The webhook's Flux owner label. With a value: set it first, as a manager that is not kubectl's."""
    if value:
        kubectl("label", "mutatingwebhookconfiguration", WEBHOOK, f"{OWNER_LABEL}={value}", "--overwrite",
                "--field-manager=keelson-e2e")
    cfg = json.loads(kubectl("get", "mutatingwebhookconfiguration", WEBHOOK, "-o", "json"))
    return cfg["metadata"].get("labels", {}).get(OWNER_LABEL)


def engine(*args):
    """Run one engine_* function of tests/e2e/lib/engine.sh. Returns (it succeeded, its output or its error)."""
    r = subprocess.run([str(ROOT / "tests/e2e/lib/engine_cli.sh"), *map(str, args)], capture_output=True, text=True)
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()


def engine_state(name):
    """(state, detail) of one delivery object: state is ready, progress or failed."""
    ok, out = engine("engine_status", name)
    fields = out.split(maxsplit=4)
    return (fields[2], fields[4]) if ok and len(fields) == 5 else ("unknown", out)


def expected_links(patches, restated_text):
    """(parsed menu, where it comes from): the /data/links patch on ConfigMap dashboard-config
    in the module's patches (engine_module_patches), else the `links` of restated/dashboard-links.yaml (#216)."""
    for p in patches:
        if (p.get("target") or {}).get("name") == "dashboard-config":
            for op in yaml.safe_load(p.get("patch") or "") or []:
                if op.get("path") == "/data/links":
                    return json.loads(op["value"]), "the dashboard module's patch"
    return json.loads(yaml.safe_load(restated_text)["links"]), "restated/dashboard-links.yaml"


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
    if FLUX:
        check(owner_label("keelson-e2e-broken") == "keelson-e2e-broken", f"broke the label {OWNER_LABEL} on the webhook")
    ok, out = engine("engine_sync", "dashboard", SYNC_TIMEOUT_SECONDS)
    check(ok, f"forced sync of dashboard: {'Succeeded' if ok else out}")
    if FLUX:
        check(owner_label() == "dashboard", f"the sync applied the webhook again: {OWNER_LABEL}={owner_label()}")
    bundles = ca_bundles()
    check(bool(bundles) and all(bundles), "caBundle still set on every webhook after the forced sync")
    state, detail = engine_state("dashboard")
    check(state == "ready", f"dashboard after the forced sync: {state} ({detail})")

    ok, out = engine("engine_module_patches", "dashboard")
    check(ok, "read the patches of the dashboard module" + ("" if ok else f": {out}"))
    want, source = expected_links(json.loads(out), (ROOT / "charts/keelson/restated/dashboard-links.yaml").read_text())
    live = json.loads(kubectl("-n", "kubeflow", "get", "configmap", "dashboard-config", "-o", "jsonpath={.data.links}"))
    check(live == want, f"ConfigMap dashboard-config links equal {source}")
    r = requests.get(f"{ENDPOINT}/api/dashboard-links", headers=headers, timeout=15, allow_redirects=False,
                     verify=VERIFY_TLS)
    check(r.status_code == 200 and get_json(r) == live,
          f"GET /api/dashboard-links -> {r.status_code}, equal to the live ConfigMap: {get_json(r) == live}")
    print(json.dumps({"dashboard-smoke": "passed", "env-info-tries": env_tries, "menu": source}))


if __name__ == "__main__":
    main()
