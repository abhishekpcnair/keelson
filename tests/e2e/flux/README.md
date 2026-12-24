# Flux checks

Checks that run only under Flux, after `make e2e`, on the same cluster (ADR 0012 point 12).
`tests/e2e/flux_checks.sh` runs them. `hack/e2e_matrix.py` adds that script to the follow-on checks of every `@flux` scope.

| Check | Shows |
|---|---|
| `50-engine-guard.sh` | Helm with engine `flux` fails when Keelson's ArgoCD Applications are in the cluster (#397) |

## Add a check

1. Name the file `NN-what-it-checks.sh`. The runner goes in name order, so the number sets the order. A check that uninstalls Keelson gets a high number.
2. Make it executable: `chmod +x`. The runner fails on a file that is not.
3. Say which scopes it is for, in one header line. The runner fails on a file without it.

```sh
#!/usr/bin/env bash
# scopes: profiles:helm@flux tls:helm@flux
```

The runner compares the line with `E2E_SCOPE`, the scope of the job. It prints `RUN <file>` for a match and `SKIP <file>: <reason>` for the rest.
A check reads Flux state only through the `engine_*` functions of `../lib/engine.sh`.

## Run them by hand

```sh
E2E_ENGINE=flux E2E_SCOPE=core:helm@flux tests/e2e/flux_checks.sh
```
