PROJECT_NAME ?= keelson
CHART        := charts/$(PROJECT_NAME)
GOLDEN_DIR   := tests/golden
RENDER_DIR   := .cache/render
# Recursive (=) on purpose: python runs only when a target expands TAG, not on `make help`.
PINNED_TAG    = $(shell python3 -c "import yaml;print(yaml.safe_load(open('$(CHART)/values.yaml'))['upstream']['manifestsRef'])")
TAG          ?= $(PINNED_TAG)
MODULES      ?= all
KUBECONFORM_SCHEMAS := -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'

.PHONY: help verify lint schema golden golden-check kubeconform helm-check chart-cache rules kustomize-check namespaces health-check values-ref values-ref-check schema-compat golden-compat error-codes artifacthub-check status e2e e2e-upgrade doctor demo demo-stop print-tag docs docs-serve docs-requirements kind-up kind-down kind-cache-down kind-cache-registries kind-cache-registries-check upstream-cache upstream-watch image-sizes clean

help: ## Show targets
	@grep -E '^[a-z0-9-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-28s %s\n", $$1, $$2}'

verify: lint schema golden-check kubeconform helm-check rules kustomize-check namespaces health-check values-ref-check schema-compat golden-compat error-codes artifacthub-check ## All local gates (required before a PR)

lint: ## helm lint
	helm lint $(CHART)

# Each tests/schema/reject/<name>.yaml must fail to render, with its "# expect: <text>" in the error.
schema: ## Check that the schema rejects bad values
	@fail=0; for f in tests/schema/reject/*.yaml; do \
	  want=$$(sed -n 's/^# expect: //p' $$f | head -n1); \
	  if [ -z "$$want" ]; then echo "schema: $$f has no '# expect:' line"; fail=1; \
	  elif out=$$(helm template keelson $(CHART) -f $$f 2>&1); then echo "schema: $$f rendered but should fail"; fail=1; \
	  elif echo "$$out" | grep -qF -- "$$want"; then echo "schema: $$f rejected"; \
	  else echo "schema: $$f failed without '$$want':"; echo "$$out"; fail=1; fi; \
	done; exit $$fail

# Each scenario: tests/golden/<name>/values.yaml → expected.yaml
# The render command must stay the same as helm_render() in hack/golden_compat.py.
golden: ## Regenerate golden snapshots (review the diff!)
	@for d in $(GOLDEN_DIR)/*/; do [ -f $$d/values.yaml ] || continue; \
	  echo "render $$d"; helm template keelson $(CHART) -f $$d/values.yaml > $$d/expected.yaml; done

golden-check: ## Fail if rendered output differs from snapshots
	@mkdir -p $(RENDER_DIR); fail=0; \
	for d in $(GOLDEN_DIR)/*/; do [ -f $$d/values.yaml ] || continue; n=$$(basename $$d); \
	  helm template keelson $(CHART) -f $$d/values.yaml > $(RENDER_DIR)/$$n.yaml || fail=1; \
	  diff -u $$d/expected.yaml $(RENDER_DIR)/$$n.yaml || { echo "golden mismatch: $$n (run 'make golden' and review)"; fail=1; }; \
	done; exit $$fail

kubeconform: ## Validate rendered manifests
	@ls $(RENDER_DIR)/*.yaml >/dev/null 2>&1 || { echo "no rendered scenarios yet"; exit 0; }; \
	kubeconform -strict -summary $(KUBECONFORM_SCHEMAS) $(RENDER_DIR)/*.yaml

# Third-party charts (ADR 0005) into .cache/charts/ (gitignored). Fails if a pulled chart's digest
# differs from the module's source.helm.digest.
chart-cache: ## Pull the pinned third-party Helm charts into .cache/charts (checks each digest)
	python3 hack/helm_check.py pull --modules $(CHART)/modules --out .cache/charts

# Renders each helm Application in $(RENDER_DIR) offline from .cache/charts. Without the cache it
# prints SKIP and passes, except with CI=true.
helm-check: ## Render third-party chart Applications from the chart cache and check their output
	python3 -m unittest hack/test_helm_check.py
	python3 hack/helm_check.py check --rendered $(RENDER_DIR) --cache .cache/charts

rules: ## Check design rules on rendered output and patches
	python3 -m unittest hack/test_check_rules.py
	python3 -m unittest hack/test_gen_values_ref.py
	python3 -m unittest hack/test_upstream_watch.py
	python3 -m unittest hack/test_list_images.py
	python3 -m unittest hack/test_image_digests.py
	python3 -m unittest hack/test_unpublished_images.py
	python3 -m unittest hack/test_config_images.py
	python3 -m unittest hack/test_image_watch.py
	python3 -m unittest hack/test_release_notes.py
	python3 -m unittest hack/test_release_workflow.py
	python3 -m unittest hack/test_deploykf_convert.py
	python3 -m unittest hack/test_deploykf_package.py
	python3 -m unittest hack/test_e2e_matrix.py
	python3 -m unittest hack/test_upgrade_check.py
	python3 -m unittest hack/test_bump_report.py
	python3 -m unittest hack/test_workspace_images.py
	python3 -m unittest hack/test_image_sizes.py
	hack/test_sbom.sh
	hack/test_cosign_retry.sh
	hack/test_sbom_attest.sh
	hack/test_kind_up_diagnostics.sh
	tests/e2e/test_gateway_values.sh
	tests/e2e/test_db_mysql_check.sh
	hack/test_kind_up_prepull.sh
	hack/test_image_cache.sh
	python3 -m unittest hack/test_kind_cache.py
	hack/test_kind_cache.sh
	hack/test_doctor.sh
	hack/test_demo.sh
	hack/test_print_tag.sh
	hack/test_install_kind_tools.sh
	hack/test_prereqs.sh
	python3 -m unittest hack/test_kustomize_check.py
	python3 -m unittest hack/test_kustomize_run.py
	python3 -m unittest hack/test_engine_guard.py
	python3 -m unittest tests/e2e/test_dashboard_retry.py
	python3 -m unittest tests/e2e/test_no_sidecar.py
	python3 -m unittest tests/e2e/test_app_info.py
	python3 -m unittest tests/e2e/test_workspace_state.py
	python3 -m unittest tests/e2e/test_mlflow_upgrade.py
	python3 -m unittest hack/test_check_downloads.py
	python3 -m unittest hack/test_app_status.py
	python3 -m unittest hack/test_sidecar_check.py
	hack/test_status.sh
	python3 hack/check_downloads.py --repo .
	tests/e2e/test_lib_exit.sh
	tests/e2e/test_kserve_classify.sh
	tests/e2e/test_dex_login.sh
	tests/e2e/test_kserve_art.sh
	python3 hack/check_rules.py --rendered $(RENDER_DIR) --patches $(CHART)/patches --repo . --templates $(CHART)/templates --modules $(CHART)/modules --ledger docs/verification.md --workflows .github/workflows

namespaces: upstream-cache ## Check module namespaces: lists against upstream kustomize build output (pinned kustomize)
	python3 -m unittest hack/test_check_namespaces.py
	python3 hack/check_namespaces.py

kustomize-check: upstream-cache ## Build patched modules against .cache/upstream (needs pinned kustomize)
	python3 -m unittest hack/test_kustomize_check_restated.py
	python3 hack/kustomize_check.py --rendered $(RENDER_DIR)

values-ref: ## Regenerate docs/reference/values.md and the module stability table (after a schema or module file change)
	python3 hack/gen_values_ref.py --write

values-ref-check: ## Fail if docs/reference/values.md or the docs/modules/README.md stability table is stale, or a schema property has no description
	python3 hack/gen_values_ref.py --check

# Base: the newest v* tag reachable from HEAD (SKIP without one). Override with SCHEMA_COMPAT_BASE=<ref>.
schema-compat: ## Fail on a removed key, narrowed type or enum, or changed default since the last release (#186)
	python3 -m unittest hack/test_schema_compat.py
	python3 hack/schema_compat.py $(if $(SCHEMA_COMPAT_BASE),--base $(SCHEMA_COMPAT_BASE))

# Same base as schema-compat (SCHEMA_COMPAT_BASE overrides both). Skips: `golden/<scenario>` rows in docs/deprecations.md.
golden-compat: ## Fail if a golden values.yaml from the last release no longer renders with the current chart (#240)
	python3 -m unittest hack/test_golden_compat.py
	python3 hack/golden_compat.py $(if $(SCHEMA_COMPAT_BASE),--base $(SCHEMA_COMPAT_BASE))

error-codes: ## Check that every KSN-NNN code printed by a script is in docs/troubleshooting/codes.md, and the reverse
	python3 -m unittest hack/test_check_error_codes.py
	python3 hack/check_error_codes.py

artifacthub-check: ## Fail if the generated Artifact Hub metadata in Chart.yaml is stale (#204; fix: python3 hack/artifacthub_meta.py --write)
	python3 -m unittest hack/test_artifacthub_meta.py
	python3 hack/artifacthub_meta.py --check

# Docs site (#199). A private venv in .cache/docs-venv holds the pinned, hashed requirements-docs.txt.
DOCS_PYTHON ?= python3
DOCS_VENV   := .cache/docs-venv

$(DOCS_VENV)/.installed: requirements-docs.txt
	rm -rf $(DOCS_VENV)
	$(DOCS_PYTHON) -m venv $(DOCS_VENV)
	$(DOCS_VENV)/bin/pip install -q --require-hashes --no-deps -r requirements-docs.txt
	@touch $@

docs: $(DOCS_VENV)/.installed ## Build the docs site into site/ (strict: broken links fail)
	NO_MKDOCS_2_WARNING=1 $(DOCS_VENV)/bin/mkdocs build --strict

docs-serve: $(DOCS_VENV)/.installed ## Preview the docs site on http://127.0.0.1:8000
	NO_MKDOCS_2_WARNING=1 $(DOCS_VENV)/bin/mkdocs serve --strict

# pip-tools is a maintainer-only tool: pinned, but without hashes (it never runs in CI and is not in the site).
docs-requirements: ## Re-pin requirements-docs.txt from requirements-docs.in, with hashes (Python 3.12, as in CI)
	python3.12 -m venv .cache/pip-tools-venv
	.cache/pip-tools-venv/bin/pip install -q pip-tools==7.7.0
	.cache/pip-tools-venv/bin/pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url --output-file requirements-docs.txt requirements-docs.in

health-check: ## Test the argocd-cm health scripts offline against tests/health fixtures
	hack/test_health.sh

status: ## Read-only summary of the Keelson Applications on the current kube context, with KSN codes (ARGOCD_NS=argocd)
	@hack/status.sh

e2e: upstream-cache ## Install Keelson, wait for Healthy, run smoke tests (MODULES=core|profiles|lite|tls|external-mysql|knative|kserve|katib|trainer|spark|hub|hub-external-db|mlflow|all; needs make kind-up)
	tests/e2e/run.sh $(MODULES)

e2e-upgrade: upstream-cache ## Upgrade test (#191): install the last release tag, upgrade to this commit (MODULES=profiles|core|mlflow, E2E_UPGRADE_FROM=<tag>)
	E2E_UPGRADE_FROM="$(E2E_UPGRADE_FROM)" tests/e2e/upgrade.sh $(if $(filter all,$(MODULES)),profiles,$(MODULES))

doctor: ## Check the prerequisites for kind-up and e2e (tools, Docker memory, disk, port 8080, inotify, WSL)
	UPSTREAM_TAG=$(TAG) hack/doctor.sh

demo: upstream-cache ## Kind cluster + Keelson + a kept notebook and pipeline run, then a port-forward on :8080 (not yet verified end to end)
	hack/demo.sh

demo-stop: ## Stop the port-forward that make demo started (the cluster stays; make kind-down deletes it)
	hack/demo.sh stop

print-tag: ## Print the pinned upstream Kubeflow tag (upstream.manifestsRef in values.yaml)
	@echo $(PINNED_TAG)

# KIND_CACHE=1: a local pull-through image cache for a laptop (#251, tests/e2e/README.md). Never for a proof run.
kind-up: upstream-cache ## Create Kind cluster 'keelson' (upstream CI shape) and install pinned ArgoCD (KIND_CACHE=1: local image cache, dev only)
	DOCTOR_FOR=kind-up UPSTREAM_TAG=$(TAG) hack/doctor.sh
	UPSTREAM_TAG=$(TAG) KIND_CACHE=$(KIND_CACHE) hack/kind-up.sh

kind-down: ## Delete Kind cluster 'keelson' (keeps the KIND_CACHE=1 image cache)
	hack/kind-down.sh

kind-cache-down: ## Delete the KIND_CACHE=1 image cache (proxy containers and their volumes)
	hack/kind-cache-down.sh

kind-cache-registries: upstream-cache chart-cache ## Regenerate hack/kind_cache_registries.txt from hack/list_images.py (after an upstream bump)
	python3 hack/list_images.py --out .cache/kind-cache --values hack/release-values.yaml
	python3 hack/kind_cache.py --images .cache/kind-cache/images.txt --write

kind-cache-registries-check: upstream-cache chart-cache ## Fail when hack/kind_cache_registries.txt is stale (upstream-bump step 5h, #251)
	python3 hack/list_images.py --out .cache/kind-cache --values hack/release-values.yaml
	python3 hack/kind_cache.py --images .cache/kind-cache/images.txt --check

image-sizes: upstream-cache chart-cache ## Measure the images of each e2e scope (network; not in verify, #252). ARGS: --scope, --argocd-images FILE (ArgoCD install.yaml images, hack/lib/prepull.sh), --allow-missing
	python3 hack/image_sizes.py --out dist/image-sizes $(ARGS)

# Also fetches one reference file for kustomize-check (#220): kubeflow/pipelines config.json at the tag
# that appVersion names in pipeline-install-config, as a one-file sparse clone in .kfp/<appVersion>.
# Pinned to that tag. No template reads it. A failed fetch leaves .kfp/<appVersion>: delete it and rerun.
KFP_INSTALL_CONFIG := applications/pipeline/upstream/base/installs/generic/pipeline-install-config.yaml
KFP_CONFIG_JSON    := backend/src/apiserver/config/config.json
upstream-cache: ## Shallow-clone kubeflow/manifests at TAG into .cache/upstream/TAG (plus the KFP config.json reference copy)
	@test -d .cache/upstream/$(TAG) || git clone -q --depth 1 --branch $(TAG) https://github.com/kubeflow/manifests.git .cache/upstream/$(TAG)
	@v=$$(sed -n 's/^ *appVersion: *"\{0,1\}\([^" ]*\)"\{0,1\} *$$/\1/p' .cache/upstream/$(TAG)/$(KFP_INSTALL_CONFIG) | head -n1); \
	  if [ -z "$$v" ]; then echo "upstream-cache: no appVersion in $(KFP_INSTALL_CONFIG) at $(TAG)"; exit 1; fi; \
	  d=.cache/upstream/$(TAG)/.kfp/$$v; test -s $$d/$(KFP_CONFIG_JSON) && exit 0; \
	  git clone -q --depth 1 --branch $$v --filter=blob:none --no-checkout https://github.com/kubeflow/pipelines.git $$d \
	    && git -C $$d sparse-checkout set --no-cone /$(KFP_CONFIG_JSON) && git -C $$d checkout -q \
	    && test -s $$d/$(KFP_CONFIG_JSON) || { echo "upstream-cache: KFP $$v config.json fetch failed; delete $$d and rerun"; exit 1; }
	@echo ".cache/upstream/$(TAG)"

upstream-watch: ## Is there a newer upstream release?
	python3 hack/upstream_watch.py

clean:
	rm -rf $(RENDER_DIR) site
