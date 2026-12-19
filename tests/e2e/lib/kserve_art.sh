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

# kserve_webhook_unreachable <stderr>: the API server could not call KServe's webhook (not a denial).
kserve_webhook_unreachable() {
  [[ "$1" == *"failed calling webhook"* ]] \
    && [[ "$1" == *"context deadline exceeded"* || "$1" == *"connection refused"* || "$1" == *"no endpoints available"* \
          || "$1" == *"connection reset by peer"* || "$1" == *"i/o timeout"* || "$1" == *": EOF"* ]]
}

# kserve_art_default_check <namespace>: the defaulted ART tag equals the controller tag.
kserve_art_default_check() {
  local ns="$1" img want got
  img="$(kubectl -n kserve get deployment kserve-controller-manager \
    -o jsonpath='{.spec.template.spec.containers[?(@.name=="manager")].image}')" \
    || fail "could not read the kserve-controller-manager image"
  want="$(kserve_art_tag "$img")" || fail "kserve-controller-manager image '$img' is not kserve/kserve-controller:vX.Y.Z"
  # The webhook may not answer yet right after a kserve-controller-manager restart (#265 part 2b, #351):
  # retry only a webhook that could not be called; any other error, a denial too, fails at once.
  local tries="${KSERVE_ART_TRIES:-24}" delay="${KSERVE_ART_DELAY:-5}" try=1 err
  err="$(mktemp)"
  until got="$(kubectl create --dry-run=server -o jsonpath='{.spec.explainer.art.runtimeVersion}' -f - 2>"$err" <<YAML
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata: {generateName: art-dry-run-, namespace: $ns}
spec:
  predictor: {model: {modelFormat: {name: sklearn}, storageUri: "gs://kfserving-examples/models/sklearn/1.0/model"}}
  explainer: {art: {type: SquareAttack}}
YAML
)"; do
    if (( try < tries )) && kserve_webhook_unreachable "$(cat "$err")"; then
      try=$((try + 1)); sleep "$delay"; continue
    fi
    cat "$err" >&2; rm -f "$err"
    (( try > 1 )) && fail "server-side dry run of an InferenceService with an ART explainer was rejected after $try tries, $(( (try - 1) * delay ))s of waiting for KServe's webhook (#223, #351)"
    fail "server-side dry run of an InferenceService with an ART explainer was rejected (#223)"
  done
  rm -f "$err"
  (( try > 1 )) && echo "note KServe's webhook answered the ART dry run on try $try, after $(( (try - 1) * delay ))s (#351)"
  [[ -n "$got" ]] || fail "KServe's defaulter set no spec.explainer.art.runtimeVersion (#223)"
  [[ "$got" == "$want" ]] || fail "ART explainer default tag is '$got', expected the kserve-controller tag '$want' (#223)"
  echo "ok   ART explainer default tag is $got, the kserve-controller tag (#223)"
}
