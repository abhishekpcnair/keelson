# SPDX-License-Identifier: Apache-2.0
"""The deployKF gateway hostname and ports -> Keelson domain."""
from .common import DOMAIN_RE, GW, as_port


def convert_domain(src, rep, out):
    host = src.get(f"{GW}.gateway.hostname")
    if host is None:
        return
    if isinstance(host, str) and DOMAIN_RE.fullmatch(host.lower()) and len(host) <= 253:
        out["domain"] = host.lower()
        rep.todo(
            "deployKF serves HTTPS by default. Keelson defaults to plain HTTP: choose tls.issuer "
            "(docs/configuration/domain-and-tls.md)"
        )
        rep.todo(
            f"deployKF serves other tools on subdomains of {out['domain']}. Keelson uses only "
            f"{out['domain']}; those subdomains have no Keelson equivalent"
        )
    else:
        rep.not_converted(f"{GW}.gateway.hostname", "not a valid Keelson domain (lowercase hostname, no scheme)")
    for name, std in (("http", 80), ("https", 443)):
        path = f"{GW}.gateway.ports.{name}"
        port = src.get(path)
        if port is not None and as_port(port) != std:
            rep.not_converted(path, f"Keelson serves on the Istio ingress gateway's port {std}")
    if src.has(f"{GW}.gateway.tls"):
        rep.not_converted(f"{GW}.gateway.tls", "set tls.issuer instead (docs/configuration/domain-and-tls.md)")
    if src.has(f"{GW}.gatewayService"):
        rep.not_converted(f"{GW}.gatewayService", "Keelson does not change the Istio ingress gateway Service")
