{{/*
Dashboard menu (#216). Upstream's menu is one JSON string, `links` in ConfigMap
dashboard-config; restated/dashboard-links.yaml keeps a copy of it.
*/}}

{{/*
keelson.dashboard.menuOwners: link prefix -> the module that serves it. Every relative
menu and quick link in upstream's menu starts with one prefix, every prefix is used, and
every module exists; make kustomize-check fails otherwise (hack/kustomize_check.py).
*/}}
{{- define "keelson.dashboard.menuOwners" -}}
/workspaces/: workspaces
/katib/: katib
/kserve-endpoints/: kserve-ui
/model-registry/: model-registry
/pipeline/: pipelines
{{- end -}}
