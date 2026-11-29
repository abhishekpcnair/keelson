{{/*
Translation: profiles[].mlflow → values for MLflow's own chart (#161, ADR 0005,
ADR 0009). One instance per profile with mlflow.enabled. The chart's values
are listed in docs/modules/mlflow.md; this helper never writes an `image` key.
*/}}

{{/*
keelson.mlflow.allowedHosts: MLflow's --allowed-hosts list for one profile.
It replaces MLflow's default list (localhost and private IPs), which rejects
the in-cluster Service names. `domain` comes first when it is set. Call with
(dict "root" $ "name" <profile name>).
*/}}
{{- define "keelson.mlflow.allowedHosts" -}}
{{- $hosts := list -}}
{{- with .root.Values.domain -}}{{- $hosts = concat $hosts (list . (printf "%s:*" .)) -}}{{- end -}}
{{- $hosts = concat $hosts (list "localhost" "localhost:*" "127.0.0.1:*") -}}
{{- range list "mlflow" (printf "mlflow.%s" .name) (printf "mlflow.%s.svc" .name) (printf "mlflow.%s.svc.cluster.local" .name) -}}
{{- $hosts = concat $hosts (list . (printf "%s:*" .)) -}}
{{- end -}}
{{- join "," $hosts -}}
{{- end -}}

{{/*
keelson.translate.mlflow: chart values for one MLflow instance. Call with
(dict "root" $ "module" $m "instance" <profiles[] item>). Returns YAML
`{values: {...}}`.
- Served under /mlflow/<profile> (MLflow's --static-prefix; no rewrite).
- Backend: SQLite on the PVC unless backendStore.secretRef.name is set; then
  the URI comes from that Secret (backendStoreUriFrom). Never an inline URI.
- Artifacts: /mlflow/artifacts on the PVC unless artifacts.destination is set
  (s3://...); S3 keys come from a Secret through env secretKeyRef. Setting
  artifacts.s3 without a destination fails, so S3 settings are never dropped.
- The PVC is on unless both the backend and the artifacts are external.
- environment: production needs both external (dev defaults are not for production).
*/}}
{{- define "keelson.translate.mlflow" -}}
{{- $v := .root.Values -}}
{{- $p := required "keelson.translate.mlflow: no instance" .instance -}}
{{- $m := $p.mlflow | default dict -}}
{{- $backend := dig "backendStore" "secretRef" "name" "" $m -}}
{{- $dest := dig "artifacts" "destination" "" $m -}}
{{- if and (not $dest) (dig "artifacts" "s3" nil $m) -}}
{{- fail (printf "profiles[%s].mlflow.artifacts.s3 needs artifacts.destination (s3://...); without it the artifacts go to the PVC" $p.name) -}}
{{- end -}}
{{- if and (eq ($v.environment | default "dev") "production") (not (and $backend $dest)) -}}
{{- fail (printf "profiles[%s].mlflow: environment production needs backendStore.secretRef.name and artifacts.destination; the SQLite and PVC defaults are not for production" $p.name) -}}
{{- end -}}
{{- $opts := dict "allowed_hosts" (include "keelson.mlflow.allowedHosts" (dict "root" .root "name" $p.name)) -}}
{{- with include "keelson.domain.url" .root -}}{{- $_ := set $opts "cors_allowed_origins" . -}}{{- end -}}
{{- $mlflow := dict -}}
{{- if $backend -}}
{{- $_ := set $mlflow "backendStoreUriFrom" (dict "secretKeyRef" (dict "name" $backend "key" (dig "backendStore" "secretRef" "key" "uri" $m))) -}}
{{- else -}}
{{- $_ := set $mlflow "backendStoreUri" "sqlite:////mlflow/mlflow.db" -}}
{{- end -}}
{{- $env := list -}}
{{- if $dest -}}
{{- $_ := set $mlflow "artifactsDestination" $dest -}}
{{- $s3 := dig "artifacts" "s3" dict $m -}}
{{- with dig "secretRef" "name" "" $s3 -}}
{{- $ref := $s3.secretRef -}}
{{- $env = append $env (dict "name" "AWS_ACCESS_KEY_ID" "valueFrom" (dict "secretKeyRef" (dict "name" . "key" ($ref.accessKeyKey | default "accesskey")))) -}}
{{- $env = append $env (dict "name" "AWS_SECRET_ACCESS_KEY" "valueFrom" (dict "secretKeyRef" (dict "name" . "key" ($ref.secretKeyKey | default "secretkey")))) -}}
{{- end -}}
{{- with $s3.endpointURL -}}{{- $env = append $env (dict "name" "MLFLOW_S3_ENDPOINT_URL" "value" .) -}}{{- end -}}
{{- else -}}
{{- $_ := set $mlflow "artifactsDestination" "/mlflow/artifacts" -}}
{{- end -}}
{{- $storage := dict "enabled" (not (and $backend $dest)) -}}
{{- if $storage.enabled -}}
{{- $_ := set $storage "size" (dig "storage" "size" "10Gi" $m) -}}
{{- with dig "storage" "storageClassName" "" $m -}}{{- $_ := set $storage "storageClassName" . -}}{{- end -}}
{{- end -}}
{{- $values := dict "server" (dict "staticPrefix" (printf "/mlflow/%s" $p.name) "value_options" $opts) "mlflow" $mlflow "storage" $storage -}}
{{- with $env -}}{{- $_ := set $values "env" . -}}{{- end -}}
{{- dict "values" $values | toYaml -}}
{{- end -}}

{{/*
keelson.mlflow.enabledProfiles: the names of the profiles with mlflow.enabled
true, in profiles[] order. Returns a YAML list. Call with the root context.
*/}}
{{- define "keelson.mlflow.enabledProfiles" -}}
{{- $out := list -}}
{{- range .Values.profiles -}}{{- if eq (dig "mlflow" "enabled" false .) true -}}{{- $out = append $out .name -}}{{- end -}}{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
keelson.translate.mlflowRoutes: skip the keelson-mlflow component unless a
profile has mlflow.enabled. Call with (dict "root" $ "module" $m). Returns
YAML `{skip: bool}`.
*/}}
{{- define "keelson.translate.mlflowRoutes" -}}
{{- dict "skip" (not (include "keelson.mlflow.enabledProfiles" .root | fromYamlArray)) | toYaml -}}
{{- end -}}

{{/*
keelson.mlflow.routes: component mlflow (ADR 0004). One VirtualService
`mlflow` in each opted-in profile namespace, on kubeflow/kubeflow-gateway.
`/mlflow/<p>` redirects to `/mlflow/<p>/`; `/mlflow/<p>/` goes to the MLflow
Service with no rewrite, because MLflow serves under that prefix itself
(--static-prefix). oauth2-proxy at the gateway and the profile's
AuthorizationPolicies decide access; Keelson adds no auth layer.
*/}}
{{- define "keelson.mlflow.routes" -}}
{{- range include "keelson.mlflow.enabledProfiles" . | fromYamlArray }}
---
apiVersion: networking.istio.io/v1beta1
kind: VirtualService
metadata:
  name: mlflow
  namespace: {{ . }}
  labels:
    app.kubernetes.io/part-of: keelson
    keelson.io/module: keelson-mlflow
spec:
  gateways:
    - kubeflow/kubeflow-gateway
  hosts:
    - "*"
  http:
    - match:
        - uri:
            exact: /mlflow/{{ . }}
      redirect:
        uri: /mlflow/{{ . }}/
    - match:
        - uri:
            prefix: /mlflow/{{ . }}/
      route:
        - destination:
            host: mlflow.{{ . }}.svc.cluster.local
            port:
              number: 5000
{{- end }}
{{- end -}}
