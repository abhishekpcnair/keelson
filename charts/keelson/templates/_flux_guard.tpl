{{/*
keelson.flux.preflight: two in-cluster guards for gitops.engine flux (ADR 0012 point 8). flux.yaml calls it
once; the ArgoCD branch never does. Both read the cluster with `lookup`, so they work only when Helm itself
talks to it (helm install, helm upgrade, --dry-run=server). `helm template`, and so a root Application, gets
an empty answer and is NOT guarded.
- Old Flux: the Kustomization CRD is there, but its v1 schema lacks a field that Keelson writes. The API
  server would drop the field without an error, and deletionPolicy is what keeps the workloads.
- Engine change: Keelson Applications exist, in any namespace: the ArgoCD that manages them need not run in
  argocd.namespace of these values (#429). So where the cluster serves the Application kind, whoever runs Helm
  must be allowed to list applications.argoproj.io in all namespaces, or the render fails with "forbidden".
  It does not test .Release.IsUpgrade: a new release over an install that a root Application manages must
  fail too. `lookup` returns an error for a kind the cluster does not serve, so the .Capabilities test must
  come first.
Call with the root context.
*/}}
{{- define "keelson.flux.preflight" -}}
{{- $crd := lookup "apiextensions.k8s.io/v1" "CustomResourceDefinition" "" "kustomizations.kustomize.toolkit.fluxcd.io" -}}
{{- if $crd -}}
{{- $fields := dict -}}
{{- range $crd.spec.versions -}}
{{- if eq .name "v1" -}}{{- $fields = dig "schema" "openAPIV3Schema" "properties" "spec" "properties" dict . -}}{{- end -}}
{{- end -}}
{{- range $f := list "deletionPolicy" "ignore" -}}
{{- if not (hasKey $fields $f) -}}
{{- fail (printf "gitops.engine: flux needs Flux 2.9 or newer: the Kustomization CRD in this cluster has no spec.%s. Upgrade Flux first (docs/adr/0012-flux-engine.md, points 8 and 11)" $f) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if .Capabilities.APIVersions.Has "argoproj.io/v1alpha1/Application" -}}
{{- range $app := (lookup "argoproj.io/v1alpha1" "Application" "" "").items -}}
{{- if eq (dig "metadata" "labels" "app.kubernetes.io/part-of" "" $app) "keelson" -}}
{{- fail (printf "gitops.engine: flux: ArgoCD already manages Keelson in this cluster (Application %s in namespace %s). Moving an install from ArgoCD to Flux is not supported. Keep gitops.engine: argocd (docs/adr/0012-flux-engine.md, point 8)" $app.metadata.name $app.metadata.namespace) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
