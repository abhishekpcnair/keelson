{{/*
keelson.flux.check: fail the parent render under `gitops.engine: flux` when an
ArgoCD-only setting is set (ADR 0012 §8). Each message names its key. The Flux
engine has no equivalent for these, so a silent ignore would change what the
user asked for. Call it once, from the parent render only.
*/}}
{{- define "keelson.flux.check" -}}
{{- $why := "is an ArgoCD setting and has no effect with gitops.engine: flux" -}}
{{- range $name := keys ((.Values.advanced).modules | default dict) | sortAlpha -}}
{{- if hasKey (get $.Values.advanced.modules $name | default dict) "appSpecOverride" -}}
{{- fail (printf "advanced.modules.%s.appSpecOverride: it %s. Remove it" $name $why) -}}
{{- end -}}
{{- end -}}
{{- if .Values.argocd.extraSourceRepos -}}
{{- fail (printf "argocd.extraSourceRepos: it %s. Remove it" $why) -}}
{{- end -}}
{{- if ne .Values.argocd.destinationServer "https://kubernetes.default.svc" -}}
{{- fail (printf "argocd.destinationServer: %q %s. Flux installs into its own cluster only; remove it" .Values.argocd.destinationServer $why) -}}
{{- end -}}
{{- $protect := .Values.argocd.pruneProtection | default dict -}}
{{- range $kind := list "crds" "namespaces" "pvcs" -}}
{{- if and (hasKey $protect $kind) (not (get $protect $kind)) -}}
{{- fail (printf "argocd.pruneProtection.%s: false is not allowed with gitops.engine: flux. Under Flux, Keelson always keeps CRDs, PVCs and Namespaces; remove it" $kind) -}}
{{- end -}}
{{- end -}}
{{- /* Last. The Kustomization renderer issue removes this line: until then flux would render no objects at all. */ -}}
{{- fail "gitops.engine: flux is not available in this build yet. This chart version has no Flux renderer, so it would install nothing. Use gitops.engine: argocd (the default)" -}}
{{- end -}}
