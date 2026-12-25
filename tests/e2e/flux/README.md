# Flux checks

Checks that run only under Flux, after `make e2e`, on the same cluster (ADR 0012 point 12).
`tests/e2e/flux_checks.sh` runs them. `hack/e2e_matrix.py` adds that script to the follow-on checks of every `@flux` scope.

The runner fails when no check ran for the scope of the job. So every `@flux` scope that CI runs needs at least one check here.

| Check | Scopes | What it shows |
|---|---|---|
| `20-profile-added.sh` | `profiles:helm@flux` | A profile added to a running install settles, with a forced retry of the access release (ADR 0012 point 6). |
| `30-ignore.sh` | `core:helm@flux`, `profiles:helm@flux` | Flux leaves runtime-owned fields alone after three forced reconciles and one real apply, and their owners can still write them (ADR 0012 point 5). |
| `32-ignore-knative.sh` | `knative:helm@flux` | Flux never changes the `rules` of the two Knative webhook configurations, also not for a moment, and Knative can still write them. It also fails when kustomize-controller restarted (#434). |
| `40-upgrade-order.sh` | `profiles:helm@flux` | One upgrade that changes a Kustomization and both profile releases settles (ADR 0012 point 4). |
| `50-engine-guard.sh` | `core:helm@flux` | Helm with engine `flux` fails when Keelson's ArgoCD Applications are in the cluster, in any namespace (#397, #429). |
| `55-old-flux-guard.sh` | `core:helm@flux` | A real `helm upgrade` and `helm install` fail and change nothing when the Kustomization CRD has no `spec.ignore` (#429). It restores the CRD. |
| `60-helmrelease.sh` | `profiles:helmrelease@flux` | Keelson installed by the HelmRelease example of `docs/flux.md` (#441). Ownership: the Helm release owns every Keelson Flux object, and the chart source of the component releases has the version without the `+<digest>` of helm-controller. A values change and a new `ref.tag` settle. The engine-change guard refuses a change while a stand-in Keelson Application exists, and nothing lands. A suspended HelmRelease is deleted without an uninstall and adopts the release when applied again. It ends with the removal of the HelmRelease: workloads and data stay, access goes. After every step, no object was lost or replaced by UID. |
| `62-kserve-webhook-down.sh` | `kserve:helm@flux` | With `kserve-controller-manager` at 0 replicas, a reconcile of `kserve` fails on the webhook after its first stage (CRDs, ClusterRoles, Namespaces), and a model pod and an InferenceService are refused. A changed value then waits, until the one command of `docs/flux.md` ("KServe controller down") lets Flux apply it. It runs that command as the page prints it, and it restores the cluster on every exit (#435). |
| `90-data-safety.sh` | `core:helm@flux`, `profiles:helm@flux`, `tls:helm@flux`, `knative:helm@flux`, `kserve:helm@flux`, `kserve-jwt:helm@flux` | No workload or data is deleted when a Flux object goes (ADR 0012 point 3). It ends with `helm uninstall keelson`. |

## Add a check

1. Name the file `NN-what-it-checks.sh`. The runner goes in name order, so the number sets the order. A check that uninstalls Keelson gets a high number.
2. Make it executable: `chmod +x`. The runner fails on a file that is not.
3. Say which scopes it is for, in one header line. The runner fails on a file without it.

```sh
#!/usr/bin/env bash
# scopes: profiles:helm@flux tls:helm@flux
```

The runner compares the line with `E2E_SCOPE`, the scope of the job. It prints `RUN <file>` for a match and `SKIP <file>: <reason>` for the rest.
A check reads readiness through the `engine_*` functions of `../lib/engine.sh`. The interface has no function to suspend or delete a Flux object, or to read an inventory. A check that needs one of these calls `kubectl` with the full resource name.

## Run them by hand

```sh
E2E_ENGINE=flux E2E_SCOPE=core:helm@flux tests/e2e/flux_checks.sh
```
