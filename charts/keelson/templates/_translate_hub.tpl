{{/*
Translation: `hub` → patches on the opt-in Hub modules (#162, design 0001 §5.2).

model-catalog: upstream's demo overlay (applications/hub/upstream/options/catalog/overlays/demo)
adds init container perf-data-init with an untagged busybox image, so hard rule 3 forbids it, and
rule R5 forbids Keelson to pin it. One patch removes the init container and the
--performance-metrics arg that reads its output. The demo model lists stay. `make kustomize-check`
fails if the base no longer has exactly that init container, or if any image is left untagged.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.translate.hub" -}}
{{- $patches := list -}}
{{- if eq .module.name "model-catalog" -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.catalogDemo" .) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "model-catalog-server")) -}}
{{- end -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{- define "keelson.translate.hub.catalogDemo" -}}
# purpose: drop the demo init container, whose busybox image has no tag (hard rule 3)
# upstream: none
# remove-when: upstream pins the busybox image in options/catalog/overlays/demo
- op: test
  path: /spec/template/spec/initContainers/0/name
  value: perf-data-init
- op: test
  path: /spec/template/spec/containers/0/args/0
  value: --performance-metrics=/perf-data
- op: remove
  path: /spec/template/spec/containers/0/args/0
- op: remove
  path: /spec/template/spec/initContainers
{{- end -}}
