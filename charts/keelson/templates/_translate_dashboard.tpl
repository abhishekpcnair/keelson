{{/*
Dashboard menu (#216). Upstream's menu is one JSON string, `links` in ConfigMap
dashboard-config; restated/dashboard-links.yaml keeps a copy of it.
*/}}

{{/*
keelson.translate.dashboardLinks: `dashboard` values -> one JSON 6902 patch that replaces
data.links of ConfigMap dashboard-config with upstream's menu (the re-stated copy), minus the
entries of modules that are off (hideDisabledModules) and plus the user's externalLinks.
A module is on when keelson.modules enables it, so the engine renders its Application
(model-registry also needs hub.modelRegistry.profile). keelson.modules runs translations only
for keelson components, never this one, so there is no recursion.
No patch when nothing is asked, or when the result equals upstream's menu: the default render
stays upstream's byte for byte. toPrettyJson sorts keys; the dashboard parses the JSON.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.translate.dashboardLinks" -}}
{{- $d := .root.Values.dashboard | default dict -}}
{{- $hide := eq (dig "hideDisabledModules" false $d) true -}}
{{- $ext := $d.externalLinks | default list -}}
{{- $patches := list -}}
{{- if or $hide $ext -}}
{{- $upstream := (.root.Files.Get "restated/dashboard-links.yaml" | fromYaml).links | default "{}" | fromJson -}}
{{- if not $upstream.menuLinks -}}
{{- fail "restated/dashboard-links.yaml is missing, or its links JSON has no menuLinks (#216)" -}}
{{- end -}}
{{- $links := deepCopy $upstream -}}
{{- if $hide -}}
{{- $on := dict -}}
{{- range (include "keelson.modules" .root | fromYaml).modules -}}{{- if .enabled -}}{{- $_ := set $on .name true -}}{{- end -}}{{- end -}}
{{- $off := list -}}
{{- range $prefix, $mod := include "keelson.dashboard.menuOwners" . | fromYaml -}}
{{- if not (hasKey $on $mod) -}}{{- $off = append $off $prefix -}}{{- end -}}
{{- end -}}
{{- range $k := list "menuLinks" "quickLinks" -}}
{{- if hasKey $links $k -}}
{{- $_ := set $links $k (include "keelson.dashboard.visible" (dict "items" (get $links $k) "off" $off) | fromYamlArray) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $items := $links.externalLinks | default list -}}
{{- range $ext -}}
{{- $i := dict "type" "item" "text" .text "link" .link -}}
{{- with .icon -}}{{- $_ := set $i "icon" . -}}{{- end -}}
{{- $items = append $items $i -}}
{{- end -}}
{{- $_ := set $links "externalLinks" $items -}}
{{- if ne (toJson $links) (toJson $upstream) -}}
{{- $p := include "keelson.translate.dashboardLinks.patch" (dict "links" $links) -}}
{{- $patches = append $patches (dict "patch" $p "target" (dict "version" "v1" "kind" "ConfigMap" "name" "dashboard-config")) -}}
{{- end -}}
{{- end -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{- define "keelson.translate.dashboardLinks.patch" -}}
# purpose: the central dashboard menu from Keelson values (dashboard.externalLinks, dashboard.hideDisabledModules)
# upstream: none (the menu is one JSON string; a patch must replace all of it)
# remove-when: upstream lets components add or hide their own dashboard menu entries
- op: replace
  path: /data/links
  value: |-
    {{- toPrettyJson .links | nindent 4 }}
{{- end -}}

{{/*
keelson.dashboard.visible: the menu entries in .items whose link starts with none of the
prefixes in .off. A section keeps its visible items, and is dropped when none is left.
Returns a YAML list; use with fromYamlArray.
*/}}
{{- define "keelson.dashboard.visible" -}}
{{- $out := list -}}
{{- range $e := .items -}}
{{- $keep := true -}}
{{- range $.off -}}{{- if hasPrefix . (toString ($e.link | default "")) -}}{{- $keep = false -}}{{- end -}}{{- end -}}
{{- if and $keep (eq (toString $e.type) "section") $e.items -}}
{{- $sub := include "keelson.dashboard.visible" (dict "items" $e.items "off" $.off) | fromYamlArray -}}
{{- if $sub -}}{{- $e = set (deepCopy $e) "items" $sub -}}{{- else -}}{{- $keep = false -}}{{- end -}}
{{- end -}}
{{- if $keep -}}{{- $out = append $out $e -}}{{- end -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
keelson.dashboard.menuOwners: link prefix -> the module that serves it. Every relative
menu and quick link in upstream's menu starts with one prefix, every prefix is used, and
every module exists; make kustomize-check fails otherwise (hack/kustomize_check.py).
*/}}
{{- define "keelson.dashboard.menuOwners" -}}
/workspaces/: workspaces
/katib/: katib
/kserve-endpoints/: kserve-ui
/model-registry/: model-registry
/pipeline/: pipelines
{{- end -}}
