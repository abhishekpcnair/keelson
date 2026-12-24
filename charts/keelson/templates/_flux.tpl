{{/*
Flux renderer (ADR 0012 points 1 to 5): the same module entries as the ArgoCD renderer
(keelson.enabledModules, keelson.translations, keelson.keepPatches), written as Flux objects.
Nothing here runs unless gitops.engine is flux. keelson.flux.check (_flux_check.tpl) runs first.
*/}}

{{/*
keelson.flux.slug: a pin as a Flux source name carries it (ADR 0012 point 2): lower case, and every
run of other characters becomes "-". Example: v1.2.3 -> v1-2-3. `make rules` F3 computes the same.
*/}}
{{- define "keelson.flux.slug" -}}
{{- regexReplaceAll "[^a-z0-9]+" (lower (toString .)) "-" -}}
{{- end -}}

{{/*
keelson.flux.version: this chart's version without its build part. helm-controller adds `+<digest>`
when the parent chart itself comes from an OCIRepository (ADR 0012 point 7). Call with the root context.
*/}}
{{- define "keelson.flux.version" -}}
{{- regexReplaceAll `\+.*$` .Chart.Version "" -}}
{{- end -}}

{{/* keelson.flux.upstreamName: the name of the upstream GitRepository, keelson-upstream-<tag slug>. Call with the root context. */}}
{{- define "keelson.flux.upstreamName" -}}
keelson-upstream-{{ include "keelson.flux.slug" .Values.upstream.manifestsRef }}
{{- end -}}

{{/*
keelson.flux.units: every Flux object that deploys a module, in keelson.enabledModules order, as YAML
`{units: [{name, kind, module, instance}]}`. A kustomize module is one Kustomization with its
Application name. Any other module is one HelmRelease per `flux.releases` entry. Every edge lookup
uses this list, so a skipped module and a per-instance module follow one rule. Call with the root context.
*/}}
{{- define "keelson.flux.units" -}}
{{- $units := list -}}
{{- range $m := (include "keelson.enabledModules" . | fromYaml).modules -}}
{{- $inst := $m.instance | default "" -}}
{{- if eq $m.source.type "kustomize" -}}
{{- $units = append $units (dict "name" ($m.appName | default $m.name) "kind" "Kustomization" "module" $m.name "instance" $inst) -}}
{{- else -}}
{{- range ($m.flux).releases -}}
{{- $units = append $units (dict "name" (ternary (printf "%s-%s" .name $inst) .name (ne $inst "")) "kind" "HelmRelease" "module" $m.name "instance" $inst) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- dict "units" $units | toYaml -}}
{{- end -}}

{{/*
keelson.flux.dependsOn: the names a unit waits for (ADR 0012 point 4): the module's registry
`dependsOn`, then its `flux.after`. An edge is kept only when its target is a rendered unit of the same
kind, because Flux orders inside one kind only. An edge to a per-instance module becomes one edge per
instance. Call with (dict "module" $m "kind" "Kustomization" "units" $units). Returns YAML `{names: [...]}`.
*/}}
{{- define "keelson.flux.dependsOn" -}}
{{- $names := list -}}
{{- range $d := concat (.module.dependsOn | default list) ((.module.flux).after | default list) -}}
{{- range $u := $.units -}}
{{- if and (eq $u.module $d) (eq $u.kind $.kind) -}}{{- $names = append $names $u.name -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- dict "names" (uniq $names) | toYaml -}}
{{- end -}}

{{/*
keelson.flux.ignore: a module's `spec.ignore` rules (ADR 0012 point 5), in ignoreDifferences order.
A `jsonPointers` entry translates by rule. A `jqPathExpressions` entry is replaced by the `flux.ignore`
entry with the same group, kind and name (`injected` is for kustomize-check and is not rendered).
Fails when a jq entry has no such entry, when a `flux.ignore` entry matches no jq entry or is malformed,
and on `managedFieldsManagers`. Call with the module. Returns YAML `{rules: [...]}`.
*/}}
{{- define "keelson.flux.ignore" -}}
{{- $m := . -}}
{{- $file := printf "modules/%s.yaml" $m.name -}}
{{- $hand := dict -}}
{{- range $i, $h := ($m.flux).ignore -}}
{{- $where := printf "%s: flux.ignore[%d]" $file $i -}}
{{- if not (and (kindIs "map" $h) (kindIs "map" $h.target) (kindIs "string" $h.target.kind) $h.target.kind) -}}
{{- fail (printf "%s.target must be a map with a kind" $where) -}}
{{- end -}}
{{- include "keelson.checkKeys" (dict "where" $where "obj" $h "allowed" (list "target" "paths" "injected")) -}}
{{- include "keelson.checkKeys" (dict "where" (printf "%s.target" $where) "obj" $h.target "allowed" (list "group" "kind" "name" "namespace")) -}}
{{- $ok := and (kindIs "slice" $h.paths) (gt (len ($h.paths | default list)) 0) -}}
{{- range $h.paths -}}{{- if not (and (kindIs "string" .) (hasPrefix "/" .)) -}}{{- $ok = false -}}{{- end -}}{{- end -}}
{{- if not $ok -}}{{- fail (printf "%s.paths must be a non-empty list of JSON pointers (each starts with /)" $where) -}}{{- end -}}
{{- $key := printf "%s/%s/%s" ($h.target.group | default "") $h.target.kind ($h.target.name | default "") -}}
{{- if hasKey $hand $key -}}{{- fail (printf "%s: a second entry for %s %s" $where $h.target.kind ($h.target.name | default "")) -}}{{- end -}}
{{- $_ := set $hand $key (dict "target" $h.target "paths" $h.paths "where" $where) -}}
{{- end -}}
{{- $rules := list -}}
{{- $used := dict -}}
{{- range $i, $d := $m.ignoreDifferences -}}
{{- $where := printf "%s: ignoreDifferences[%d] (%s %s)" $file $i $d.kind ($d.name | default "") -}}
{{- if $d.managedFieldsManagers -}}
{{- fail (printf "%s uses managedFieldsManagers, which Flux cannot express (ADR 0012 point 5)" $where) -}}
{{- end -}}
{{- with $d.jsonPointers -}}
{{- $target := dict "kind" $d.kind -}}
{{- range $k := list "group" "name" "namespace" -}}{{- with get $d $k -}}{{- $_ := set $target $k . -}}{{- end -}}{{- end -}}
{{- $rules = append $rules (dict "target" $target "paths" .) -}}
{{- end -}}
{{- if $d.jqPathExpressions -}}
{{- $key := printf "%s/%s/%s" ($d.group | default "") $d.kind ($d.name | default "") -}}
{{- if not (hasKey $hand $key) -}}
{{- fail (printf "%s uses jqPathExpressions; add its JSON pointers under flux.ignore, with the same group, kind and name (ADR 0012 point 5)" $where) -}}
{{- end -}}
{{- $_ := set $used $key true -}}
{{- $rules = append $rules (pick (get $hand $key) "target" "paths") -}}
{{- end -}}
{{- end -}}
{{- range $key := keys $hand | sortAlpha -}}
{{- if not (hasKey $used $key) -}}
{{- $h := get $hand $key -}}
{{- fail (printf "%s (%s %s) matches no jqPathExpressions entry of ignoreDifferences by group, kind and name" $h.where $h.target.kind ($h.target.name | default "")) -}}
{{- end -}}
{{- end -}}
{{- dict "rules" $rules | toYaml -}}
{{- end -}}

{{/*
keelson.flux.kustomization: the spec of one kustomize module's Kustomization (ADR 0012 point 1).
Patches keep the ArgoCD order: translation, keep, afterKeep. The keep patches are always on (point 3).
`force`, `postBuild` and `targetNamespace` are never set: upstream objects hold ${...} text, and
`targetNamespace` would override every namespace of a module that writes to several.
Call with (dict "root" $ "module" $m "units" $units).
*/}}
{{- define "keelson.flux.kustomization" -}}
{{- $m := .module -}}
{{- $ctx := dict "root" .root "module" $m -}}
{{- if $m.kustomizeNamespace -}}
{{- fail (printf "module %s: its translation moves it to namespace %s, which gitops.engine: flux cannot do yet (ADR 0012 point 1)" $m.name $m.kustomizeNamespace) -}}
{{- end -}}
{{- $tr := include "keelson.translations" $ctx | fromYaml -}}
{{- $keep := include "keelson.keepPatches" (merge (dict "engine" "Flux" "annotation" "kustomize.toolkit.fluxcd.io/prune: disabled" "always" true) $ctx) | fromYaml -}}
{{- $patches := concat ($tr.patches | default list) ($keep.patches | default list) ($tr.afterKeep | default list) -}}
{{- range $i, $p := $patches -}}
{{- include "keelson.checkKeys" (dict "where" (printf "module %s: patch %d under gitops.engine: flux" $m.name $i) "obj" $p "allowed" (list "patch" "target")) -}}
{{- if contains "argocd.argoproj.io/" $p.patch -}}
{{- fail (printf "module %s: patch %d writes an argocd.argoproj.io annotation, which means nothing to Flux (ADR 0012 point 1)" $m.name $i) -}}
{{- end -}}
{{- end -}}
sourceRef:
  kind: GitRepository
  name: {{ include "keelson.flux.upstreamName" .root }}
path: ./{{ $tr.path | default $m.resolvedPath }}
interval: 10m
retryInterval: 1m
timeout: {{ ($m.flux).timeout | default "5m" }}
prune: true
deletionPolicy: {{ eq $m.name "workspaces" | ternary "Delete" "Orphan" }}
wait: true
{{- with (include "keelson.flux.dependsOn" (dict "module" $m "kind" "Kustomization" "units" .units) | fromYaml).names }}
dependsOn:
  {{- range . }}
  - name: {{ . }}
  {{- end }}
{{- end }}
{{- with $patches }}
patches:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with (include "keelson.flux.ignore" $m | fromYaml).rules }}
ignore:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}
