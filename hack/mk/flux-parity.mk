# Reads the golden snapshots, not $(RENDER_DIR): golden-check proves that they are current.
VERIFY_EXTRA += flux-parity

.PHONY: flux-parity
flux-parity: ## Check that each Flux golden scenario equals its ArgoCD twin
	python3 hack/flux_parity.py --golden $(GOLDEN_DIR) --modules $(CHART)/modules
