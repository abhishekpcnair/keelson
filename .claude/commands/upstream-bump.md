---
description: Bump the pinned Kubeflow release and repair modules and patches
argument-hint: <new-tag e.g. 26.10.1>
---
Bump upstream to `$ARGUMENTS`.

1. `make upstream-cache TAG=$ARGUMENTS`, and also make sure the current tag (`upstream.manifestsRef` in `charts/keelson/values.yaml`) is cached.
2. Use the `upstream-scout` subagent to compare the current tag with `$ARGUMENTS` and return an impact summary.
3. Create the branch `chore/upstream-$ARGUMENTS`. Update `upstream.manifestsRef` and `Chart.yaml` `appVersion`.
   `make schema-compat` ignores the `upstream.manifestsRef` default (`VOLATILE` in `hack/schema_compat.py`). Do not add a `docs/deprecations.md` row for it; the bump is a minor release with its own upgrade notes.
4. For every module in `charts/keelson/modules/`: check that its `source.path` exists at the new tag, and update or flag it if not. An N1 failure from `make namespaces` means: update `namespaces:` and review the AppProject diff.
5. Check that `tests/install_KinD_create_KinD_cluster_install_kustomize.sh` still exists at the new tag and still has a pinned `KIND_NODE_IMAGE="${KIND_NODE_IMAGE:-kindest/node:...@sha256:...}"` line. `hack/kind-up.sh` reads it. If it moved, update the script. If its `KIND_VERSION` or node image minor changed, update the four pins in `hack/install_kind_tools.sh` (versions and sha256 from the release `.sha256sum` / `.sha256` files, checked against the downloaded binary). When `.cache/upstream/<new tag>` is present (it is during this bump), `hack/test_install_kind_tools.sh` fails until the pins follow upstream. CI skips that check. Also diff upstream's `kind create cluster` config block (kubeadm patches and node layout) against the heredoc in `hack/kind-up.sh`, and port any changes. Update the minimum kind version in `CONTRIBUTING.md` if `KIND_VERSION` changed.
5a. For every module with `ignoreDifferences`: check that the named resource still exists in `kubectl kustomize <source.path>` at the new tag, with the same kind and name and the field still owned by another controller. For example, the dashboard's `poddefaults-webhook-mutating-webhook-configuration` must still have `caBundle: ""` and `cert-manager.io/inject-ca-from`. A renamed resource silently disables the ignore rule.
5b. Run `python3 hack/upstream_watch.py --tool-pins hack/kind-up.sh` and add its output to the PR. If a pin is newer, open a separate issue (do not bump it in this PR).
5c. Check each row of `docs/backlog.md` "Check at each upstream bump" against the new tag. Report the result for each row in the PR. If a row's reopen condition is met, reopen its issue (do not fix it in this PR).
5d. Read the `ml_metadata_store_server` image tag in `applications/pipeline` at the new tag. Skip this step if the tag has not changed. `.cache/upstream` holds only kubeflow/manifests, so read ML Metadata from `github.com/google/ml-metadata` at tag `v<image tag>` (image `1.14.0` is git tag `v1.14.0`). In that release, read the Connector/C `tag` in `ml_metadata/mysql_configure.bzl`. If the connector is newer than `v3.0.8-release`, re-read its `X509_check_host` call in `libmariadb/secure/openssl.c` (the length must not be 0) and report the result on #146.
5e. In `tests/e2e/trainer.sh`, re-check `SDK_PINS` against the `pip install` line in upstream's `tests/trainer_test.sh`, and `TRAINER_SELECTOR`, `WEBHOOK_CONFIGS` and `WEBHOOK_COUNT` against `kubectl kustomize applications/trainer/overlays`. Also check that `common/kubeflow-namespace/base/kubeflow-system/trainer-webhook.yaml` still selects `service.istio.io/canonical-name: trainer`.
5f. Re-read the client tool pins in `docs/guides/client-tools.md` at the new tag: the `kfp` and `kfp-kubernetes` pins in upstream's `.github/workflows/pipeline_test.yaml`, the `pip install` line in `tests/trainer_test.sh` (and what an unpinned `kubeflow` resolves to with it), the `jupyter-scipy` default image in `applications/workspaces/upstream/controller/samples/jupyterlab_v1beta1_workspacekind.yaml`, and the newest `kubeflow-kale` release that accepts the new `kfp` pin. Update the page in this PR and say which pins changed.
5g. Refresh the Kubeflow version cells in `docs/comparison.md` (every `26.10.0` that names Keelson's or upstream's current version) and its "As of" date.

5h. For every module with an `upstreamHelmChart`: re-check criteria C1, C2 and C5 of `docs/adr/0010-upstream-kubeflow-helm-charts.md` against the chart at the new tag. Update the ADR's status table in this PR, or write "no change" in the PR. If a module newly meets C1 to C5, open an issue (do not switch it in this PR). This step never blocks the bump.

6. For every patch: check that it still applies (`make golden`). If upstream fixed the issue, delete the patch and note this.
7. `make verify`, then `make e2e`.
8. Open the PR with the scout's impact summary, the golden diff summary and the e2e result. Add the labels `type/upstream-bump` and `needs-e2e`.
