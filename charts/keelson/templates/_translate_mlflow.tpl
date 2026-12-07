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
{{- /* #220: not in component mode, which cannot see the module switches (this helper never runs there). */ -}}
{{- /* Same enable rule as the engine (_engine.tpl, keelson.modules: defaultEnabled, then modules.<name>.enabled); keep the two in step. */ -}}
{{- if eq (dig "trackPipelines" false $m) true -}}
{{- $kfp := .root.Files.Get "modules/pipelines.yaml" | fromYaml -}}
{{- if not (dig "pipelines" "enabled" $kfp.defaultEnabled (.root.Values.modules | default dict)) -}}
{{- fail (printf "profiles[%s].mlflow.trackPipelines needs the pipelines module, but modules.pipelines.enabled is false" $p.name) -}}
{{- end -}}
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
For each profile with mlflow.trackPipelines (#220), also one ALLOW
AuthorizationPolicy `mlflow-kfp-api-server`: the KFP API server's identity, to
the MLflow REST API paths only, on the MLflow pod only (selector). Not /health,
not ajax-api (#220 amendments 5, 16, 19).
With any such profile, one Sidecar `keelson-ml-pipeline-mlflow` in kubeflow for
app: ml-pipeline: upstream's root Sidecar hosts (restated/, drift-guarded by
make kustomize-check) plus `<p>/mlflow.<p>.svc.cluster.local` per linked
profile, so the call has an Envoy cluster and goes out over mTLS with the
ml-pipeline identity (#220 amendments 23, 24). Never all namespaces, never a
whole profile namespace.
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
{{- range include "keelson.mlflow.trackedProfiles" . | fromYamlArray }}
---
# purpose: let the KFP API server create the parent MLflow run of each pipeline run in this profile (#220)
# upstream: none
# remove-when: upstream ships a per-profile MLflow policy for the KFP MLflow plugin
apiVersion: security.istio.io/v1beta1
kind: AuthorizationPolicy
metadata:
  name: mlflow-kfp-api-server
  namespace: {{ . }}
  labels:
    app.kubernetes.io/part-of: keelson
    keelson.io/module: keelson-mlflow
spec:
  # Only the MLflow pod of this profile: the labels of its Service selector in MLflow's chart 3.18.0.
  selector:
    matchLabels:
      app.kubernetes.io/name: mlflow
      app.kubernetes.io/instance: mlflow-{{ . }}
  rules:
    - from:
        - source:
            principals:
              - cluster.local/ns/kubeflow/sa/ml-pipeline
      to:
        - operation:
            paths:
              - /mlflow/{{ . }}/api/2.0/mlflow/*
{{- end }}
{{- with include "keelson.mlflow.trackedProfiles" . | fromYamlArray }}
{{- $up := $.Files.Get "restated/istio-default-sidecar-egress.yaml" | fromYaml }}
{{- if or (not $up) (hasKey $up "Error") (not $up.hosts) (not (kindIs "slice" $up.hosts)) }}
{{- fail "restated/istio-default-sidecar-egress.yaml is missing, empty or not valid YAML" }}
{{- end }}
---
# purpose: give ml-pipeline an Envoy cluster for each linked profile's MLflow Service, so its call goes out with its mTLS identity (#220)
# upstream: none
# remove-when: upstream's egress list for ml-pipeline covers the profile's MLflow Service
apiVersion: networking.istio.io/v1
kind: Sidecar
metadata:
  name: keelson-ml-pipeline-mlflow
  namespace: kubeflow
  labels:
    app.kubernetes.io/part-of: keelson
    keelson.io/module: keelson-mlflow
spec:
  workloadSelector:
    labels:
      app: ml-pipeline
  egress:
    - hosts:
        {{- range $up.hosts }}
        - {{ . | quote }}
        {{- end }}
        {{- range . }}
        - {{ printf "%s/mlflow.%s.svc.cluster.local" . . | quote }}
        {{- end }}
{{- end }}
{{- end -}}

{{/*
keelson.mlflow.trackedProfiles: the names of the profiles with mlflow.enabled
and mlflow.trackPipelines both true, in profiles[] order (#220). Returns a YAML
list. Call with the root context.
*/}}
{{- define "keelson.mlflow.trackedProfiles" -}}
{{- $out := list -}}
{{- range .Values.profiles -}}
{{- if and (eq (dig "mlflow" "enabled" false .) true) (eq (dig "mlflow" "trackPipelines" false .) true) -}}{{- $out = append $out .name -}}{{- end -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
keelson.translate.pipelinesMlflow: patches on the upstream `pipelines` module
that turn on upstream's KFP MLflow plugin for the profiles with
mlflow.trackPipelines (#220). No such profile: no patches.
- The API server reads plugins.mlflow only from /config/config.json. So the
  config is restated/kfp-apiserver-config.yaml (upstream's file, drift-guarded
  by make kustomize-check) plus `plugins`, in a new key of
  pipeline-install-config, mounted over /config/config.json with subPath.
- authType none: MLflow has no auth of its own; Istio policies decide access.
- One `namespaces` entry per linked profile, with that profile's endpoint. No
  global endpoint: other profiles' runs must not go to one profile's server.
- injectUserEnvVars false: step pods have no sidecar, and the profile policies
  deny them (#220 proof gate b), so user code could not reach the URI.
- With `domain`: links back to the KFP and MLflow UIs (keelson.domain.url).
- A subPath mount never updates: the config hash annotation rolls the pod.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.translate.pipelinesMlflow" -}}
{{- $patches := list -}}
{{- $tracked := include "keelson.mlflow.trackedProfiles" .root | fromYamlArray -}}
{{- if and (eq .module.name "pipelines") $tracked -}}
{{- $cfg := .root.Files.Get "restated/kfp-apiserver-config.yaml" | fromYaml -}}
{{- if or (not $cfg) (hasKey $cfg "Error") (not $cfg.DBConfig) -}}
{{- fail "restated/kfp-apiserver-config.yaml is missing or not valid YAML" -}}
{{- end -}}
{{- $settings := dict "authType" "none" "workspacesEnabled" false "injectUserEnvVars" false -}}
{{- $url := include "keelson.domain.url" .root -}}
{{- if $url -}}
{{- $_ := set $settings "kfpBaseURL" $url -}}
{{- $_ := set $settings "kfpRunURLPathTemplate" "/pipeline/#/runs/details/{run_id}" -}}
{{- $_ := set $settings "mlflowBaseURL" $url -}}
{{- end -}}
{{- $namespaces := dict -}}
{{- range $tracked -}}
{{- $ns := dict "endpoint" (printf "http://mlflow.%s.svc.cluster.local:5000/mlflow/%s" . .) -}}
{{- /* The UI link is mlflowBaseURL + this prefix. Without a base URL it is the endpoint, which has the prefix already. */ -}}
{{- if $url -}}{{- $_ := set $ns "settings" (dict "mlflowUIPathPrefix" (printf "/mlflow/%s" .)) -}}{{- end -}}
{{- $_ := set $namespaces . $ns -}}
{{- end -}}
{{- $_ := set $cfg "plugins" (dict "mlflow" (dict "timeout" "30s" "settings" $settings "namespaces" $namespaces)) -}}
{{- $json := toPrettyJson $cfg -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.pipelinesMlflow.config" $json) "target" (dict "version" "v1" "kind" "ConfigMap" "name" "pipeline-install-config")) -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.pipelinesMlflow.mount" (sha256sum $json)) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "ml-pipeline")) -}}
{{- end -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{- define "keelson.translate.pipelinesMlflow.config" -}}
# purpose: the KFP API server config.json with plugins.mlflow for the linked profiles (profiles[].mlflow.trackPipelines)
# upstream: none
# remove-when: KFP reads plugins.mlflow without a full config.json
apiVersion: v1
kind: ConfigMap
metadata:
  name: pipeline-install-config
data:
  keelson-apiserver-config.json: |
    {{- . | nindent 4 }}
{{- end -}}

{{- define "keelson.translate.pipelinesMlflow.mount" -}}
# purpose: mount the config.json with plugins.mlflow over the API server's /config/config.json
# upstream: none
# remove-when: KFP reads plugins.mlflow without a full config.json
apiVersion: apps/v1
kind: Deployment
metadata:
  name: ml-pipeline
spec:
  template:
    metadata:
      annotations:
        keelson.io/mlflow-config: {{ . | quote }}
    spec:
      volumes:
        - name: keelson-apiserver-config
          configMap:
            name: pipeline-install-config
            items:
              - key: keelson-apiserver-config.json
                path: config.json
      containers:
        - name: ml-pipeline-api-server
          volumeMounts:
            - name: keelson-apiserver-config
              mountPath: /config/config.json
              subPath: config.json
              readOnly: true
{{- end -}}
