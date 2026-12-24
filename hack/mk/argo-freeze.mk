# Milestone gate (#382): the v0.6.0 release issue takes it out of VERIFY_EXTRA and keeps the target.
VERIFY_EXTRA += argo-freeze

.PHONY: argo-freeze
argo-freeze: ## Fail if ArgoCD output or NOTES differ from the chart at tests/argo-freeze/BASELINE (BASELINE=<tag> overrides)
	python3 hack/argo_freeze.py $(if $(BASELINE),--baseline $(BASELINE))
