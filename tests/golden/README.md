# Golden scenarios

Each folder holds `values.yaml` (input) and `expected.yaml` (committed `helm template` output).
`make golden-check` fails when rendering differs. Regenerate with `make golden`, then **read the diff** before committing.

e2e installs a scenario's `values.yaml` as-is (`kind-core` for `make e2e MODULES=core`, see `tests/e2e/README.md`). Changing a scenario's values also changes what e2e installs.

Scenarios: `kind-core`, `domain-only`, `domain-tls-existing`, `domain-tls-external`, `connectors-oidc`, `production-oidc`, `aks-entra-external`, `connectors-github`, `tls-selfsigned`, `tls-selfsigned-component`, `tls-letsencrypt`, `connectors-profiles-groups`, `profiles-groups-connectors`, `tls-letsencrypt-workload-identity`, `tls-letsencrypt-workload-identity-component`, `knative` (the opt-in `knative-serving` and `cluster-local-gateway`, ADR 0008), `kserve` (`knative` plus the opt-in `kserve` and `kserve-ui`), `kserve-jwt` (`kserve` with `auth.clusterLocalGateway.requireJwt`, #172; `make e2e MODULES=kserve-jwt`), `cluster-local-gateway-jwt-generic` (the JWT check on `platform: generic` with `auth.serviceAccountIssuers`, #172), `kserve-domain` and `kserve-domain-tls` (the `kserve` modules with `domain`, without and with TLS, and without its `profileNamespaceLabels`, #164), `katib` (the opt-in `katib`), `trainer` (the opt-in `trainer`), `spark-operator` (the opt-in `spark-operator`, #206; `make e2e MODULES=spark`), `kind-lite` (`profiles` with Pipelines off, #205; `make e2e MODULES=lite`), `upstream-community-distribution` (chart defaults with `upstream.manifestsRepo` set to the renamed upstream repo, #201), `dashboard-links`, `dashboard-menu` and `dashboard-menu-hub` (the `dashboard` menu block, #216).
Planned: `byo-istio-certmanager`, `modules-minimal`.
