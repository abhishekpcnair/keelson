#!/usr/bin/env python3
"""Owner check for the Model Registry REST API (#173). Run by tests/e2e/model-registry.sh, step 3.

The Dex user (user@example.com, owner of the registry's profile) logs in, then
GET /api/model_registry/v1alpha3/registered_models through the gateway must return 200. Keelson's
patch admits only the profile's own ServiceAccounts in upstream's gateway rule, so this 200 comes
from the profile controller's ns-owner-access-istio policy (kubeflow-userid = owner).

Dex login, the endpoint routing and GATEWAY_TLS come from dashboard.py (imported). It loads
upstream's DexSessionManager from .cache/upstream/<tag>/tests/dex_login_test.py (CLAUDE.md rule 1).
A `403 RBAC: access denied` right after the login is retried, as dashboard.py does (#139).
"""
import pathlib
import socket
import sys
import time
import urllib.parse

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import dashboard as d  # noqa: E402

API = "/api/model_registry/v1alpha3/registered_models"
TRIES, WAIT_SECONDS = 5, 5


def main():
    if urllib.parse.urlsplit(d.ENDPOINT).hostname not in ("localhost", "127.0.0.1"):
        socket.getaddrinfo = d.route_to_port_forward(d.ENDPOINT)
    cookies = d.load_upstream_dex()(d.ENDPOINT, d.DEX_USER, d.DEX_PASSWORD,
                                    skip_tls_verify=not d.VERIFY_TLS).get_session_cookies()
    d.check(bool(cookies), "Dex login returned session cookies")
    for n in range(1, TRIES + 1):
        r = requests.get(f"{d.ENDPOINT}{API}", headers={"Cookie": cookies}, timeout=15,
                         allow_redirects=False, verify=d.VERIFY_TLS)
        if r.status_code != 403 or r.text.strip() != d.GATEWAY_DENY_BODY or n == TRIES:
            break
        print(f"WARN {API} try {n}/{TRIES}: 403 {d.GATEWAY_DENY_BODY}", flush=True)
        time.sleep(WAIT_SECONDS)
    d.check(r.status_code == 200, f"GET {API} as the profile owner {d.DEX_USER} -> {r.status_code} "
            f"{r.text[:200]!r} (tries: {n})")
    if n > 1:
        print(f"::warning title=model-registry owner check needed {n} tries::see #139", flush=True)


if __name__ == "__main__":
    main()
