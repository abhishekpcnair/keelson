{{/*
Translation: `domain` + `tls` (design 0001 §5.2). Turns intent into inline
Kustomize patches. The Dex issuer is in keelson.dex.issuer (#257).
*/}}

{{/*
keelson.domain.url: the external base URL, `https://<domain>`, or `http://`
when tls.issuer is none. Empty when domain is empty. Shared with #6.
*/}}
{{- define "keelson.domain.url" -}}
{{- with .Values.domain -}}
{{- printf "%s://%s" (include "keelson.domain.scheme" $) . -}}
{{- end -}}
{{- end -}}

{{/*
keelson.domain.scheme: `http` when tls.issuer is none, else `https`. Call with
the root. The one scheme rule for keelson.domain.url and KServe's urlScheme (#164).
*/}}
{{- define "keelson.domain.scheme" -}}
{{- ternary "http" "https" (eq ((.Values.tls).issuer | default "none") "none") -}}
{{- end -}}

{{/*
keelson.tls.issued: the tls.issuer values for which the keelson-tls component
(#23, ADR 0004) issues the certificate into the Secret keelson-tls.
*/}}
{{- define "keelson.tls.issued" -}}
{{- toYaml (list "selfsigned" "letsencrypt") -}}
{{- end -}}

{{/*
keelson.translate.domain: patches for one module. Call with (dict "root" $
"module" $m). Returns YAML `{patches: [...], skip: bool}`; no patches when
domain is empty. skip is true only for keelson-tls when there is nothing to issue.
*/}}
{{- define "keelson.translate.domain" -}}
{{- $v := .root.Values -}}
{{- $issuer := ($v.tls).issuer | default "none" -}}
{{- $issued := has $issuer (include "keelson.tls.issued" . | fromYamlArray) -}}
{{- $patches := list -}}
{{- $skip := false -}}
{{- if eq .module.name "keelson-tls" -}}
{{- /* A component, not a Kustomize module: no patches. No Application without a certificate to issue. */ -}}
{{- $skip = not (and $v.domain $issued) -}}
{{- else if $v.domain -}}
{{- if eq .module.name "kubeflow-istio-resources" -}}
{{- $p := "" -}}
{{- if eq $issuer "existing" -}}
{{- $p = include "keelson.translate.domain.gatewayTLS" (dict "domain" $v.domain "secret" $v.tls.secretRef.name "issuer" $issuer) -}}
{{- else if $issued -}}
{{- /* Without keelson-tls the Gateway would point at a Secret that nothing issues. */ -}}
{{- $tlsMod := get ($v.modules | default dict) "keelson-tls" | default dict -}}
{{- if and (hasKey $tlsMod "enabled") (not $tlsMod.enabled) -}}
{{- fail (printf "tls.issuer=%s needs module keelson-tls; use tls.issuer=existing to bring your own Secret" $issuer) -}}
{{- end -}}
{{- $p = include "keelson.translate.domain.gatewayTLS" (dict "domain" $v.domain "secret" "keelson-tls" "issuer" $issuer) -}}
{{- else -}}
{{- $p = include "keelson.translate.domain.gatewayHosts" (dict "domain" $v.domain) -}}
{{- end -}}
{{- $patches = append $patches (dict "patch" $p "target" (dict "group" "networking.istio.io" "version" "v1alpha3" "kind" "Gateway" "name" "kubeflow-gateway")) -}}
{{- else if and (eq .module.name "oauth2-proxy") (ne $issuer "none") -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.domain.forceHttps" (dict "issued" $issued)) "target" (dict "version" "v1" "kind" "ConfigMap" "name" "oauth2-proxy-parameters")) -}}
{{- else if and (eq .module.name "cert-manager") (eq $issuer "letsencrypt") -}}
{{- /* Azure Workload Identity (#150): domain set, tls.issuer letsencrypt and workloadIdentity set (the keelson-tls ClusterIssuer condition when keelson-tls is enabled). */ -}}
{{- with ((($v.tls.acme).dns01).azureDNS).workloadIdentity -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.domain.certManagerWIPod" .) "target" (dict "group" "apps" "version" "v1" "kind" "Deployment" "name" "cert-manager")) -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.domain.certManagerWISA" .) "target" (dict "version" "v1" "kind" "ServiceAccount" "name" "cert-manager")) -}}
{{- end -}}
{{- else if eq .module.name "knative-serving" -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.domain.knativeDomain" (dict "domain" $v.domain)) "target" (dict "version" "v1" "kind" "ConfigMap" "name" "config-domain")) -}}
{{- else if eq .module.name "kserve" -}}
{{- $patches = append $patches (dict "patch" (include "keelson.translate.domain.kserveIngress" (dict "domain" $v.domain "scheme" (include "keelson.domain.scheme" .root))) "target" (dict "version" "v1" "kind" "ConfigMap" "name" "inferenceservice-config")) -}}
{{- end -}}
{{- end -}}
{{- dict "patches" $patches "skip" $skip | toYaml -}}
{{- end -}}

{{- define "keelson.translate.domain.gatewayHosts" -}}
# purpose: serve the Kubeflow Gateway only on `domain`
# upstream: none
# remove-when: never (Keelson intent: domain)
- op: replace
  path: /spec/servers/0/hosts
  value:
    - {{ .domain | quote }}
{{- end -}}

{{- define "keelson.translate.domain.gatewayTLS" -}}
# purpose: serve `domain` over HTTPS with {{ ternary "the user's TLS Secret" "the keelson-tls certificate" (eq .issuer "existing") }}, redirect HTTP
# upstream: none
# remove-when: never (Keelson intent: tls.issuer={{ .issuer }})
- op: replace
  path: /spec/servers
  value:
    - port: { number: 80, name: http, protocol: HTTP }
      hosts:
        - {{ .domain | quote }}
      tls:
        httpsRedirect: true
    - port: { number: 443, name: https, protocol: HTTPS }
      hosts:
        - {{ .domain | quote }}
      tls:
        mode: SIMPLE
        credentialName: {{ .secret | quote }}
{{- end -}}

{{- define "keelson.translate.domain.forceHttps" -}}
# purpose: secure cookies when users reach Kubeflow over HTTPS
# upstream: none
# remove-when: never (Keelson intent: tls.issuer={{ ternary "selfsigned|letsencrypt" "existing|external" .issued }})
- op: replace
  path: /data/FORCE_HTTPS
  value: "true"
{{- end -}}

{{/*
keelson.translate.domain.certManagerWIPod: label the cert-manager controller
pod template so the AKS Workload Identity webhook injects the federated token.
Call with tls.acme.dns01.azureDNS.workloadIdentity.
*/}}
{{- define "keelson.translate.domain.certManagerWIPod" -}}
# purpose: label the cert-manager controller pod so the Azure Workload Identity webhook gives it a federated token for Azure DNS
# upstream: none
# remove-when: never (Keelson intent: tls.acme.dns01.azureDNS.workloadIdentity)
apiVersion: apps/v1
kind: Deployment
metadata:
  name: cert-manager
spec:
  template:
    metadata:
      labels:
        azure.workload.identity/use: "true"
{{- end -}}

{{/*
keelson.translate.domain.certManagerWISA: annotate the cert-manager
ServiceAccount with the client ID of the Azure identity it maps to.
Call with tls.acme.dns01.azureDNS.workloadIdentity.
*/}}
{{- define "keelson.translate.domain.certManagerWISA" -}}
# purpose: name the Azure identity that the cert-manager ServiceAccount maps to (Azure Workload Identity)
# upstream: none
# remove-when: never (Keelson intent: tls.acme.dns01.azureDNS.workloadIdentity)
apiVersion: v1
kind: ServiceAccount
metadata:
  name: cert-manager
  annotations:
    azure.workload.identity/client-id: {{ .clientID | quote }}
{{- end -}}

{{/*
keelson.translate.domain.knativeDomain: Knative Service URLs become
<name>.<namespace>.<domain>. Call with (dict "domain" ...). Knative picks the
first key in sort order, so upstream's example.com must go (#164).
*/}}
{{- define "keelson.translate.domain.knativeDomain" -}}
# purpose: Knative Service URLs use `domain`, not upstream's example.com
# upstream: none
# remove-when: never (Keelson intent: domain)
- op: remove
  path: /data/example.com
- op: add
  path: /data/{{ .domain }}
  value: ""
{{- end -}}

{{/*
keelson.kserve.upstreamIngress: the `ingress` value of ConfigMap
inferenceservice-config, as upstream's applications/kserve/kserve/kustomization.yaml
patch sets it (upstream-fact: at 26.10.0, 13 keys). Keep identical: make kustomize-check fails on drift.
Not under restated/: it is one JSON value inside a ConfigMap key, not a whole file.
*/}}
{{- define "keelson.kserve.upstreamIngress" -}}
disableHTTPRouteTimeout: false
enableGatewayApi: false
kserveIngressGateway: kserve/kserve-ingress-gateway
ingressGateway: kubeflow/kubeflow-gateway
localGateway: knative-serving/knative-local-gateway
localGatewayService: knative-local-gateway.istio-system.svc.cluster.local
ingressDomain: example.com
ingressClassName: istio
domainTemplate: {{ "{{ .Name }}-{{ .Namespace }}.{{ .IngressDomain }}" | quote }}
urlScheme: http
disableIstioVirtualHost: false
disableIngressCreation: false
pathTemplate: {{ "/serving/{{ .Namespace }}/{{ .Name }}" | quote }}
{{- end -}}

{{/*
keelson.translate.domain.kserveIngress: upstream's KServe `ingress` value with
ingressDomain = domain and urlScheme from tls.issuer. Call with (dict "domain"
... "scheme" ...). ingressDomain is the path-based route host and the
Standard-mode host <name>-<namespace>.<domain> (#164).
*/}}
{{- define "keelson.translate.domain.kserveIngress" -}}
{{- $ingress := include "keelson.kserve.upstreamIngress" . | fromYaml -}}
{{- $_ := set $ingress "ingressDomain" .domain -}}
{{- $_ = set $ingress "urlScheme" .scheme -}}
# purpose: KServe URLs (path-based route host, Standard-mode host, status URL scheme) use `domain` and tls.issuer
# upstream: none
# remove-when: never (Keelson intent: domain). Restates upstream's whole `ingress` value: make kustomize-check guards the other keys
- op: replace
  path: /data/ingress
  value: |-
    {{- toPrettyJson $ingress | nindent 4 }}
{{- end -}}
