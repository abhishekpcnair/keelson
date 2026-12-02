{{/*
keelson.translate.kserve: fixed patches on the opt-in kserve module (#223, design 0001 §5.2).
It has no intent and no values, like the hub catalog patch. One patch pins the default tag of
the ART explainer image in ConfigMap/inferenceservice-config: upstream's is `latest` (hard rule 3).
The image repository stays upstream's, byte for byte. Rule R5 allows this one patch through its
R5_PINNED_CONFIG table in hack/check_rules.py. `make kustomize-check` fails if upstream changes
`explainers`, or if the tag differs from the kserve-controller tag in the same build.
Call with (dict "root" $ "module" $m). Returns YAML `{patches: [...]}`.
*/}}
{{- define "keelson.translate.kserve" -}}
{{- $target := dict "version" "v1" "kind" "ConfigMap" "name" "inferenceservice-config" -}}
{{- $patches := list (dict "patch" (include "keelson.translate.kserve.artExplainer" .) "target" $target) -}}
{{- dict "patches" $patches | toYaml -}}
{{- end -}}

{{/*
keelson.translate.kserve.artExplainer: the headed JSON6902 patch that sets
explainers.art.defaultImageVersion to the KServe release tag (#223).
*/}}
{{- define "keelson.translate.kserve.artExplainer" -}}
# purpose: pin the ART explainer's default image tag; upstream's default is `latest` (hard rule 3)
# upstream: none
# remove-when: applications/kserve/kserve sets explainers.art.defaultImageVersion to a release tag
- op: replace
  path: /data/explainers
  value: |-
    {
        "art": {
            "image" : "kserve/art-explainer",
            "defaultImageVersion": "v0.21.0"
        }
    }
{{- end -}}
