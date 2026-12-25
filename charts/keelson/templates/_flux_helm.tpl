{{/*
Flux HelmRelease renderer (ADR 0012 points 3, 6 and 7): a `keelson` module is the published Keelson chart in
component mode (ADR 0004), delivered as one HelmRelease per `flux.releases` entry of its module file.
Nothing here runs unless gitops.engine is flux. keelson.flux.check (_flux_check.tpl) runs first.
*/}}

{{/*
keelson.flux.chartName: the name of the Keelson chart source, keelson-chart-<slug of its tag> (point 2). The tag
is keelson.selfSource.targetRevision, or this chart's version without its build part. Call with the root context.
*/}}
{{- define "keelson.flux.chartName" -}}
keelson-chart-{{ include "keelson.flux.slug" (.Values.keelson.selfSource.targetRevision | default (include "keelson.flux.version" .)) }}
{{- end -}}

{{/*
keelson.flux.chartSource: the OCIRepository that every component HelmRelease reads (point 7), pinned by tag.
`insecure` is written only when keelson.selfSource.insecure is true. `secretRef` and `certSecretRef` name existing
Secrets, and are written only when gitops.flux.selfSource names one (point 2). Fails when the source is not an OCI
registry path: a HelmRelease `chartRef` cannot name a Helm repository. Call with the root context.
*/}}
{{- define "keelson.flux.chartSource" -}}
{{- $s := .Values.keelson.selfSource -}}
{{- if contains "://" (toString $s.repoURL) -}}
{{- fail (printf "keelson.selfSource.repoURL: %q must be an OCI registry path without a scheme (ghcr.io/org/charts) with gitops.engine: flux" $s.repoURL) -}}
{{- end -}}
apiVersion: source.toolkit.fluxcd.io/v1
kind: OCIRepository
metadata:
  name: {{ include "keelson.flux.chartName" . }}
  namespace: {{ ((.Values.gitops).flux).namespace | default "flux-system" | quote }}
  labels:
    app.kubernetes.io/part-of: keelson
spec:
  interval: 60m
  timeout: 5m
  url: oci://{{ $s.repoURL }}/{{ $s.chart }}
  ref:
    tag: {{ $s.targetRevision | default (include "keelson.flux.version" .) | quote }}
  layerSelector:
    mediaType: application/vnd.cncf.helm.chart.content.v1.tar+gzip
    operation: copy
  {{- with ((((.Values.gitops).flux).selfSource).secretRef).name }}
  secretRef:
    name: {{ . | quote }}
  {{- end }}
  {{- with ((((.Values.gitops).flux).selfSource).certSecretRef).name }}
  certSecretRef:
    name: {{ . | quote }}
  {{- end }}
  {{- if $s.insecure }}
  insecure: true
  {{- end }}
{{- end -}}

{{/*
keelson.flux.checkReleases: a `keelson` module's `flux.releases` (point 3). Keep fails closed, so the list must be
there: each entry has a `name` of at most 53 characters (the HelmRelease CRD's cap on releaseName), `kinds` (all,
or a list) and `keep` (all, or a list). `kinds: all` is only for a single release. `make flux-registry` (F6)
checks the lists against what the component renders. Call with the module.
*/}}
{{- define "keelson.flux.checkReleases" -}}
{{- $file := printf "modules/%s.yaml" .name -}}
{{- $rs := .flux.releases -}}
{{- if not (and (kindIs "slice" $rs) $rs) -}}
{{- fail (printf "%s: flux.releases is missing or empty. A %s module needs at least one release, with its kinds and what it keeps (ADR 0012 point 3)" $file .source.type) -}}
{{- end -}}
{{- if or .instances .ignoreDifferences -}}
{{- fail (printf "%s: a %s module with instances or ignoreDifferences cannot be a HelmRelease yet (ADR 0012 point 3)" $file .source.type) -}}
{{- end -}}
{{- range $i, $r := $rs -}}
{{- $where := printf "%s: flux.releases[%d]" $file $i -}}
{{- if not (and (kindIs "map" $r) (kindIs "string" $r.name) $r.name) -}}{{- fail (printf "%s must be a map with a name" $where) -}}{{- end -}}
{{- include "keelson.checkKeys" (dict "where" $where "obj" $r "allowed" (list "name" "kinds" "keep")) -}}
{{- if gt (len $r.name) 53 -}}
{{- fail (printf "%s.name: %q has %d characters. A Helm release name may have at most 53 (ADR 0012 point 7)" $where $r.name (len $r.name)) -}}
{{- end -}}
{{- range $key := list "kinds" "keep" -}}
{{- $v := get $r $key -}}
{{- $ok := and (kindIs "slice" $v) (or $v (eq $key "keep")) -}}
{{- range $v | kindIs "slice" | ternary $v list -}}{{- if not (and (kindIs "string" .) .) -}}{{- $ok = false -}}{{- end -}}{{- end -}}
{{- if not (or $ok (and (kindIs "string" $v) (eq $v "all"))) -}}{{- fail (printf "%s.%s must be all or a list of kinds" $where $key) -}}{{- end -}}
{{- end -}}
{{- if and (kindIs "string" $r.kinds) (gt (len $rs) 1) -}}{{- fail (printf "%s.kinds: all is allowed only when the module has one release" $where) -}}{{- end -}}
{{- end -}}
{{- end -}}

{{/*
keelson.flux.releasePatches: the post-render patches of one release (points 3 and 6): first one `$patch: delete`
per kind that another release of the module holds, then one patch that adds helm.sh/resource-policy: keep per
kind in `keep` (`all` is the kind pattern `.*`: every object). A target is only a kind; kustomize takes the
apiVersion and the name from the object it patches. Call with (dict "module" $m "release" $r).
Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.flux.releasePatches" -}}
{{- $r := .release -}}
{{- $patches := list -}}
{{- range $o := .module.flux.releases -}}
{{- if ne $o.name $r.name -}}
{{- range $kind := $o.kinds -}}
{{- $patch := printf `# purpose: release %s does not hold %s objects; release %s of the same chart does (ADR 0012 point 6)
# upstream: none
# remove-when: never; Keelson policy, the split keeps a new profile from blocking its own namespace
$patch: delete
apiVersion: v1  # ignored, like the name: the target selects the objects
kind: %s
metadata:
  name: keelson-release-split` $r.name $kind $o.name $kind -}}
{{- $patches = append $patches (dict "target" (dict "kind" $kind) "patch" $patch) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $kind := kindIs "string" $r.keep | ternary (list ".*") $r.keep -}}
{{- $all := eq $kind ".*" -}}
{{- $patch := printf `# purpose: Helm never deletes %s of release %s, on uninstall or when it leaves the chart (ADR 0012 point 3)
# upstream: none
# remove-when: never; Keelson policy, always on under this engine (ADR 0012)
apiVersion: v1  # ignored, like the name: the target selects the objects
kind: %s
metadata:
  name: keelson-prune-protection
  annotations:
    helm.sh/resource-policy: keep` ($all | ternary "an object" (printf "a %s" $kind)) $r.name ($all | ternary "Object" $kind) -}}
{{- $patches = append $patches (dict "target" (dict "kind" $kind) "patch" $patch) -}}
{{- end -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{/*
keelson.flux.helmRelease: the spec of one release of a `keelson` module (points 3, 4, 6 and 7). Every release of
a module gets the same chart and the same values (keelson.componentValues, as the Application gets them).
`storageNamespace` is never set: the release record stays in the Flux namespace. `remediation` is never set: it
would uninstall a slow first install; RetryOnFailure retries in place. `dependsOn` holds only edges to another
HelmRelease: an edge to a Kustomization is in hack/flux_edges.yaml and settles by retries.
Call with (dict "root" $ "module" $m "release" $r "units" $units).
*/}}
{{- define "keelson.flux.helmRelease" -}}
{{- $m := .module -}}
chartRef:
  kind: OCIRepository
  name: {{ include "keelson.flux.chartName" .root }}
releaseName: {{ .release.name | quote }}
targetNamespace: {{ $m.namespace | quote }}
interval: 10m
timeout: {{ ($m.flux).timeout | default "5m" }}
install:
  strategy:
    name: RetryOnFailure
    retryInterval: 30s
upgrade:
  strategy:
    name: RetryOnFailure
    retryInterval: 30s
driftDetection:
  mode: enabled
{{- with (include "keelson.flux.dependsOn" (dict "module" $m "kind" "HelmRelease" "units" .units) | fromYaml).names }}
dependsOn:
  {{- range . }}
  - name: {{ . | quote }}
  {{- end }}
{{- end }}
values:
  {{- include "keelson.componentValues" (dict "root" .root "module" $m) | nindent 2 }}
{{- with (include "keelson.flux.releasePatches" (dict "module" $m "release" .release) | fromYaml).patches }}
postRenderers:
  - kustomize:
      patches:
        {{- toYaml . | nindent 8 }}
{{- end }}
{{- end -}}
