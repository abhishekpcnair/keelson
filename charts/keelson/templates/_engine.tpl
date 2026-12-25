{{/*
Engine (design 0001 §5.1): module registry → AppProject + Applications.
Module files live in modules/*.yaml and hold data only (contract: §7).
*/}}

{{/*
keelson.modules: every registry module with `enabled` and `resolvedPath` set.
Returns YAML `{modules: [...]}`; use with fromYaml. Fails on unknown module
names, unmet dependsOn, a wave not above its dependencies' waves,
unsupported sources, and a bad appSpecOverride (checked for every module in
advanced.modules, also a disabled one).
A `keelson` component with only empty values, or whose translation returns
skip, is never enabled.
A module with `instances` (ADR 0009) also gets `instanceNames`: the names of the
profiles whose `enabledBy` path is true. It is enabled only when its switch is
on and it has at least one instance. A profile that opts in while the switch
is off fails the render.
*/}}
{{- define "keelson.modules" -}}
{{- $registry := dict -}}
{{- range $path, $_ := .Files.Glob "modules/*.yaml" -}}
{{- $m := $.Files.Get $path | fromYaml -}}
{{- if hasKey $m "Error" -}}
{{- fail (printf "%s: invalid YAML: %s" $path $m.Error) -}}
{{- end -}}
{{- range $f := list "name" "wave" "source" -}}
{{- if not (hasKey $m $f) -}}{{- fail (printf "%s: missing required field %q" $path $f) -}}{{- end -}}
{{- end -}}
{{- /* ADR 0009: an instance's namespace is its profile's name, so such a module has no `namespace`. */ -}}
{{- if hasKey $m "instances" -}}
{{- include "keelson.checkInstances" (dict "path" $path "module" $m) -}}
{{- else if not (hasKey $m "namespace") -}}
{{- fail (printf "%s: missing required field \"namespace\"" $path) -}}
{{- end -}}
{{- if not (or (kindIs "float64" $m.wave) (kindIs "int64" $m.wave)) -}}
{{- fail (printf "%s: wave must be a number" $path) -}}
{{- end -}}
{{- if ne (float64 $m.wave) (floor $m.wave) -}}
{{- fail (printf "%s: wave must be an integer" $path) -}}
{{- end -}}
{{- if and (hasKey $m "namespace") (not (and (kindIs "string" $m.namespace) $m.namespace)) -}}
{{- fail (printf "%s: namespace must be a non-empty string" $path) -}}
{{- end -}}
{{- if not (kindIs "map" $m.source) -}}
{{- fail (printf "%s: source must be a map" $path) -}}
{{- end -}}
{{- if and (hasKey $m "ignoreDifferences") (not (kindIs "slice" $m.ignoreDifferences)) -}}
{{- fail (printf "%s: ignoreDifferences must be a list" $path) -}}
{{- end -}}
{{- range $i, $d := $m.ignoreDifferences -}}
{{- include "keelson.checkIgnoreDifference" (dict "where" (printf "%s.ignoreDifferences[%d]" $path $i) "entry" $d) -}}
{{- end -}}
{{- if hasKey $m "keep" -}}
{{- include "keelson.checkKeep" (dict "path" $path "module" $m) -}}
{{- end -}}
{{- if eq $m.source.type "kustomize" -}}
{{- if not $m.source.path -}}{{- fail (printf "%s: missing required field \"source.path\"" $path) -}}{{- end -}}
{{- if and (hasKey $m.source "optionPaths") (not (kindIs "slice" $m.source.optionPaths)) -}}{{- fail (printf "%s: source.optionPaths must be a list" $path) -}}{{- end -}}
{{- range $m.source.optionPaths -}}{{- if not (and (kindIs "string" .) .) -}}{{- fail (printf "%s: source.optionPaths items must be non-empty strings (upstream paths)" $path) -}}{{- end -}}{{- end -}}
{{- else if eq $m.source.type "keelson" -}}
{{- /* ADR 0004: Keelson-owned resources, rendered by this chart in component mode. */ -}}
{{- if not (and (kindIs "string" $m.source.component) $m.source.component) -}}{{- fail (printf "%s: source.component must be a non-empty string" $path) -}}{{- end -}}
{{- if not (and (kindIs "slice" $m.source.values) $m.source.values) -}}{{- fail (printf "%s: source.values must be a non-empty list" $path) -}}{{- end -}}
{{- range $k := list "path" "optionPaths" -}}
{{- if hasKey $m.source $k -}}{{- fail (printf "%s: source.%s is not allowed for source.type keelson" $path $k) -}}{{- end -}}
{{- end -}}
{{- if and (hasKey $m.source "context") (not (kindIs "slice" $m.source.context)) -}}{{- fail (printf "%s: source.context must be a list" $path) -}}{{- end -}}
{{- range $m.source.context -}}{{- if not (and (kindIs "string" .) .) -}}{{- fail (printf "%s: source.context items must be non-empty strings (values keys, dotted paths allowed)" $path) -}}{{- end -}}{{- end -}}
{{- else if eq $m.source.type "helm" -}}
{{- include "keelson.checkHelmSource" (dict "path" $path "source" $m.source) -}}
{{- else -}}
{{- fail (printf "%s: source.type %q is not supported (kustomize: ADR 0002, keelson: ADR 0004, helm: ADR 0005)" $path $m.source.type) -}}
{{- end -}}
{{- if ne (printf "modules/%s.yaml" $m.name) $path -}}
{{- fail (printf "%s: name %q must match the file name" $path $m.name) -}}
{{- end -}}
{{- $_ := set $registry $m.name $m -}}
{{- end -}}
{{- range $name, $_ := .Values.modules -}}
{{- if not (hasKey $registry $name) -}}
{{- fail (printf "modules.%s: unknown module (known: %s)" $name (keys $registry | sortAlpha | join ", ")) -}}
{{- end -}}
{{- end -}}
{{- range $name, $adv := (.Values.advanced).modules -}}
{{- if not (hasKey $registry $name) -}}
{{- fail (printf "advanced.modules.%s: unknown module" $name) -}}
{{- end -}}
{{- /* Check every override here, also for a disabled module (#79). */ -}}
{{- if hasKey ($adv | default dict) "appSpecOverride" -}}
{{- include "keelson.checkOverride" (dict "module" $name "override" $adv.appSpecOverride "sourceType" (get $registry $name).source.type) -}}
{{- end -}}
{{- end -}}
{{- $out := list -}}
{{- range $name := keys $registry | sortAlpha -}}
{{- $m := get $registry $name -}}
{{- $enabled := $m.defaultEnabled -}}
{{- $v := get $.Values.modules $name | default dict -}}
{{- if hasKey $v "enabled" -}}{{- $enabled = $v.enabled -}}{{- end -}}
{{- if eq $m.source.type "keelson" -}}
{{- /* A component with only empty values renders no Application (ADR 0004 point 6). */ -}}
{{- $data := false -}}
{{- range $m.source.values -}}{{- if get $.Values . -}}{{- $data = true -}}{{- end -}}{{- end -}}
{{- /* Nor does one whose translation skips it (keelson-tls with tls.issuer none), so its dependsOn is not checked. */ -}}
{{- if and $enabled $data (include "keelson.translations" (dict "root" $ "module" $m) | fromYaml).skip -}}{{- $data = false -}}{{- end -}}
{{- $enabled = and $enabled $data -}}
{{- end -}}
{{- $p := $m.source.path | default "" -}}
{{- $pp := $m.source.platformPaths | default dict -}}
{{- if hasKey $pp $.Values.platform -}}{{- $p = get $pp $.Values.platform -}}{{- end -}}
{{- $extra := dict -}}
{{- if hasKey $m "instances" -}}
{{- $inst := include "keelson.instanceNames" (dict "root" $ "module" $m) | fromYamlArray -}}
{{- if and $inst (not $enabled) -}}
{{- fail (printf "profiles: %s set %s: true, but modules.%s.enabled is false. Turn the module on, or remove the opt-in (ADR 0009)" (join ", " $inst) $m.instances.enabledBy $name) -}}
{{- end -}}
{{- $_ := set $extra "instanceNames" $inst -}}
{{- $enabled = and $enabled (gt (len $inst) 0) -}}
{{- end -}}
{{- $out = append $out (merge (dict "enabled" $enabled "resolvedPath" $p) $extra $m) -}}
{{- end -}}
{{- $on := dict -}}
{{- range $out -}}{{- if .enabled -}}{{- $_ := set $on .name true -}}{{- end -}}{{- end -}}
{{- /* Checked here, not in the translation: a disabled module runs no translation (#167). Like the
       instances.enabledBy check above, an opt-in that needs a module. If more appear, make it a registry field. */ -}}
{{- if and (dig "external" "katib" "enabled" false ($.Values.database | default dict)) (not (hasKey $on "katib")) -}}
{{- fail "database.external.katib.enabled is true, but modules.katib.enabled is false. Turn the module on, or remove the opt-in (#167)" -}}
{{- end -}}
{{- /* Registry rule (all modules, enabled or not): a wave must be strictly above its dependencies' waves. */ -}}
{{- range $m := $out -}}
{{- range $d := $m.dependsOn -}}
{{- with get $registry $d -}}
{{- if le (float64 $m.wave) (float64 .wave) -}}
{{- fail (printf "module %s (wave %v) depends on %s (wave %v): its wave must be higher" $m.name $m.wave $d .wave) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $out -}}
{{- if .enabled -}}
{{- $m := . -}}
{{- range .dependsOn -}}
{{- if not (hasKey $registry .) -}}
{{- fail (printf "module %s depends on %s, which is an unknown module" $m.name .) -}}
{{- end -}}
{{- if not (hasKey $on .) -}}
{{- fail (printf "module %s depends on %s, which is disabled" $m.name .) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- dict "modules" $out | toYaml -}}
{{- end -}}

{{/*
keelson.enabledModules: enabled modules, sorted by wave then Application name.
A module with instances (ADR 0009) becomes one entry per instance, with
`instance` (the profile name), `appName` (<module>-<profile>) and
`destNamespace` (the profile name) set. When a translation returns
`namespace`, the entry's `namespace` and `namespaces` become that namespace, and
`kustomizeNamespace` is set (keelson.defaultAppSpec renders source.kustomize.namespace).
Two entries with the same Application name fail the render.
*/}}
{{- define "keelson.enabledModules" -}}
{{- $byKey := dict -}}
{{- $seen := dict -}}
{{- range $m := (include "keelson.modules" . | fromYaml).modules -}}
{{- if $m.enabled -}}
{{- $entries := list $m -}}
{{- if hasKey $m "instances" -}}
{{- $entries = list -}}
{{- range $m.instanceNames -}}
{{- $entries = append $entries (merge (dict "instance" . "appName" (printf "%s-%s" $m.name .) "destNamespace" .) (deepCopy $m)) -}}
{{- end -}}
{{- end -}}
{{- range $e := $entries -}}
{{- $t := include "keelson.translations" (dict "root" $ "module" $e) | fromYaml -}}
{{- if not $t.skip -}}
{{- /* A translated namespace (#162) moves the whole module: destination, AppProject and kustomize.namespace. */ -}}
{{- with $t.namespace -}}{{- $e = merge (dict "namespace" . "namespaces" (list .) "kustomizeNamespace" .) $e -}}{{- end -}}
{{- /* Sort key "<wave+100000 zero-padded>-<app name>": string sort == numeric wave order, then name. Valid for waves > -100000. */ -}}
{{- $app := $e.appName | default $e.name -}}
{{- if hasKey $seen $app -}}{{- fail (printf "Application name %s is produced twice (a module named <module>-<profile> collides with an instance, ADR 0009)" $app) -}}{{- end -}}
{{- $_ := set $seen $app true -}}
{{- $_ := set $byKey (printf "%06d-%s" (add (int $e.wave) 100000) $app) $e -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $out := list -}}
{{- range $k := keys $byKey | sortAlpha -}}{{- $out = append $out (get $byKey $k) -}}{{- end -}}
{{- dict "modules" $out | toYaml -}}
{{- end -}}

{{/* keelson.sourceRepos: the AppProject source allowlist. */}}
{{- define "keelson.sourceRepos" -}}
{{- $repos := list .Values.upstream.manifestsRepo -}}
{{- range .Values.argocd.extraSourceRepos -}}{{- $repos = append $repos . -}}{{- end -}}
{{- range (include "keelson.enabledModules" . | fromYaml).modules -}}
{{- if eq .source.type "keelson" -}}{{- $repos = append $repos (include "keelson.selfSource" $ | fromYaml).repoURL -}}{{- end -}}
{{- if eq .source.type "helm" -}}{{- $repos = append $repos .source.helm.repo -}}{{- end -}}
{{- end -}}
{{- uniq $repos | toYaml -}}
{{- end -}}

{{/* keelson.destinationNamespaces: union of namespaces written by enabled modules. */}}
{{- define "keelson.destinationNamespaces" -}}
{{- $ns := list -}}
{{- range (include "keelson.enabledModules" . | fromYaml).modules -}}
{{- $ns = append $ns (.destNamespace | default .namespace) -}}
{{- range .namespaces -}}{{- $ns = append $ns . -}}{{- end -}}
{{- /* keelson components: namespaces named by a values list (e.g. profiles[].name). */ -}}
{{- with (.source).namespacesFrom -}}{{- range (get $.Values .) -}}{{- $ns = append $ns .name -}}{{- end -}}{{- end -}}
{{- end -}}
{{- uniq $ns | sortAlpha | toYaml -}}
{{- end -}}

{{/*
keelson.translations: run every helper in the module's `translations` list
(design 0001 §5.2) and collect its patches and values. Each name maps to a
`keelson.translate.<name>` helper. Call with (dict "root" $ "module" $m).
Returns YAML `{patches: [...], values: {...}, skip: bool}`. A helper returns
`skip: true` when its intent leaves the module with nothing to install (for
example workspaces.kinds: []). `values` is for helm modules (merged into
helm.valuesObject). For an instance (ADR 0009), the helper also gets
`instance`: the profiles[] item of that instance.
A helper may return `namespace` (#162): the whole module moves there. Only for a `kustomize`
module whose registry `namespaces` is exactly `[<namespace>]`, and all helpers must agree.
A helper may return `afterKeep` patches (#170): they go after the #166 keep patches, whatever
`argocd.pruneProtection` says. Only `hub` on a `kustomize` module may (ADR 0011 amendment), or
rendering fails. Each must contain Prune=false: kustomize-check checks it for metadata-postgres,
and for kept kinds while the keep patch is on.
A helper may return `path` (#172): the Application's source.path, instead of the module's
resolvedPath. Only for a `kustomize` module, only a path listed in its `source.optionPaths`, and
only one helper per module may return it, or rendering fails.
*/}}
{{- define "keelson.translations" -}}
{{- $skip := false -}}
{{- $ns := "" -}}
{{- $known := list "domain" "auth" "workspaceKinds" "profileNamespaceLabels" "database" "hub" "mlflow" "mlflowRoutes" "kserve" "pipelinesMlflow" "dashboardLinks" "clusterLocalGateway" -}}
{{- $path := "" -}}
{{- $patches := list -}}
{{- $after := list -}}
{{- $values := dict -}}
{{- $ctx := dict "root" .root "module" .module -}}
{{- with .module.instance -}}
{{- $name := . -}}
{{- range $.root.Values.profiles -}}{{- if eq .name $name -}}{{- $_ := set $ctx "instance" . -}}{{- end -}}{{- end -}}
{{- end -}}
{{- range .module.translations -}}
{{- if not (has . $known) -}}
{{- fail (printf "module %s: unknown translation %q (known: %s)" $.module.name . (join ", " $known)) -}}
{{- end -}}
{{- $out := include (printf "keelson.translate.%s" .) $ctx | fromYaml -}}
{{- $patches = concat $patches ($out.patches | default list) -}}
{{- $after = concat $after ($out.afterKeep | default list) -}}
{{- if and $out.afterKeep (ne . "hub") -}}{{- fail (printf "module %s: translation %s returns afterKeep; only hub may, and a second user needs an Advisor ruling (#170)" $.module.name .) -}}{{- end -}}
{{- $values = mustMergeOverwrite $values ($out.values | default dict) -}}
{{- if $out.skip -}}{{- $skip = true -}}{{- end -}}
{{- with $out.namespace -}}
{{- $m := $.module -}}
{{- if not (and (eq $m.source.type "kustomize") (eq (toJson ($m.namespaces | default list)) (toJson (list $m.namespace)))) -}}
{{- fail (printf "module %s: a translation may set the namespace only for a kustomize module whose namespaces is exactly [namespace]" $m.name) -}}
{{- end -}}
{{- if and $ns (ne $ns .) -}}{{- fail (printf "module %s: translations set two namespaces: %s and %s" $m.name $ns .) -}}{{- end -}}
{{- $ns = . -}}
{{- end -}}
{{- with $out.path -}}
{{- $m := $.module -}}
{{- if ne $m.source.type "kustomize" -}}{{- fail (printf "module %s: a translation may set the path only for a kustomize module (#172)" $m.name) -}}{{- end -}}
{{- if not (has . ($m.source.optionPaths | default list)) -}}{{- fail (printf "module %s: translation path %s is not in source.optionPaths (#172)" $m.name .) -}}{{- end -}}
{{- if $path -}}{{- fail (printf "module %s: two translations set the path (#172)" $m.name) -}}{{- end -}}
{{- $path = . -}}
{{- end -}}
{{- end -}}
{{- if and $after (ne .module.source.type "kustomize") -}}{{- fail (printf "module %s: afterKeep patches need source.type kustomize" .module.name) -}}{{- end -}}
{{- $res := dict "patches" $patches "afterKeep" $after "values" $values "skip" $skip -}}
{{- if $ns -}}{{- $_ := set $res "namespace" $ns -}}{{- end -}}
{{- if $path -}}{{- $_ := set $res "path" $path -}}{{- end -}}
{{- $res | toYaml -}}
{{- end -}}

{{/*
keelson.selfSource: where component Applications pull this chart from
(ADR 0004 point 7). targetRevision defaults to this chart's version.
*/}}
{{- define "keelson.selfSource" -}}
{{- $s := .Values.keelson.selfSource -}}
repoURL: {{ $s.repoURL }}
chart: {{ $s.chart }}
targetRevision: {{ $s.targetRevision | default .Chart.Version | quote }}
{{- end -}}

{{/*
keelson.componentValues: the helm.valuesObject of a component Application: the
component name plus a copy of only the values keys it needs (ADR 0004 point 3).
`source.context` keys are copied too. They may be dotted paths (auth.x), and
they never make an empty component render an Application.
Call with (dict "root" $ "module" $m).
*/}}
{{- define "keelson.componentValues" -}}
{{- $out := dict "component" .module.source.component -}}
{{- range .module.source.values -}}{{- $_ := set $out . (get $.root.Values . | deepCopy) -}}{{- end -}}
{{- range .module.source.context -}}
{{- $parts := splitList "." . -}}
{{- $v := $.root.Values -}}
{{- $key := . -}}
{{- range $parts -}}{{- if kindIs "map" $v -}}{{- $v = get $v . -}}{{- else -}}{{- $v = "" -}}{{- end -}}{{- end -}}
{{- $node := $out -}}
{{- range initial $parts -}}
{{- if not (hasKey $node .) -}}{{- $_ := set $node . dict -}}{{- end -}}
{{- $node = get $node . -}}
{{- if not (kindIs "map" $node) -}}{{- fail (printf "source.context %q: %s is already copied as a value, not a map" $key .) -}}{{- end -}}
{{- end -}}
{{- $_ := set $node (last $parts) (deepCopy $v) -}}
{{- end -}}
{{- /* source.dexIssuer (#257): the parent's Dex issuer, only when connectors make it public. */ -}}
{{- if and .module.source.dexIssuer (include "keelson.dex.hasConnectors" $.root) -}}
{{- $_ := set $out "keelson" (merge (dict "dexIssuer" (include "keelson.dex.issuer" $.root)) ($out.keelson | default dict)) -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
keelson.defaultAppSpec: the shared Application spec for one module.
Call with (dict "root" $ "module" $m).
*/}}
{{- define "keelson.defaultAppSpec" -}}
{{- $v := .root.Values -}}
project: {{ $v.argocd.project }}
destination:
  server: {{ $v.argocd.destinationServer }}
  namespace: {{ .module.destNamespace | default .module.namespace }}
{{- if eq .module.source.type "keelson" }}
source:
  {{- include "keelson.selfSource" .root | nindent 2 }}
  helm:
    valuesObject:
      {{- include "keelson.componentValues" . | nindent 6 }}
{{- else if eq .module.source.type "helm" }}
{{- $h := .module.source.helm }}
{{- /* ADR 0005: static module values, then the translation's values on top. digest is checked by chart-cache, not rendered. */}}
{{- $vals := mustMergeOverwrite (deepCopy (.module.source.values | default dict)) (include "keelson.translations" . | fromYaml | dig "values" dict) }}
source:
  repoURL: {{ $h.repo }}
  chart: {{ $h.chart }}
  targetRevision: {{ $h.version | toString | quote }}
  {{- with $vals }}
  helm:
    valuesObject:
      {{- toYaml . | nindent 6 }}
  {{- end }}
{{- else }}
{{- $tr := include "keelson.translations" . | fromYaml }}
source:
  repoURL: {{ $v.upstream.manifestsRepo }}
  targetRevision: {{ $v.upstream.manifestsRef | quote }}
  {{- /* A translation may pick one of the module's source.optionPaths (#172). */}}
  path: {{ $tr.path | default .module.resolvedPath }}
  {{- /* Prune protection (#166) comes after the translation patches, then afterKeep (#170), then any appSpecOverride patch. */}}
  {{- $patches := $tr.patches | default list }}
  {{- $patches = concat $patches (include "keelson.keepPatches" . | fromYaml | dig "patches" list | default list) }}
  {{- $patches = concat $patches ($tr.afterKeep | default list) }}
  {{- if or $patches .module.kustomizeNamespace }}
  kustomize:
    {{- with .module.kustomizeNamespace }}
    namespace: {{ . }}
    {{- end }}
    {{- with $patches }}
    patches:
      {{- toYaml . | nindent 6 }}
    {{- end }}
  {{- end }}
{{- end }}
syncPolicy:
  automated:
    prune: true
    selfHeal: true
  syncOptions:
    - ServerSideApply=true
    {{- if eq .module.source.type "keelson" }}
    {{- /* No CreateNamespace: components write into namespaces that other modules or controllers own. */}}
    - SkipDryRunOnMissingResource=true
    {{- else if .module.instance }}
    {{- /* ADR 0009 point 4: the profile controller owns an instance's namespace. */}}
    {{- else if .module.kustomizeNamespace }}
    {{- /* A translated namespace is a profile namespace: the profile controller owns it (#162). */}}
    - CreateNamespace=false
    {{- else }}
    - CreateNamespace=true
    {{- end }}
    {{- if .module.ignoreDifferences }}
    {{- /* applications.yaml re-applies this (and ignoreDifferences) after any appSpecOverride. */}}
    - RespectIgnoreDifferences=true
    {{- end }}
  retry:
    limit: 10
    backoff:
      duration: 10s
      factor: 2
      maxDuration: 5m
{{- with .module.ignoreDifferences }}
ignoreDifferences:
  {{- toYaml . | nindent 2 }}
{{- end }}
info:
  {{- include "keelson.appInfo" . | nindent 2 }}
{{- end -}}

{{/*
keelson.appInfo: (#214) spec.info rows as a YAML list: Docs (the module's `docs`), Troubleshooting and
Stability. Links are `<Chart.Home>/blob/v<Chart.Version>/<path>`, the installed release. Fails without `docs`.
Call with (dict "root" $ "module" $m).
*/}}
{{- define "keelson.appInfo" -}}
{{- $m := .module -}}
{{- if not (hasKey $m "docs") -}}
{{- fail (printf "modules/%s.yaml: missing required field \"docs\" (a page under docs/, #214)" $m.name) -}}
{{- end -}}
{{- if not (and (kindIs "string" $m.docs) $m.docs) -}}{{- fail (printf "modules/%s.yaml: docs must be a string" $m.name) -}}{{- end -}}
{{- if not (has $m.stability (list "experimental" "ga")) -}}{{- fail (printf "modules/%s.yaml: stability must be experimental or ga (#190)" $m.name) -}}{{- end -}}
{{- $base := printf "%s/blob/v%s" (trimSuffix "/" .root.Chart.Home) .root.Chart.Version -}}
{{- list
  (dict "name" "Docs" "value" (printf "%s/%s" $base $m.docs))
  (dict "name" "Troubleshooting" "value" (printf "%s/docs/troubleshooting/applications.md" $base))
  (dict "name" "Stability" "value" (toString $m.stability)) | toYaml -}}
{{- end -}}

{{/*
keelson.keepPatches: (#166, #289) for each kind in the module's `keep` that argocd.pruneProtection
turns on (crds, then pvcs, then namespaces), one patch that adds argocd.argoproj.io/sync-options: Prune=false
to every object of that kind. A missing or null key counts as on; only false turns it off. Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...]}`.
Another engine (ADR 0012 point 3) also passes `engine` (its name in the patch header), `annotation` (the
`key: value` line it writes) and `always: true` (no switch: every listed kind is kept). ArgoCD passes none.
*/}}
{{- define "keelson.keepPatches" -}}
{{- $kinds := dict
  "crds" (dict "api" "apiextensions.k8s.io/v1" "target" (dict "group" "apiextensions.k8s.io" "version" "v1" "kind" "CustomResourceDefinition") "short" "a CRD" "why" "pruning one deletes every resource of its kind")
  "pvcs" (dict "api" "v1" "target" (dict "version" "v1" "kind" "PersistentVolumeClaim") "short" "a PVC" "why" "pruning one deletes its data")
  "namespaces" (dict "api" "v1" "target" (dict "version" "v1" "kind" "Namespace") "short" "a Namespace" "why" "pruning one deletes every object in it, PVCs included" "issue" "#289") -}}
{{- $on := .root.Values.argocd.pruneProtection | default dict -}}
{{- $keep := .module.keep | default list -}}
{{- $patches := list -}}
{{- range $k := list "crds" "pvcs" "namespaces" -}}
{{- if and (has $k $keep) (or $.always (ne (toString (get $on $k)) "false")) -}}
{{- $d := get $kinds $k -}}
{{- $switch := ternary "always on under this engine (ADR 0012)" (printf "turned off with argocd.pruneProtection.%s" $k) (not (not $.always)) -}}
{{- $patch := printf `# purpose: %s never prunes %s; %s (%s)
# upstream: none
# remove-when: never; Keelson policy, %s
apiVersion: %s
kind: %s
metadata:
  name: keelson-prune-protection  # ignored: the target selects the objects
  annotations:
    %s` ($.engine | default "ArgoCD") $d.short $d.why ($d.issue | default "#166") $switch $d.api $d.target.kind ($.annotation | default "argocd.argoproj.io/sync-options: Prune=false") -}}
{{- $patches = append $patches (dict "target" $d.target "patch" $patch) -}}
{{- end -}}
{{- end -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{/*
keelson.checkKeep: a module's `keep` (#166, #289) lists crds, pvcs and/or namespaces, with no duplicates, on a
`source.type: kustomize` module. `make kustomize-check` checks it against the build.
Call with (dict "path" $path "module" $m).
*/}}
{{- define "keelson.checkKeep" -}}
{{- $k := .module.keep -}}
{{- if not (kindIs "slice" $k) -}}{{- fail (printf "%s: keep must be a list (crds, pvcs, namespaces)" .path) -}}{{- end -}}
{{- if ne (toString .module.source.type) "kustomize" -}}
{{- fail (printf "%s: keep is only for source.type kustomize (#166); a %s source cannot be patched" .path (toString .module.source.type)) -}}
{{- end -}}
{{- range $k -}}{{- if not (has (toString .) (list "crds" "pvcs" "namespaces")) -}}{{- fail (printf "%s: keep item %v is not crds, pvcs or namespaces" $.path .) -}}{{- end -}}{{- end -}}
{{- if ne (len $k) (len (uniq $k)) -}}{{- fail (printf "%s: keep has a duplicate item" .path) -}}{{- end -}}
{{- end -}}

{{/*
keelson.checkHelmSource: a `source.type: helm` module (ADR 0005). source.helm
needs repo (no scheme, or https://), chart, an exact stable version (X.Y.Z)
and digest (sha256:<64 hex>, checked by `make chart-cache`, not rendered).
Optional source.values is a map. No path or component.
Call with (dict "path" $path "source" $m.source).
*/}}
{{- define "keelson.checkHelmSource" -}}
{{- $p := .path -}}
{{- $h := .source.helm -}}
{{- range $k := list "path" "component" "platformPaths" "optionPaths" -}}
{{- if hasKey $.source $k -}}{{- fail (printf "%s: source.%s is not allowed for source.type helm" $p $k) -}}{{- end -}}
{{- end -}}
{{- if not (kindIs "map" $h) -}}{{- fail (printf "%s: source.helm must be a map with repo, chart, version and digest" $p) -}}{{- end -}}
{{- range $k := list "repo" "chart" "version" "digest" -}}
{{- if not (and (kindIs "string" (get $h $k)) (get $h $k)) -}}{{- fail (printf "%s: source.helm.%s must be a non-empty string" $p $k) -}}{{- end -}}
{{- end -}}
{{- if not (regexMatch `^(https://)?[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]+)?(/[a-z0-9._-]+)*$` $h.repo) -}}
{{- fail (printf "%s: source.helm.repo %q must be an OCI repo without a scheme (ghcr.io/x/charts) or an https:// Helm repo" $p $h.repo) -}}
{{- end -}}
{{- if not (regexMatch `^[0-9]+\.[0-9]+\.[0-9]+$` $h.version) -}}
{{- fail (printf "%s: source.helm.version %q must be an exact stable version X.Y.Z (ADR 0005 point 3)" $p $h.version) -}}
{{- end -}}
{{- if not (regexMatch `^sha256:[0-9a-f]{64}$` $h.digest) -}}
{{- fail (printf "%s: source.helm.digest must be sha256:<64 hex>" $p) -}}
{{- end -}}
{{- if and (hasKey .source "values") (not (kindIs "map" .source.values)) -}}
{{- fail (printf "%s: source.values must be a map for source.type helm" $p) -}}
{{- end -}}
{{- end -}}

{{/*
keelson.checkInstances: a module's `instances` (ADR 0009): `from: profiles`
(the only source in v0.3) and `enabledBy`, a dotted path inside each item
that must be a bool. Call with (dict "path" $path "module" $m).
*/}}
{{- define "keelson.checkInstances" -}}
{{- $i := .module.instances -}}
{{- if not (kindIs "map" $i) -}}{{- fail (printf "%s: instances must be a map with from and enabledBy" .path) -}}{{- end -}}
{{- if ne (toString $i.from) "profiles" -}}{{- fail (printf "%s: instances.from must be profiles (ADR 0009)" .path) -}}{{- end -}}
{{- if not (and (kindIs "string" $i.enabledBy) (regexMatch `^[A-Za-z][A-Za-z0-9]*(\.[A-Za-z][A-Za-z0-9]*)*$` $i.enabledBy)) -}}
{{- fail (printf "%s: instances.enabledBy must be a dotted path, for example mlflow.enabled" .path) -}}
{{- end -}}
{{- if hasKey .module "namespace" -}}{{- fail (printf "%s: namespace is not allowed with instances; each instance uses its profile name (ADR 0009)" .path) -}}{{- end -}}
{{- if hasKey .module "namespaces" -}}{{- fail (printf "%s: namespaces is not allowed with instances (ADR 0009)" .path) -}}{{- end -}}
{{- end -}}

{{/*
keelson.instanceNames: the profile names whose `instances.enabledBy` path is
true, in profiles[] order. Returns a YAML list. Call with (dict "root" $
"module" $m).
*/}}
{{- define "keelson.instanceNames" -}}
{{- $out := list -}}
{{- $parts := splitList "." .module.instances.enabledBy -}}
{{- range .root.Values.profiles -}}
{{- $v := . -}}
{{- range $parts -}}{{- if kindIs "map" $v -}}{{- $v = get $v . -}}{{- else -}}{{- $v = false -}}{{- end -}}{{- end -}}
{{- if and (kindIs "bool" $v) $v -}}{{- $out = append $out .name -}}{{- end -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
keelson.mergeSyncOptions: merge syncOptions by key (the text before the first "=").
Start with base, in order. An override entry replaces the entry with the same key,
or is added at the end. force entries then apply the same way, so an override can't change them.
Example: base [ServerSideApply=true, CreateNamespace=true] + override [CreateNamespace=false, PruneLast=true]
  -> [ServerSideApply=true, CreateNamespace=false, PruneLast=true]
Call with (dict "base" list "override" list "force" list). Returns YAML {items: [...]}.
*/}}
{{- define "keelson.mergeSyncOptions" -}}
{{- $keys := list -}}
{{- $vals := dict -}}
{{- range $o := concat (.base | default list) (.override | default list) (.force | default list) -}}
{{- $k := regexReplaceAll "=.*$" (toString $o) "" -}}
{{- if not (hasKey $vals $k) -}}{{- $keys = append $keys $k -}}{{- end -}}
{{- $_ := set $vals $k (toString $o) -}}
{{- end -}}
{{- $out := list -}}
{{- range $keys -}}{{- $out = append $out (get $vals .) -}}{{- end -}}
{{- toYaml (dict "items" $out) -}}
{{- end -}}

{{/*
keelson.mergeInfo: (#214) merge spec.info rows by name, like keelson.mergeSyncOptions: an override row
replaces the base row with the same name, or is added at the end. Example: [Docs=a, Stability=x] +
[Docs=c, Owner=d] -> [Docs=c, Stability=x, Owner=d]. Call with (dict "base" list "override" list).
Returns YAML {items: [...]}.
*/}}
{{- define "keelson.mergeInfo" -}}
{{- $names := list -}}
{{- $rows := dict -}}
{{- range $i := concat (.base | default list) (.override | default list) -}}
{{- if not (hasKey $rows $i.name) -}}{{- $names = append $names $i.name -}}{{- end -}}
{{- $_ := set $rows $i.name (dict "name" $i.name "value" $i.value) -}}
{{- end -}}
{{- $out := list -}}
{{- range $names -}}{{- $out = append $out (get $rows .) -}}{{- end -}}
{{- toYaml (dict "items" $out) -}}
{{- end -}}


{{/*
keelson.checkIgnoreDifference: one ignoreDifferences entry, from the registry or from an
appSpecOverride. It must be a map with a kind, and name at least one field to ignore
(jsonPointers, jqPathExpressions or managedFieldsManagers) as a non-empty list.
Each list item must be a non-empty string.
Call with (dict "where" "<location>" "entry" $d).
*/}}
{{- define "keelson.checkIgnoreDifference" -}}
{{- $d := .entry -}}
{{- $where := .where -}}
{{- if not (and (kindIs "map" $d) (kindIs "string" $d.kind) $d.kind) -}}
{{- fail (printf "%s: must be a map with a kind" $where) -}}
{{- end -}}
{{- $named := false -}}
{{- range $f := list "jsonPointers" "jqPathExpressions" "managedFieldsManagers" -}}
{{- if hasKey $d $f -}}
{{- $v := get $d $f -}}
{{- if not (kindIs "slice" $v) -}}{{- fail (printf "%s.%s: must be a list" $where $f) -}}{{- end -}}
{{- if gt (len $v) 0 -}}{{- $named = true -}}{{- end -}}
{{- range $j, $item := $v -}}
{{- if not (and (kindIs "string" $item) $item) -}}
{{- fail (printf "%s.%s[%d]: must be a non-empty string" $where $f $j) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if not $named -}}
{{- fail (printf "%s: must name jsonPointers, jqPathExpressions or managedFieldsManagers" $where) -}}
{{- end -}}
{{- end -}}


{{/*
keelson.checkOverride: appSpecOverride is an allow-list at every level, so new
ArgoCD or Kustomize fields (sourceHydrator, kustomize.components, ...) are
rejected by default and sources stay pinned (hard rule 3).
  spec:             syncPolicy, ignoreDifferences, info, revisionHistoryLimit, source
  each info row:    name and value (non-empty strings); not Stability (#214)
  source:           path, kustomize
  source.kustomize: patches, commonLabels, commonAnnotations, namePrefix, nameSuffix, replicas
  each patch:       patch (string, required), target, options
A `keelson` component or a `helm` module may not override source at all.
Allowed keys may not be null. A patch may not touch an image (hard rule 2).
Call with (dict "module" $name "override" $o "sourceType" $type).
*/}}
{{- define "keelson.checkOverride" -}}
{{- $where := printf "advanced.modules.%s.appSpecOverride" .module -}}
{{- if and (eq .sourceType "keelson") (hasKey .override "source") -}}
{{- fail (printf "%s.source: not allowed for a Keelson component (ADR 0004); its source is keelson.selfSource" $where) -}}
{{- end -}}
{{- if and (eq .sourceType "helm") (hasKey .override "source") -}}
{{- fail (printf "%s.source: not allowed for a helm module (ADR 0005); its chart and values come from the module and its translation" $where) -}}
{{- end -}}
{{- include "keelson.checkKeys" (dict "where" $where "obj" .override "allowed" (list "syncPolicy" "ignoreDifferences" "info" "revisionHistoryLimit" "source")) -}}
{{- if and (hasKey .override "ignoreDifferences") (not (kindIs "slice" .override.ignoreDifferences)) -}}
{{- fail (printf "%s.ignoreDifferences: must be a list" $where) -}}
{{- end -}}
{{- range $i, $d := .override.ignoreDifferences -}}
{{- include "keelson.checkIgnoreDifference" (dict "where" (printf "%s.ignoreDifferences[%d]" $where $i) "entry" $d) -}}
{{- end -}}
{{- /* info (#214) merges by exact name (keelson.mergeInfo). Names are compared trimmed and lower-case, so a
       look-alike of Docs or Troubleshooting, a second Stability or a duplicate fails instead of adding a row. */ -}}
{{- $seen := dict -}}
{{- if and (hasKey .override "info") (not (kindIs "slice" .override.info)) -}}
{{- fail (printf "%s.info: must be a list" $where) -}}
{{- end -}}
{{- range $i, $r := .override.info -}}
{{- $iw := printf "%s.info[%d]" $where $i -}}
{{- if not (and (kindIs "map" $r) (kindIs "string" $r.name) $r.name (kindIs "string" $r.value) $r.value) -}}
{{- fail (printf "%s: must have a non-empty name and value" $iw) -}}
{{- end -}}
{{- include "keelson.checkKeys" (dict "where" $iw "obj" $r "allowed" (list "name" "value")) -}}
{{- $key := $r.name | trim | lower -}}
{{- if eq $key "stability" -}}
{{- fail (printf "%s: Stability comes from the module file and cannot be overridden" $iw) -}}
{{- end -}}
{{- range $g := list "Docs" "Troubleshooting" -}}
{{- if and (eq $key (lower $g)) (ne $r.name $g) -}}
{{- fail (printf "%s: name %q looks like the generated row %s; write it exactly to replace it" $iw $r.name $g) -}}
{{- end -}}
{{- end -}}
{{- if hasKey $seen $key -}}{{- fail (printf "%s: name %q is used twice" $iw $r.name) -}}{{- end -}}
{{- $_ := set $seen $key true -}}
{{- end -}}
{{- if and (hasKey .override "syncPolicy") (not (kindIs "map" .override.syncPolicy)) -}}
{{- fail (printf "%s.syncPolicy: must be a map" $where) -}}
{{- end -}}
{{- if and (kindIs "map" .override.syncPolicy) (hasKey .override.syncPolicy "syncOptions") (not (kindIs "slice" .override.syncPolicy.syncOptions)) -}}
{{- fail (printf "%s.syncPolicy.syncOptions: must be a list" $where) -}}
{{- end -}}
{{- range $i, $o := (dig "syncPolicy" "syncOptions" list .override) -}}
{{- if not (and (kindIs "string" $o) (regexMatch "^[A-Za-z]+=\\S+$" $o)) -}}
{{- fail (printf "%s.syncPolicy.syncOptions[%d]: must be Key=Value, got %v" $where $i $o) -}}
{{- end -}}
{{- end -}}
{{- if and (hasKey .override "source") (not (kindIs "map" .override.source)) -}}{{- fail (printf "%s.source: must be a map" $where) -}}{{- end -}}
{{- if and (kindIs "map" .override.source) (hasKey .override.source "kustomize") (not (kindIs "map" .override.source.kustomize)) -}}{{- fail (printf "%s.source.kustomize: must be a map" $where) -}}{{- end -}}
{{- with .override.source -}}
{{- include "keelson.checkKeys" (dict "where" (printf "%s.source" $where) "obj" . "allowed" (list "path" "kustomize")) -}}
{{- with .kustomize -}}
{{- $kw := printf "%s.source.kustomize" $where -}}
{{- include "keelson.checkKeys" (dict "where" $kw "obj" . "allowed" (list "patches" "commonLabels" "commonAnnotations" "namePrefix" "nameSuffix" "replicas")) -}}
{{- if hasKey . "patches" -}}
{{- if not (kindIs "slice" .patches) -}}{{- fail (printf "%s.patches: must be a list" $kw) -}}{{- end -}}
{{- range $i, $pt := .patches -}}
{{- $pw := printf "%s.patches[%d]" $kw $i -}}
{{- if not (kindIs "map" $pt) -}}{{- fail (printf "%s: must be a map" $pw) -}}{{- end -}}
{{- include "keelson.checkKeys" (dict "where" $pw "obj" $pt "allowed" (list "patch" "target" "options")) -}}
{{- if not (and (kindIs "string" $pt.patch) $pt.patch) -}}{{- fail (printf "%s.patch: must be a non-empty string" $pw) -}}{{- end -}}
{{- include "keelson.checkPatchImage" (dict "where" $pw "patch" $pt.patch) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* keelson.checkKeys: fail on keys outside `allowed`, and on null values. */}}
{{- define "keelson.checkKeys" -}}
{{- $c := . -}}
{{- range $k := keys .obj | sortAlpha -}}
{{- if not (has $k $c.allowed) -}}
{{- fail (printf "%s.%s: not allowed (allowed: %s)" $c.where $k (join ", " $c.allowed)) -}}
{{- end -}}
{{- if kindIs "invalid" (get $c.obj $k) -}}
{{- fail (printf "%s.%s: must not be null" $c.where $k) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
keelson.checkPatchImage: fail if an inline patch touches a container image.
Checks the raw text (YAML or JSON key `image`, or a JSON6902 path ending in
/image) and, when it parses, the canonical JSON of the patch.
*/}}
{{- define "keelson.checkPatchImage" -}}
{{- $re := `(^|[^A-Za-z0-9_])["']?image["']?\s*:|/image($|[^A-Za-z0-9_])` -}}
{{- $raw := .patch -}}
{{- $canon := "" -}}
{{- $asMap := fromYaml $raw -}}
{{- if not (hasKey $asMap "Error") -}}{{- $canon = toJson $asMap -}}
{{- else -}}
{{- $asList := fromYamlArray $raw -}}
{{- if not (and (eq (len $asList) 1) (kindIs "string" (first $asList)) (hasPrefix "error" (first $asList))) -}}{{- $canon = toJson $asList -}}{{- end -}}
{{- end -}}
{{- if or (regexMatch $re $raw) (regexMatch `"image":|/image"` $canon) -}}
{{- fail (printf "%s.patch: may not change an image (hard rule 2)" .where) -}}
{{- end -}}
{{- end -}}
