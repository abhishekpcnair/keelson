{{/*
Translation: `hub` → patches on the opt-in Hub modules (#162, design 0001 §5.2).

model-catalog: upstream's demo overlay (applications/hub/upstream/options/catalog/overlays/demo)
adds init container perf-data-init with an untagged busybox image, so hard rule 3 forbids it, and
rule R5 forbids Keelson to pin it. One patch removes the init container and the
--performance-metrics arg that reads its output. The demo model lists stay. `make kustomize-check`
fails if the base no longer has exactly that init container, or if any image is left untagged.

model-registry: one instance, in the profile named by hub.modelRegistry.profile. Returns that
`namespace`, so the engine sets the destination and source.kustomize.namespace (ArgoCD then runs
`kustomize edit set namespace`, which also moves the ClusterRoleBinding subjects). Upstream also
writes four hosts as literal text in kubeflow-user-example-com; four patches point them at the
profile. For kubeflow-user-example-com itself they would change nothing, so there are none.
`make kustomize-check` fails if any kubeflow-user-example-com is left after the move.
One more patch, for every profile, keeps PVC metadata-postgres (the registry database) when the
profile changes or the Application is deleted (#170). `make kustomize-check` fails if upstream's
build has any other PVC, or if the patched PVC lacks Prune=false and Delete=false.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...], namespace: <ns>}`.
*/}}
{{- define "keelson.translate.hub" -}}
{{- $patches := list -}}
{{- $out := dict -}}
{{- if eq .module.name "model-catalog" -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.catalogDemo" .) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "model-catalog-server")) -}}
{{- else if eq .module.name "model-registry" -}}
{{- $p := dig "modelRegistry" "profile" "" (.root.Values.hub | default dict) -}}
{{- if not $p -}}{{- fail "hub.modelRegistry.profile is required when modules.model-registry.enabled is true" -}}{{- end -}}
{{- $names := list -}}
{{- range .root.Values.profiles -}}{{- $names = append $names .name -}}{{- end -}}
{{- if not (has $p $names) -}}
{{- fail (printf "hub.modelRegistry.profile %q is not in profiles[] (known: %s)" $p (join ", " $names | default "none")) -}}
{{- end -}}
{{- $_ := set $out "namespace" $p -}}
{{- if ne $p (include "keelson.translate.hub.registryNamespace" .) -}}
{{- range $h := list (list "VirtualService" "model-registry" "/spec/http/0/route/0/destination/host" "model-registry-service")
                     (list "VirtualService" "model-registry-ui" "/spec/http/0/route/0/destination/host" "model-registry-ui-service")
                     (list "DestinationRule" "model-registry-service" "/spec/host" "model-registry-service")
                     (list "DestinationRule" "model-registry-ui" "/spec/host" "model-registry-ui-service") -}}
{{- $ctx := dict "profile" $p "path" (index $h 2) "host" (printf "%s.%s.svc.cluster.local" (index $h 3) $p) -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.registryHost" $ctx) "target" (dict "group" "networking.istio.io" "version" "v1alpha3" "kind" (index $h 0) "name" (index $h 1))) -}}
{{- end -}}
{{- end -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.registryPvc" .) "target" (dict "version" "v1" "kind" "PersistentVolumeClaim" "name" "metadata-postgres")) -}}
{{- end -}}
{{- $_ := set $out "patches" $patches -}}
{{- $out | toYaml -}}
{{- end -}}

{{- define "keelson.translate.hub.registryNamespace" -}}kubeflow-user-example-com{{- end -}}

{{- define "keelson.translate.hub.registryHost" -}}
# purpose: route to the model-registry Services in profile {{ .profile }}
# upstream: none
# remove-when: upstream's model-registry overlay takes its namespace from kustomize instead of literal hosts
- op: replace
  path: {{ .path }}
  value: {{ .host }}
{{- end -}}

{{/* keelson.translate.hub.registryPvc: keep the registry database PVC (#170). */}}
{{- define "keelson.translate.hub.registryPvc" -}}
# purpose: keep the Model Registry database when hub.modelRegistry.profile changes or the Application is deleted
# upstream: none
# remove-when: Keelson stops bundling upstream's PostgreSQL for the registry (#169), or upstream annotates this PVC
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: metadata-postgres
  annotations:
    argocd.argoproj.io/sync-options: Prune=false,Delete=false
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
