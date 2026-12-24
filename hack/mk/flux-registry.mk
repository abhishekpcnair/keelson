# Reads the module files, the component goldens and $(RENDER_DIR), so golden-check must run first (as in verify).
VERIFY_EXTRA += flux-registry

.PHONY: flux-registry
flux-registry: ## Check the Flux data of the module files: cross-kind edges (F5) and release cover (F6)
	python3 hack/check_flux_registry.py --rendered $(RENDER_DIR) --modules $(CHART)/modules --golden $(GOLDEN_DIR)
