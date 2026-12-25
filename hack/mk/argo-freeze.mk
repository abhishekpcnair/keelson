.PHONY: argo-freeze
argo-freeze: ## Fail if ArgoCD output or NOTES differ from the chart at tests/argo-freeze/BASELINE (BASELINE=<tag> overrides)
	python3 hack/argo_freeze.py $(if $(BASELINE),--baseline $(BASELINE))
