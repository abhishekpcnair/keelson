# shellcheck shell=bash
# KServe ART explainer default tag check (#223), tested by tests/e2e/test_kserve_art.sh.
# Keelson pins explainers.art.defaultImageVersion in ConfigMap kserve/inferenceservice-config to the
# kserve-controller tag. A server-side dry run of an InferenceService with an ART explainer and no
# runtimeVersion goes through KServe's defaulter webhook (sideEffects: None), which writes the default
# tag into spec.explainer.art.runtimeVersion. No pod is created and no image is pulled.
# Strict: a missing controller tag, a rejected dry run or an empty runtimeVersion fails the row.

# kserve_art_tag <image>: the tag of a kserve/kserve-controller:vX.Y.Z image, or nothing.
kserve_art_tag() {
  [[ "$1" =~ ^kserve/kserve-controller:(v[0-9]+\.[0-9]+\.[0-9]+)$ ]] && echo "${BASH_REMATCH[1]}"
}

# kserve_art_default_check <namespace>: the defaulted ART tag equals the controller tag.
kserve_art_default_check() {
  local ns="$1" img want got
  img="$(kubectl -n kserve get deployment kserve-controller-manager \
    -o jsonpath='{.spec.template.spec.containers[?(@.name=="manager")].image}')" \
    || fail "could not read the kserve-controller-manager image"
  want="$(kserve_art_tag "$img")" || fail "kserve-controller-manager image '$img' is not kserve/kserve-controller:vX.Y.Z"
  got="$(kubectl create --dry-run=server -o jsonpath='{.spec.explainer.art.runtimeVersion}' -f - <<YAML
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata: {generateName: art-dry-run-, namespace: $ns}
spec:
  predictor: {model: {modelFormat: {name: sklearn}, storageUri: "gs://kfserving-examples/models/sklearn/1.0/model"}}
  explainer: {art: {type: SquareAttack}}
YAML
)" || fail "server-side dry run of an InferenceService with an ART explainer was rejected (#223)"
  [[ -n "$got" ]] || fail "KServe's defaulter set no spec.explainer.art.runtimeVersion (#223)"
  [[ "$got" == "$want" ]] || fail "ART explainer default tag is '$got', expected the kserve-controller tag '$want' (#223)"
  echo "ok   ART explainer default tag is $got, the kserve-controller tag (#223)"
}
