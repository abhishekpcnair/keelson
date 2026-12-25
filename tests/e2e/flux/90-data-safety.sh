#!/usr/bin/env bash
# scopes: core:helm@flux profiles:helm@flux tls:helm@flux knative:helm@flux kserve:helm@flux kserve-jwt:helm@flux
# Data safety under Flux (#395, ADR 0012 point 3): removing a Flux object never deletes a workload or
# data. Access objects go with their release, unless the releases are suspended first.
# It runs last (90): it ends with `helm uninstall keelson`. The steps cover every row of the ADR's table, but two:
# `flux uninstall`, and "an object leaves the upstream source" for the kept kinds (CRD, PVC, Namespace).
# "Kept" means: the object is there, is not being deleted, and has the UID it had before. A new object
# with the old name counts as lost data. `track` compares, after every step:
#   - every PVC, Namespace, CRD, Deployment, StatefulSet, DaemonSet, Profile and Certificate of the cluster;
#   - every object in the inventory of a Keelson Kustomization, whatever its kind.
# One case is not a loss, and `track` prints it as "pruned": the step expects a values change to rename a
# generated object, and names it. The old object must be of the second group, and must have left the inventory
# of a Kustomization that is still there. A step expects none by default, and each one it names exactly once.
# The scope decides the steps: core has no HelmRelease, so it runs steps 1, 2 and 8; tls runs the
# keelson-tls steps and step 8; profiles runs steps 1 to 9; knative runs the steps of core and step K (#434); kserve and kserve-jwt run the steps of core and step S (#435).
# Usage: E2E_ENGINE=flux E2E_SCOPE=profiles:helm@flux tests/e2e/flux/90-data-safety.sh  (after `make e2e`)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

SCOPE="${E2E_SCOPE:?set E2E_SCOPE, for example profiles:helm@flux}"
NS="$(engine_namespace)"
RELEASE=keelson
CHART="$E2E_ROOT/charts/keelson"
KS=kustomizations.kustomize.toolkit.fluxcd.io
HR=helmreleases.helm.toolkit.fluxcd.io
KEELSON=(-l app.kubernetes.io/part-of=keelson)
P1=kubeflow-user-example-com P2=keelson-e2e-added P3=keelson-e2e-solo
BOB=user-bob-example-com-clusterrole-edit ALICE=user-alice-example-com-clusterrole-edit
RB=rolebindings.rbac.authorization.k8s.io AP=authorizationpolicies.security.istio.io
W="$(mktemp -d)"
k() { kubectl --request-timeout=60s "$@"; }
on_failure() {  # registered with on_exit: the HelmRelease conditions and the controller logs (the issue's stop conditions ask for them)
  if (( E2E_EXIT_RC != 0 )); then
    k -n "$NS" get "$HR" -o jsonpath='{range .items[*]}{.metadata.name}{": "}{range .status.conditions[*]}{.type}={.status}/{.reason} {.message}{"; "}{end}{"\n"}{end}' || true
    mkdir -p "$E2E_CACHE/diagnostics/flux-data-safety"
    engine_diagnostics "$E2E_CACHE/diagnostics/flux-data-safety" || true
  fi
  if [[ "$SCOPE" == kserve* ]]; then k -n "$P1" delete inferenceservices.serving.kserve.io keelson-e2e-kept --ignore-not-found --wait=false >/dev/null 2>&1 || true; fi
  rm -rf "$W"
}
on_exit on_failure

# track, uid, present, gone, uids, wait_until, no_object, all_ready and access_objects
# shellcheck source=tests/e2e/lib/flux_track.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib/flux_track.sh"
BASE=()   # the values files of the scope, after the installed values
# upgrade [helm args...]: helm upgrade with the installed values, then wait until every object of the release is Ready
upgrade() {
  helm upgrade --install "$RELEASE" "$CHART" -n "$NS" -f "$W/installed.yaml" "${BASE[@]}" "$@" >/dev/null || fail "helm upgrade failed ($*)"
  all_ready "$SETTLE"
}
SETTLE=1200
# profiles_values <file> <profile>...: a values file with the named test profiles
profiles_values() {
  local f="$1" p; shift
  echo "profiles:" >"$f"
  for p in "$@"; do
    case "$p" in
      p1) printf '  - {name: %s, owner: user@example.com, contributors: [bob@example.com, alice@example.com]}\n' "$P1" ;;
      p1-no-bob) printf '  - {name: %s, owner: user@example.com, contributors: [alice@example.com]}\n' "$P1" ;;
      p2) printf '  - {name: %s, owner: owner@example.com, contributors: [carol@example.com], groups: [{name: keelson-e2e-team}]}\n' "$P2" ;;
      p3) printf '  - {name: %s, owner: solo@example.com}\n' "$P3" ;;
    esac
  done >>"$f"
}
# uninstall <label>: helm uninstall, then wait until every Keelson Kustomization and HelmRelease is gone
uninstall() {
  helm uninstall "$RELEASE" -n "$NS" >/dev/null || fail "helm uninstall failed"
  wait_until 300 "the Keelson Flux objects are gone" no_object "$KS,$HR" "${KEELSON[@]}"
  log "$1: the Keelson Kustomizations and HelmReleases are gone"
}

[[ "$E2E_ENGINE" == flux ]] || fail "this check needs E2E_ENGINE=flux"
[[ "$NS" == flux-system ]] || fail "the suspend commands of ADR 0012 name flux-system; the release is in $NS"
helm get values "$RELEASE" -n "$NS" -o yaml >"$W/installed.yaml" || fail "could not read the values of release $RELEASE"
# An earlier check may still be deleting its test namespaces (groups.sh). Start from a cluster at rest.
no_terminating() { local p; p="$(k get namespaces -o jsonpath='{.items[*].status.phase}')" && [[ "$p" != *Terminating* ]]; }
wait_until 600 "no namespace is being deleted" no_terminating
all_ready "$SETTLE"
if [[ "$SCOPE" == profiles:* || "$SCOPE" == tls:* ]]; then   # the component releases read the chart under test from the e2e registry, through Flux
  k -n "$NS" get ocirepositories.source.toolkit.fluxcd.io "${KEELSON[@]}" \
    -o custom-columns='OCIREPOSITORY:.metadata.name,URL:.spec.url,READY:.status.conditions[?(@.type=="Ready")].status,MESSAGE:.status.conditions[?(@.type=="Ready")].message' \
    | tee "$W/sources" | grep -q ' True ' || { cat "$W/sources"; fail "no Keelson OCIRepository is Ready"; }
  cat "$W/sources"
fi

if [[ "$SCOPE" == profiles:* ]]; then
  log "0. Two profiles with access entries, and a PVC of a user in each namespace"
  profiles_values "$W/base.yaml" p1 p2
  BASE=(-f "$W/base.yaml")
  upgrade
  for n in "$P1" "$P2"; do
    printf 'apiVersion: v1\nkind: PersistentVolumeClaim\nmetadata: {name: keelson-e2e-user-data, namespace: %s}\nspec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Mi}}}\n' "$n" \
      | k apply -f - >/dev/null || fail "could not create a PVC in $n"
  done
fi
track "at the start"

if [[ "$SCOPE" != tls:* ]]; then
  log "1. Disable pipelines: its Kustomization goes, its objects stay. Enable it: it adopts them"
  entries() { k -n "$NS" get "$KS" pipelines -o jsonpath='{.status.inventory.entries[*].id}' | wc -w; }
  before="$(entries)"
  (( before > 0 )) || fail "the pipelines Kustomization has an empty inventory: the step would prove nothing"
  upgrade --set modules.pipelines.enabled=false
  no_object "$KS" pipelines || fail "Kustomization pipelines is still there"
  track "after pipelines was disabled ($before objects in its inventory)"
  upgrade
  [[ "$(entries)" == "$before" ]] || fail "pipelines has $(entries) inventory entries after it came back, $before before"
  track "after pipelines was enabled again"

  log "2. Delete Kustomization dashboard by hand: nothing else is deleted"
  k -n "$NS" delete "$KS" dashboard --timeout=180s >/dev/null || fail "could not delete Kustomization dashboard"
  track "after Kustomization dashboard was deleted"
  upgrade
  track "after helm upgrade brought dashboard back"
fi

if [[ "$SCOPE" == knative:* ]]; then
  log "K. Disable knative-serving: its CRDs, namespace and Deployments stay, and a Knative Service too. Enable it: it adopts them"
  KSVC=services.serving.knative.dev FIXTURE=knative-helm-routing   # the fixture name in the upstream script
  # knative.sh deleted its fixture without waiting. Upstream's script makes it again: it keeps the fixture
  # when its last check (403 without a JWT) fails, and with KNATIVE_HELM_KEEP_FIXTURE when it passes.
  k -n "$P1" wait --for=delete "$KSVC/$FIXTURE" --timeout=60s >/dev/null || fail "the Knative Service of knative.sh is still there"
  # At exit, so after the check of step 8: the cluster keeps no test object.
  # shellcheck disable=SC2016  # expanded at exit, on purpose
  on_exit 'k -n "$P1" delete "$KSVC/$FIXTURE" "$AP/$FIXTURE" --ignore-not-found --timeout=60s'
  KNATIVE_HELM_KEEP_FIXTURE=true bash "$(upstream_dir)/tests/knative_serving_helm_smoke_test.sh" "$P1" \
    || echo "  upstream's script failed: expected without the JWT check. The next line checks what this step needs"
  k -n "$P1" wait --for=condition=Ready "$KSVC/$FIXTURE" --timeout=30s >/dev/null || fail "Knative Service $FIXTURE is not Ready before the step"
  ksvc="$(uid "$KSVC" "$P1" "$FIXTURE")"
  [[ -n "$ksvc" ]] || fail "Knative Service $FIXTURE is not there before the step"
  same_ksvc() { [[ "$(uid "$KSVC" "$P1" "$FIXTURE")" == "$ksvc" ]] || fail "Knative Service $FIXTURE was lost or replaced $1"; }
  knative_ids() { k -n "$NS" get "$KS" knative-serving -o jsonpath='{range .status.inventory.entries[*]}{.id}{"\n"}{end}' | sort; }
  knative_ids >"$W/knative" || fail "could not read the inventory of knative-serving"
  for kind in apiextensions.k8s.io_CustomResourceDefinition apps_Deployment _Namespace; do
    grep -q "_$kind\$" "$W/knative" || fail "the inventory of knative-serving has no $kind: the step would prove nothing"
    log "  $(grep -c "_$kind\$" "$W/knative") $kind in the inventory"
  done
  track "before knative-serving was disabled"
  upgrade --set modules.knative-serving.enabled=false
  no_object "$KS" knative-serving || fail "Kustomization knative-serving is still there"
  track "after knative-serving was disabled ($(wc -l <"$W/knative") objects in its inventory)"
  same_ksvc "after knative-serving was disabled"
  upgrade
  knative_ids | diff "$W/knative" - || fail "the inventory of knative-serving differs after it came back"
  track "after knative-serving was enabled again"
  k -n "$P1" wait --for=condition=Ready "$KSVC/$FIXTURE" --timeout=120s >/dev/null || fail "Knative Service $FIXTURE is not Ready after the step"
  same_ksvc "after knative-serving was enabled again"
fi

if [[ "$SCOPE" == kserve* ]]; then
  controller_report() {  # kustomize-controller builds 7.7 MB of YAML for kserve (#435). The peak is the cgroup value of its pod on the Kind node.
    read -r kc_uid kc_node kc_restarts kc_last <<<"$(k -n "$NS" get pods -l app=kustomize-controller \
      -o jsonpath='{range .items[*]}{.metadata.uid} {.spec.nodeName} {.status.containerStatuses[0].restartCount} {.status.containerStatuses[0].lastState.terminated.reason}{"\n"}{end}')"
    [[ "$kc_restarts" == 0 && -z "$kc_last" ]] || fail "STOP (#435): want one kustomize-controller pod with 0 restarts, got '$kc_restarts' restarts (last end: ${kc_last:-none}); do not raise its limits, report it"
    peak="$(docker exec "$kc_node" sh -c "cat \$(find /sys/fs/cgroup -type d \\( -name '*pod${kc_uid//-/_}*' -o -name '*pod$kc_uid*' \\) | head -n 1)/memory.peak" 2>/dev/null || true)"
    if [[ "$peak" =~ ^[0-9]+$ ]]; then peak="$(( peak / 1048576 )) MiB"; else peak="not measured"; fi
    log "  kustomize-controller: 0 restarts, no OOM kill, peak memory of its pod, file cache included: $peak"
  }

  log "S. Disable kserve and kserve-ui: the CRDs, the namespace, the workloads and an InferenceService stay. Enable them: adopted"
  ISVC=inferenceservices.serving.kserve.io KEPT=keelson-e2e-kept
  printf 'apiVersion: serving.kserve.io/v1beta1\nkind: InferenceService\nmetadata: {name: %s, namespace: %s}\nspec: {predictor: {sklearn: {storageUri: "gs://kfserving-examples/models/sklearn/1.0/model"}}}\n' "$KEPT" "$P1" \
    | k apply -f - >/dev/null || fail "could not create InferenceService $KEPT"
  isvc="$(uid "$ISVC" "$P1" "$KEPT")"
  [[ -n "$isvc" ]] || fail "InferenceService $KEPT is not there before the step"
  same_isvc() { [[ "$(k -n "$P1" get "$ISVC" "$KEPT" -o jsonpath='{.metadata.uid} {.metadata.deletionTimestamp}')" == "$isvc " ]] || fail "InferenceService $KEPT was lost, replaced or is being deleted $1"; }
  kserve_ids() { for n in kserve kserve-ui; do k -n "$NS" get "$KS" "$n" -o jsonpath='{range .status.inventory.entries[*]}{.id}{"\n"}{end}' || return 1; done | sort; }
  kserve_ids >"$W/kserve" || fail "could not read the inventories of kserve and kserve-ui"
  for kind in apiextensions.k8s.io_CustomResourceDefinition apps_Deployment _Namespace serving.kserve.io_ClusterServingRuntime; do
    grep -q "_$kind\$" "$W/kserve" || fail "the inventory of kserve has no $kind: the step would prove nothing"
    log "  $(grep -c "_$kind\$" "$W/kserve") $kind in the inventory"
  done
  track "before kserve was disabled"
  upgrade --set modules.kserve.enabled=false --set modules.kserve-ui.enabled=false
  for n in kserve kserve-ui; do no_object "$KS" "$n" || fail "Kustomization $n is still there"; done
  track "after kserve and kserve-ui were disabled ($(wc -l <"$W/kserve") objects in their inventories)"
  same_isvc "after kserve was disabled"
  upgrade
  kserve_ids | diff "$W/kserve" - || fail "the inventories of kserve and kserve-ui differ after they came back"
  track "after kserve and kserve-ui were enabled again"
  same_isvc "after kserve was enabled again"
fi

if [[ "$SCOPE" == tls:* ]]; then
  # tls.issuer changes this generated ConfigMap, so its name gets another hash.
  renamed="ConfigMap oauth2-proxy/oauth2-proxy-parameters-"
  log "T1. Turn TLS off: release keelson-tls is uninstalled, the Certificate and its Secret stay"
  cert="$(uid certificates.cert-manager.io istio-system keelson-tls)" secret="$(uid secrets istio-system keelson-tls)"
  [[ -n "$cert" && -n "$secret" ]] || fail "Certificate or Secret keelson-tls is not there before the step"
  no_object secrets -l owner=helm,name=keelson-tls && fail "release keelson-tls has no Helm record in $NS: the step would prove nothing"
  upgrade --set tls.issuer=none
  no_object "$HR" keelson-tls || fail "HelmRelease keelson-tls is still there"
  no_object secrets -l owner=helm,name=keelson-tls || fail "HelmRelease keelson-tls is gone, but its Helm record is not: no uninstall ran"
  track "after TLS was turned off" "$renamed"
  [[ "$(uid secrets istio-system keelson-tls)" == "$secret" ]] || fail "Secret istio-system/keelson-tls was lost or replaced"
  log "T2. Turn TLS on again: the release adopts the Certificate"
  upgrade
  track "after TLS was turned on again" "$renamed"
fi

if [[ "$SCOPE" == profiles:* ]]; then
  log "3. Remove a contributor: the binding is gone once the access release is Ready"
  alice="$(uid "$RB" "$P1" "$ALICE")"
  present "$RB" "$P1" "$BOB"; present "$AP" "$P1" "$BOB"; [[ -n "$alice" ]] || fail "$ALICE is not there before the step"
  profiles_values "$W/v.yaml" p1-no-bob p2
  upgrade -f "$W/v.yaml"
  gone "$RB" "$P1" "$BOB"; gone "$AP" "$P1" "$BOB"
  [[ "$(uid "$RB" "$P1" "$ALICE")" == "$alice" ]] || fail "the binding of the contributor who stays was lost or replaced"
  track "after a contributor was removed"

  log "4. Remove a profile from values: the Profile and its namespace stay, its access objects go"
  access_objects "$W/p2-access" "$P2"
  [[ "$(grep -vc ' -$' "$W/p2-access")" == 5 ]] || fail "want 5 access objects in $P2 before the step (2 for the contributor, 3 for the group)"
  profiles_values "$W/v.yaml" p1-no-bob
  upgrade -f "$W/v.yaml"
  while read -r r n name _; do gone "$r" "$n" "$name"; done <"$W/p2-access"
  [[ "$(uid "$RB" "$P1" "$ALICE")" == "$alice" ]] || fail "the binding in the profile that stays was lost or replaced"
  track "after profile $P2 left values"

  log "5. Delete the HelmReleases by hand: Profiles and namespaces stay, bindings go. helm upgrade brings both back"
  k -n "$NS" delete "$HR" keelson-profiles --timeout=180s >/dev/null || fail "could not delete HelmRelease keelson-profiles"
  no_object secrets -l owner=helm,name=keelson-profiles || fail "HelmRelease keelson-profiles is gone, but its Helm record is not: no uninstall ran"
  track "after HelmRelease keelson-profiles was deleted"
  k -n "$NS" delete "$HR" keelson-profiles-access --timeout=180s >/dev/null || fail "could not delete HelmRelease keelson-profiles-access"
  gone "$RB" "$P1" "$ALICE"; gone "$AP" "$P1" "$ALICE"
  track "after HelmRelease keelson-profiles-access was deleted"
  upgrade -f "$W/v.yaml"
  present "$RB" "$P1" "$ALICE"; present "$AP" "$P1" "$ALICE"
  track "after helm upgrade brought both releases back"

  log "6. An owner-only profile as the only profile: the access release has nothing to apply and is Ready"
  profiles_values "$W/v.yaml" p3
  upgrade -f "$W/v.yaml"
  access_objects "$W/none"
  [[ ! -s "$W/none" ]] || fail "the access release still has objects: the empty case was not tested"
  present profiles.kubeflow.org "" "$P3"
  wait_until 300 "namespace $P3" k get namespace "$P3"
  gone "$RB" "$P1" "$ALICE"
  track "after an owner-only profile became the only profile"

  log "9. No Helm release record in a profile namespace (it runs here: after step 8 there is no release left)"
  records="$(k get secrets -A -l owner=helm -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name --no-headers)"
  grep -q "^$NS  *sh.helm.release.v1.keelson-profiles-access\." <<<"$records" || fail "no record of keelson-profiles-access in $NS: the check would prove nothing"
  for n in $(k get profiles.kubeflow.org -o jsonpath='{.items[*].metadata.name}'); do
    ! grep -q "^$n " <<<"$records" || fail "a Helm release record is in profile namespace $n"
  done
  log "  $(grep -c "^$NS " <<<"$records") records in $NS, none in a profile namespace"

  log "7. Suspend with the commands of ADR 0012, then helm uninstall: access stays too"
  upgrade
  access_objects "$W/access"
  [[ "$(grep -vc ' -$' "$W/access")" == 9 ]] || fail "want 9 access objects before the uninstall (4 in $P1, 5 in $P2)"
  track "before the suspended uninstall"
  # The fenced sh block of point 3, as text. A docs change that breaks the commands fails here.
  section="$(awk '/^### 3\./ {s=1} /^### 4\./ {s=0} s' "$E2E_ROOT/docs/adr/0012-flux-engine.md")"
  [[ "$(grep -c '^```sh$' <<<"$section")" == 1 ]] || fail "docs/adr/0012-flux-engine.md point 3 must have exactly one sh block, the suspend commands"
  block="$(awk '/^```sh$/ {f=1; next} /^```$/ {f=0} f' <<<"$section")"
  grep -q '"suspend":true' <<<"$block" || fail "the sh block of ADR 0012 point 3 does not suspend anything"
  printf '%s\n' "$block"
  out="$(bash -euo pipefail -c "$block")" || fail "the suspend block of ADR 0012 failed as written: fix the ADR and the docs first"
  printf '%s\n' "$out"
  [[ "$(awk '$2 == "true"' <<<"$out" | wc -l)" == "$(k -n "$NS" get "$HR" "${KEELSON[@]}" -o name | wc -l)" ]] \
    || fail "not every Keelson HelmRelease shows true"
  grep -q '^keelson-profiles-access  *true$' <<<"$out" || fail "keelson-profiles-access does not show true"
  uninstall "7"
  track "after the suspended uninstall"
  diff "$W/access" <(uids "$W/access") || fail "an access object was lost or replaced by the suspended uninstall"
fi

log "8. Reinstall, then helm uninstall without a suspend: everything stays but access"
upgrade
track "after the reinstall"
if [[ "$SCOPE" == profiles:* ]]; then
  diff "$W/access" <(uids "$W/access") || fail "an access object was lost or replaced by the reinstall"
fi
if [[ "$SCOPE" == tls:* ]]; then secret="$(uid secrets istio-system keelson-tls)"; fi
uninstall "8"
track "after the uninstall"
if [[ "$SCOPE" == knative:* ]]; then
  same_ksvc "by the uninstall"
  restarts="$(k -n "$NS" get pods -l app=kustomize-controller -o jsonpath='{.items[*].status.containerStatuses[*].restartCount}')"
  [[ "$restarts" == 0 ]] || fail "want one kustomize-controller container with 0 restarts at the end, got '$restarts'"
  log "  kustomize-controller has 0 restarts"
fi
if [[ "$SCOPE" == kserve* ]]; then same_isvc "by the uninstall"; controller_report; fi
if [[ "$SCOPE" == profiles:* ]]; then
  while read -r r n name _; do gone "$r" "$n" "$name"; done <"$W/access"
  log "  the $(grep -c . "$W/access") access objects are gone"
fi
if [[ "$SCOPE" == tls:* ]]; then
  [[ -n "$secret" && "$(uid secrets istio-system keelson-tls)" == "$secret" ]] || fail "Secret istio-system/keelson-tls was lost or replaced by the uninstall"
fi
log "data safety ($SCOPE): OK"
