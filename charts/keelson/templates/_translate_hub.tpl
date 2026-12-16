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
Upstream's AuthorizationPolicy model-registry-service admits every gateway user to the REST API.
One patch, for every profile, admits only the profile's own ServiceAccounts there (#173).
`make kustomize-check` fails if a rule that names the gateway lacks that kubeflow-userid condition.
With the bundled database, an `afterKeep` patch keeps PVC metadata-postgres on a profile change or
Application delete (#170); it comes after the #166 keep patch, which would drop Delete=false.
`make kustomize-check` fails on a second PVC, or if this one lacks Prune=false or Delete=false.

hub.modelRegistry.database.mode external (#169): one JSON6902 patch points the server at the
user's PostgreSQL server. The DSN argument holds no credentials; pgx reads them from PGUSER and
PGPASSWORD, which come from the user's Secret (hard rule 6). A delete patch removes the 5 bundled
database objects, PVC metadata-postgres included, so the #170 PVC patch is skipped. `make kustomize-check`
fails if a bump changes the server's database wiring, or if any object still reads the bundled database.
hub.modelCatalog.database.mode external: the catalog server reads only PG* variables. One patch
sets them, and a delete patch removes the 3 model-catalog-postgres objects.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...], afterKeep: [...], namespace: <ns>}`.
*/}}
{{- define "keelson.translate.hub" -}}
{{- $patches := list -}}
{{- $out := dict -}}
{{- if eq .module.name "model-catalog" -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.catalogDemo" .) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "model-catalog-server")) -}}
{{- $db := dig "modelCatalog" "database" (dict) (.root.Values.hub | default dict) -}}
{{- if eq ($db.mode | default "bundled") "external" -}}
{{- $ext := include "keelson.translate.hub.external" (dict "db" $db "key" "hub.modelCatalog.database") | fromYaml -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.catalogDb" $ext) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "model-catalog-server")) -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.catalogDbDelete" .) "target" (dict "name" "^model-catalog-postgres$")) -}}
{{- end -}}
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
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.registryApiAccess" (dict "profile" $p)) "target" (dict "group" "security.istio.io" "version" "v1beta1" "kind" "AuthorizationPolicy" "name" "model-registry-service")) -}}
{{- $db := dig "modelRegistry" "database" (dict) (.root.Values.hub | default dict) -}}
{{- if eq ($db.mode | default "bundled") "external" -}}
{{- $ext := include "keelson.translate.hub.external" (dict "db" $db "key" "hub.modelRegistry.database") | fromYaml -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.registryDb" $ext) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "model-registry-deployment")) -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.hub.registryDbDelete" .) "target" (dict "name" "^(model-registry-db|model-registry-db-secrets|model-registry-db-parameters|metadata-postgres)$")) -}}
{{- else -}}
{{- $_ := set $out "afterKeep" (list (dict "patch" (include "keelson.translate.hub.registryPvc" .) "target" (dict "version" "v1" "kind" "PersistentVolumeClaim" "name" "metadata-postgres"))) -}}
{{- end -}}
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

{{/*
keelson.translate.hub.registryApiAccess: upstream's gateway rule (rule 0) admits every signed-in user
to the REST API. The `when` keeps only the profile's own ServiceAccount tokens there; the owner,
contributors and groups get in through the profile's namespace-wide policies (#173).
*/}}
{{- define "keelson.translate.hub.registryApiAccess" -}}
# purpose: admit gateway calls to the registry API only for users of profile {{ .profile }}; owner, contributors and groups come from the profile's own policies (#173)
# upstream: none
# remove-when: upstream's model-registry-service AuthorizationPolicy checks kubeflow-userid against the profile
- op: test
  path: /spec/rules/0
  value:
    from:
      - source:
          principals:
            - cluster.local/ns/istio-system/sa/istio-ingressgateway-service-account
- op: add
  path: /spec/rules/0/when
  value:
    - key: request.headers[kubeflow-userid]
      values:
        - {{ printf "system:serviceaccount:%s:*" .profile | quote }}
{{- end -}}

{{/* keelson.translate.hub.registryPvc: keep the registry database PVC (#170). */}}
{{- define "keelson.translate.hub.registryPvc" -}}
# purpose: keep the Model Registry database when hub.modelRegistry.profile changes or the Application is deleted
# upstream: none
# remove-when: Keelson stops offering upstream's bundled PostgreSQL for the registry (#169), or upstream annotates this PVC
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

{{/*
keelson.translate.hub.external: checks a hub.*.database in mode external (the schema can't: the keys
are ignored while the module is off). Returns YAML {host, port, database, sslMode, secret, user, password}.
*/}}
{{- define "keelson.translate.hub.external" -}}
{{- $ext := .db.external | default dict -}}
{{- range $k := list (list "host" $ext.host) (list "database" $ext.database) (list "secretRef.name" (dig "secretRef" "name" "" $ext)) -}}
{{- if not (index $k 1) -}}{{- fail (printf "%s.external.%s is required when %s.mode is external" $.key (index $k 0) $.key) -}}{{- end -}}
{{- end -}}
{{- dict "host" $ext.host "port" ($ext.port | default 5432 | toString) "database" $ext.database "sslMode" ($ext.sslMode | default "require") "secret" $ext.secretRef.name "user" (dig "secretRef" "usernameKey" "username" $ext) "password" (dig "secretRef" "passwordKey" "password" $ext) | toYaml -}}
{{- end -}}

{{- define "keelson.translate.hub.registryDb" -}}
# purpose: model-registry uses the user's PostgreSQL server, with the user name and password from Secret {{ .secret }} (hub.modelRegistry.database external)
# upstream: none
# remove-when: upstream's hub overlays take the PostgreSQL connection from a user Secret
- op: test
  path: /spec/template/spec/containers/0/name
  value: rest-container
- op: test
  path: /spec/template/metadata/annotations/traffic.sidecar.istio.io~1excludeOutboundPorts
  value: "5432"
- op: replace
  path: /spec/template/metadata/annotations/traffic.sidecar.istio.io~1excludeOutboundPorts
  value: {{ .port | quote }}
- op: test
  path: /spec/template/spec/containers/0/envFrom/2/configMapRef/name
  value: model-registry-db-parameters
- op: remove
  path: /spec/template/spec/containers/0/envFrom/2
- op: test
  path: /spec/template/spec/containers/0/envFrom/1/secretRef/name
  value: model-registry-db-secrets
- op: remove
  path: /spec/template/spec/containers/0/envFrom/1
- op: test
  path: /spec/template/spec/containers/0/args/4
  value: "--embedmd-database-dsn=postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@$(POSTGRES_HOST):$(POSTGRES_PORT)/$(POSTGRES_DB)?sslmode=disable"
- op: replace
  path: /spec/template/spec/containers/0/args/4
  value: {{ printf "--embedmd-database-dsn=postgresql://%s:%s/%s?sslmode=%s%s" .host .port .database .sslMode (ternary "&sslrootcert=system" "" (eq .sslMode "verify-full")) | quote }}
- op: test
  path: /spec/template/spec/containers/0/env
  value: []
- op: add
  path: /spec/template/spec/containers/0/env
  value:
    {{- range $e := list (list "PGUSER" .user) (list "PGPASSWORD" .password) }}
    - name: {{ index $e 0 }}
      valueFrom:
        secretKeyRef:
          name: {{ $.secret | quote }}
          key: {{ index $e 1 | quote }}
    {{- end }}
{{- end -}}

{{/*
keelson.translate.hub.registryDbDelete: the PVC, Secret and ConfigMap have no labels, so the target
matches the 5 objects by name only. Kinds differ, so the patch names none.
*/}}
{{- define "keelson.translate.hub.registryDbDelete" -}}
# purpose: remove the bundled registry PostgreSQL (Deployment, Service, PVC metadata-postgres, Secret, ConfigMap) when hub.modelRegistry.database.mode is external
# upstream: none
# remove-when: upstream's hub overlays take the PostgreSQL connection from a user Secret
$patch: delete
apiVersion: v1
kind: Unused
metadata:
  name: unused
{{- end -}}

{{- define "keelson.translate.hub.catalogDb" -}}
# purpose: model-catalog uses the user's PostgreSQL server, with the user name and password from Secret {{ .secret }} (hub.modelCatalog.database external)
# upstream: none
# remove-when: upstream's hub overlays take the PostgreSQL connection from a user Secret
apiVersion: apps/v1
kind: Deployment
metadata:
  name: model-catalog-server
spec:
  template:
    spec:
      containers:
        - name: catalog
          env:
            {{- $vars := list (list "PGHOST" .host) (list "PGPORT" .port) (list "PGDATABASE" .database) (list "PGSSLMODE" .sslMode) }}
            {{- if eq .sslMode "verify-full" }}{{ $vars = append $vars (list "PGSSLROOTCERT" "system") }}{{ end }}
            {{- range $vars }}
            - name: {{ index . 0 }}
              value: {{ index . 1 | quote }}
            {{- end }}
            {{- range $e := list (list "PGUSER" .user) (list "PGPASSWORD" .password) }}
            - name: {{ index $e 0 }}
              valueFrom:
                secretKeyRef:
                  name: {{ $.secret | quote }}
                  key: {{ index $e 1 | quote }}
            {{- end }}
{{- end -}}

{{- define "keelson.translate.hub.catalogDbDelete" -}}
# purpose: remove the bundled catalog PostgreSQL (StatefulSet, Service and Secret model-catalog-postgres) when hub.modelCatalog.database.mode is external
# upstream: none
# remove-when: upstream's hub overlays take the PostgreSQL connection from a user Secret
$patch: delete
apiVersion: v1
kind: Unused
metadata:
  name: unused
{{- end -}}
