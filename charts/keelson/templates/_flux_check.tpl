{{/*
keelson.flux.check: fail the parent render under `gitops.engine: flux` when an
ArgoCD-only setting is set (ADR 0012 §8). Each message names its key. The Flux
engine has no equivalent for these, so a silent ignore would change what the
user asked for. It also fails, and names the module, when an enabled module is
not ported (no `flux:` key, ADR 0012 point 1), has an unknown or bad key under
`flux:`, or is a `helm` module: this build renders kustomize and `keelson`
modules only. A Git Secret (gitops.flux.upstream.secretRef) needs an https:// or ssh:// URL. A `keelson` module must pass keelson.flux.checkReleases (_flux_helm.tpl). Last, it runs keelson.clusterLocalGateway.check, which the ArgoCD renderer
also runs: `auth.clusterLocalGateway.requireJwt` must never be accepted and then do nothing.
Call it from the parent render only. Three files call it: flux.yaml, then flux-helm.yaml and
applications.yaml. Helm renders them in that order, so these messages come before a renderer error.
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
{{- /* The message leaves the URL out: it may hold a login. */ -}}
{{- if and ((((.Values.gitops).flux).upstream).secretRef).name (not (regexMatch `^(https|ssh)://` .Values.upstream.manifestsRepo)) -}}
{{- fail "gitops.flux.upstream.secretRef.name: upstream.manifestsRepo must start with https:// or ssh://. A login never goes over plain HTTP, and Flux does not take the git@host:path form" -}}
{{- end -}}
{{- $all := (include "keelson.modules" . | fromYaml).modules -}}
{{- $names := list -}}
{{- range $all -}}{{- $names = append $names .name -}}{{- end -}}
{{- range $m := $all -}}
{{- if $m.enabled -}}
{{- $file := printf "modules/%s.yaml" $m.name -}}
{{- if not (hasKey $m "flux") -}}
{{- /* A keelson module is turned on by its values, not by its own switch: name those values. */ -}}
{{- if and (eq $m.source.type "keelson") (not (dig $m.name "enabled" false $.Values.modules)) -}}
{{- fail (printf "module %s is not ported to gitops.engine: flux yet (ADR 0012 point 14). Values under %s turn it on (%s). Remove the values that turn it on, or use gitops.engine: argocd" $m.name (join ", " $m.source.values) $m.docs) -}}
{{- end -}}
{{- fail (printf "modules.%s.enabled: module %s is not ported to gitops.engine: flux yet (ADR 0012 point 14). Turn it off, or use gitops.engine: argocd" $m.name $m.name) -}}
{{- end -}}
{{- if not (kindIs "map" $m.flux) -}}{{- fail (printf "%s: flux must be a map" $file) -}}{{- end -}}
{{- include "keelson.checkKeys" (dict "where" (printf "%s: flux" $file) "obj" $m.flux "allowed" (list "after" "ignore" "releases" "timeout")) -}}
{{- if and (hasKey $m.flux "after") (not (kindIs "slice" $m.flux.after)) -}}{{- fail (printf "%s: flux.after must be a list of module names" $file) -}}{{- end -}}
{{- range $m.flux.after -}}
{{- if not (has . $names) -}}{{- fail (printf "%s: flux.after: %q is not a module" $file (toString .)) -}}{{- end -}}
{{- end -}}
{{- if and (hasKey $m.flux "ignore") (not (kindIs "slice" $m.flux.ignore)) -}}{{- fail (printf "%s: flux.ignore must be a list" $file) -}}{{- end -}}
{{- if and (hasKey $m.flux "timeout") (not (and (kindIs "string" $m.flux.timeout) (regexMatch `^([0-9]+(s|m|h))+$` $m.flux.timeout))) -}}
{{- fail (printf "%s: flux.timeout must be a duration such as 5m" $file) -}}
{{- end -}}
{{- if eq $m.source.type "helm" -}}
{{- fail (printf "module %s is not available yet with gitops.engine: flux: this build renders kustomize and keelson modules only, and %s is a helm module. Remove the values that turn it on, or use gitops.engine: argocd" $m.name $m.name) -}}
{{- else if eq $m.source.type "keelson" -}}
{{- include "keelson.flux.checkReleases" $m -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* Shared with the ArgoCD renderer: a security setting is never accepted and then ignored (ADR 0012 point 1). */ -}}
{{- include "keelson.clusterLocalGateway.check" . -}}
{{- end -}}
