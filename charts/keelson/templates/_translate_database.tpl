{{/*
Translation: `database` → patches on the upstream `pipelines` module (#39, design 0001 §5.2), and on
`katib` when database.external.katib.enabled is true (#167, keelson.translate.database.katib).
`database.mode: external` points KFP at the user's MySQL server, reads the credentials from
the user's Secret in namespace kubeflow (`secretRef`, hard rule 6), and deletes bundled MySQL.
`bundled` (the default) returns no patches.

upstream-fact: facts at 26.10.0 (`applications/pipeline/overlays`): every consumer reads the host, port and
database names from ConfigMap pipeline-install-config, and the user name and password from
Secret mysql-secret in 8 env entries of 3 Deployments. `make kustomize-check` fails if any env
entry still names mysql-secret after the patches, so a new upstream consumer fails at bump time.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.translate.database" -}}
{{- $db := .root.Values.database | default dict -}}
{{- $patches := list -}}
{{- if and (eq .module.name "pipelines") (eq ($db.mode | default "bundled") "external") -}}
{{- $ext := $db.external | default dict -}}
{{- if not $ext.host -}}{{- fail "database.external.host is required when database.mode is external" -}}{{- end -}}
{{- if not (dig "secretRef" "name" "" $ext) -}}{{- fail "database.external.secretRef.name is required when database.mode is external" -}}{{- end -}}
{{- $ctx := dict "ext" $ext "user" (dig "secretRef" "usernameKey" "username" $ext) "password" (dig "secretRef" "passwordKey" "password" $ext) -}}
{{- /* pipeline-install-config has no hash suffix, so a change to it alone restarts nothing: the hash rolls the consumers.
       `katib` is left out, so a Katib-only change does not restart the Pipelines Deployments (#167). */ -}}
{{- $_ := set $ctx "hash" (toYaml (omit $ext "katib") | sha256sum) -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.database.config" $ctx) "target" (dict "version" "v1" "kind" "ConfigMap" "name" "pipeline-install-config")) -}}
{{- range $d := list (list "ml-pipeline" "ml-pipeline-api-server" (list "DBCONFIG_USER" "DBCONFIG_PASSWORD" "DBCONFIG_MYSQLCONFIG_USER" "DBCONFIG_MYSQLCONFIG_PASSWORD"))
                     (list "cache-server" "server" (list "DBCONFIG_USER" "DBCONFIG_PASSWORD"))
                     (list "metadata-grpc-deployment" "container" (list "DBCONFIG_USER" "DBCONFIG_PASSWORD")) -}}
{{- $p := include "keelson.translate.database.credentials" (merge (dict "deployment" (index $d 0) "container" (index $d 1) "env" (index $d 2)) $ctx) -}}
{{- $patches = append $patches (dict "patch" $p "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" (index $d 0))) -}}
{{- end -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.database.deleteBundled" .) "target" (dict "labelSelector" "application-crd-id=kubeflow-pipelines" "name" "^(mysql|mysql-pv-claim|mysql-secret|ml-pipeline-mysql)$")) -}}
{{- end -}}
{{- if and (eq .module.name "katib") (eq ($db.mode | default "bundled") "external") (dig "external" "katib" "enabled" false $db) -}}
{{- $patches = concat $patches (include "keelson.translate.database.katib" $db.external | fromYaml).patches -}}
{{- end -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{/*
keelson.translate.database.katib: the Katib branch (#167). katibEnv sets the env names of upstream's
installs/katib-external-db patch; `make kustomize-check` compares them at each bump.
Call with database.external. Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.translate.database.katib" -}}
{{- if not .host -}}{{- fail "database.external.host is required when database.mode is external" -}}{{- end -}}
{{- $k := .katib -}}
{{- $ref := $k.secretRef | default .secretRef | default dict -}}
{{- if not $ref.name -}}{{- fail "database.external.secretRef.name is required when database.mode is external" -}}{{- end -}}
{{- if eq $ref.name "katib-mysql-secrets" -}}{{- fail "database.external.katib: Secret katib-mysql-secrets is upstream's Secret with a literal password, and external mode deletes it. Name your own Secret in database.external.katib.secretRef" -}}{{- end -}}
{{- $env := include "keelson.translate.database.katibEnv" (dict "ext" . "ref" $ref "database" ($k.database | default "katib")) -}}
{{- dict "patches" (list (dict "patch" $env "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "katib-db-manager"))
      (dict "patch" (include "keelson.translate.database.katibDelete" .) "target" (dict "name" "^katib-mysql(-secrets)?$"))) | toYaml -}}
{{- end -}}

{{- define "keelson.translate.database.katibEnv" -}}
# purpose: katib-db-manager connects to the user's MySQL server with credentials from the user's Secret, not bundled katib-mysql (database.external.katib)
# upstream: none
# remove-when: upstream's katib-with-kubeflow takes the database from a ConfigMap or Secret the user makes
apiVersion: apps/v1
kind: Deployment
metadata:
  name: katib-db-manager
spec:
  template:
    spec:
      containers:
        - name: katib-db-manager
          env:
            - name: DB_USER
              valueFrom:
                secretKeyRef:
                  name: {{ .ref.name | quote }}
                  key: {{ .ref.usernameKey | default "username" | quote }}
            - name: DB_PASSWORD
              valueFrom:
                secretKeyRef:
                  name: {{ .ref.name | quote }}
                  key: {{ .ref.passwordKey | default "password" | quote }}
            - name: KATIB_MYSQL_DB_HOST
              value: {{ .ext.host | quote }}
            - name: KATIB_MYSQL_DB_PORT
              value: {{ .ext.port | default 3306 | toString | quote }}
            - name: KATIB_MYSQL_DB_DATABASE
              value: {{ .database | quote }}
{{- end -}}

{{- /* Bundled Katib MySQL. Its PVC and Secret have no labels, so the target matches by name only. */ -}}
{{- define "keelson.translate.database.katibDelete" -}}
# purpose: remove bundled Katib MySQL (Deployment, Service and PersistentVolumeClaim katib-mysql, Secret katib-mysql-secrets) when database.external.katib is enabled
# upstream: none
# remove-when: upstream's katib-with-kubeflow takes the database from a ConfigMap or Secret the user makes
$patch: delete
apiVersion: v1
kind: Unused
metadata:
  name: unused
{{- end -}}

{{- define "keelson.translate.database.config" -}}
# purpose: point Kubeflow Pipelines at the user's external MySQL server (database.mode external)
# upstream: none
# remove-when: upstream ships an external-database overlay for applications/pipeline
apiVersion: v1
kind: ConfigMap
metadata:
  name: pipeline-install-config
data:
  mysqlHost: {{ .ext.host | quote }}
  mysqlPort: {{ .ext.port | default 3306 | toString | quote }}
  {{- with .ext.databases }}
  {{- with .pipeline }}
  pipelineDb: {{ . | quote }}
  {{- end }}
  {{- with .cache }}
  cacheDb: {{ . | quote }}
  {{- end }}
  {{- with .metadata }}
  mlmdDb: {{ . | quote }}
  {{- end }}
  {{- end }}
{{- end -}}

{{- define "keelson.translate.database.credentials" -}}
# purpose: {{ .deployment }} reads the MySQL user name and password from the user's Secret, not upstream's mysql-secret literals
# upstream: none
# remove-when: upstream ships an external-database overlay for applications/pipeline
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ .deployment }}
spec:
  template:
    metadata:
      annotations:
        keelson.io/database-config: {{ .hash | quote }}
    spec:
      containers:
        - name: {{ .container }}
          env:
            {{- range .env }}
            - name: {{ . }}
              valueFrom:
                secretKeyRef:
                  name: {{ $.ext.secretRef.name | quote }}
                  key: {{ if hasSuffix "PASSWORD" . }}{{ $.password | quote }}{{ else }}{{ $.user | quote }}{{ end }}
            {{- end }}
{{- end -}}

{{/*
The bundled MySQL objects. A delete patch needs one target per object, so the target above
matches them by name (a regex) and by upstream's application label. kustomize applies the
patch to each match, and `$patch: delete` removes it. Kinds differ, so the patch names none.
*/}}
{{- define "keelson.translate.database.deleteBundled" -}}
# purpose: remove bundled MySQL (Deployment, Service, ServiceAccount, PVC, Secret, AuthorizationPolicy, DestinationRule) when database.mode is external
# upstream: none
# remove-when: upstream ships an external-database overlay for applications/pipeline
$patch: delete
apiVersion: v1
kind: Unused
metadata:
  name: unused
{{- end -}}
