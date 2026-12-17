{{/*
keelson.translate.clusterLocalGateway: auth.clusterLocalGateway.requireJwt (#172) moves the module from
upstream's base to overlays/m2m-auth (a source.optionPaths entry). With auth.serviceAccountIssuers set,
one headed patch replaces the overlay's two Kind jwtRules with one rule per issuer. Off: returns nothing.
Call with (dict "root" $ "module" $m). Returns YAML `{path: ..., patches: [...]}`.
*/}}
{{- define "keelson.translate.clusterLocalGateway" -}}
{{- $out := dict -}}
{{- if dig "clusterLocalGateway" "requireJwt" false (.root.Values.auth | default dict) -}}
{{- $_ := set $out "path" "common/istio/cluster-local-gateway/overlays/m2m-auth" -}}
{{- with (.root.Values.auth).serviceAccountIssuers -}}
{{- $rules := list -}}
{{- range . -}}
{{- $r := merge (dict "issuer" .issuer) (include "keelson.clusterLocalGateway.jwtRule" $ | fromYaml) -}}
{{- with .jwksUri -}}{{- $_ := set $r "jwksUri" . -}}{{- end -}}
{{- $rules = append $rules $r -}}
{{- end -}}
{{- $patch := printf `# purpose: accept this cluster's service-account issuers at cluster-local-gateway (auth.serviceAccountIssuers)
# upstream: none
# remove-when: upstream overlays/m2m-auth takes the issuer as a parameter
- op: replace
  path: /spec/jwtRules
  value:
%s` (toYaml $rules | indent 4) -}}
{{- $target := dict "group" "security.istio.io" "version" "v1" "kind" "RequestAuthentication" "name" "cluster-local-gateway-jwt" -}}
{{- $_ := set $out "patches" (list (dict "patch" $patch "target" $target)) -}}
{{- end -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
keelson.clusterLocalGateway.jwtRule: upstream's m2m-auth jwtRule fields other than issuer and jwksUri
(RequestAuthentication cluster-local-gateway-jwt). `make kustomize-check` fails if upstream's differ.
*/}}
{{- define "keelson.clusterLocalGateway.jwtRule" -}}
forwardOriginalToken: true
outputClaimToHeaders:
- header: kubeflow-userid
  claim: sub
fromHeaders:
- name: Authorization
  prefix: "Bearer "
{{- end -}}

{{/* keelson.clusterLocalGateway.check: render failures for requireJwt (#172), also with the module off. */}}
{{- define "keelson.clusterLocalGateway.check" -}}
{{- if dig "clusterLocalGateway" "requireJwt" false (.Values.auth | default dict) -}}
{{- $on := dict -}}
{{- range (include "keelson.modules" . | fromYaml).modules -}}{{- if .enabled -}}{{- $_ := set $on .name true -}}{{- end -}}{{- end -}}
{{- $issuers := (.Values.auth).serviceAccountIssuers -}}
{{- if not (hasKey $on "cluster-local-gateway") -}}
{{- fail "auth.clusterLocalGateway.requireJwt needs modules.cluster-local-gateway.enabled: true" -}}
{{- else if and (eq .Values.platform "generic") (not $issuers) -}}
{{- fail "auth.clusterLocalGateway.requireJwt: set auth.serviceAccountIssuers on platform generic (kubectl get --raw /.well-known/openid-configuration shows the issuer); without it every token gets 401" -}}
{{- else if and (eq .Values.platform "kind") (not $issuers) (not (hasKey $on "oauth2-proxy")) -}}
{{- fail "auth.clusterLocalGateway.requireJwt needs module oauth2-proxy, which runs cluster-jwks-proxy on Kind" -}}
{{- end -}}
{{- end -}}
{{- end -}}
