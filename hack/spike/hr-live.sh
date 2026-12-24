#!/usr/bin/env bash
# SPIKE (#369), never merged: live tests of ADR 0012 points 3, 4 and 6. Usage: hr-live.sh keep|split|single|uninstall
# Installs only the modules `dashboard` needs, then one scenario. Every expectation prints ok or WRONG; any WRONG makes
# the run red. Controls are expectations too: they say what must happen without the design's measure.
set -euo pipefail
SCEN="$1"
# shellcheck source=tests/e2e/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../tests/e2e/lib.sh"
# shellcheck source=tests/e2e/lib/root-app.sh
source "$E2E_ROOT/tests/e2e/lib/root-app.sh"
SPIKE="$E2E_ROOT/hack/spike"; FNS=flux-system; CHART="$E2E_ROOT/charts/keelson"
SCENARIO="$E2E_ROOT/tests/golden/profiles/values.yaml"; OUT="$E2E_CACHE/hr"; DIAG="$E2E_CACHE/diagnostics"
KSN=kustomizations.kustomize.toolkit.fluxcd.io; HRN=helmreleases.helm.toolkit.fluxcd.io
export PATH="$E2E_ROOT/.cache/flux/bin:$PATH"
rm -rf "$OUT"; mkdir -p "$OUT" "$DIAG"
[[ -x "$E2E_VENV/bin/python" ]] || python3 -m venv "$E2E_VENV"
"$E2E_VENV/bin/pip" install -q --disable-pip-version-check -r "$E2E_ROOT/tests/e2e/requirements.txt"
kd() { kubectl --request-timeout=20s "$@"; }
kubectl get crd applications.argoproj.io >/dev/null 2>&1 && fail "this cluster has Argo CD"

WRONG=0
expect() {   # expect <what> <want> <got>
  if [[ "$2" == "$3" ]]; then log "ok    $1: $3"; else log "WRONG $1: want '$2', got '$3'"; WRONG=$((WRONG + 1)); fi
}
hrs() { kd -n $FNS get "$HRN" -o json | py "$SPIKE/flux_checks.py" releases | sed 's/^/      /'; }
hr() { kd -n $FNS get "$HRN" "$1" -o jsonpath="{.status.conditions[?(@.type==\"Ready\")].$2}" 2>/dev/null || true; }
# uid <type> <name> [namespace]: the UID, "gone", "terminating" or "error".
uid() {
  local o; o="$(kd get "$1" "$2" ${3:+-n "$3"} --ignore-not-found -o jsonpath='{.metadata.uid} {.metadata.deletionTimestamp}')" \
    || { echo error; return; }   # never read an API error as "gone"
  [[ -n "${o% }" ]] || { echo gone; return; }
  [[ "$o" == *" " ]] && echo "${o% }" || echo terminating
}
state() { [[ "$(uid "$@")" =~ ^(gone|terminating|error)$ ]] && uid "$@" || echo present; }
wait_state() {   # wait_state <gone|present> <seconds> <type> <name> [ns]: prints the last state
  local want="$1" end=$((SECONDS + $2)); shift 2
  while [[ "$(state "$@")" != "$want" ]] && (( SECONDS < end )); do sleep 2; done; state "$@"
}
# wait_ready <seconds> <release...>: True, once every release is Ready for its current generation.
wait_ready() {
  local end=$((SECONDS + $1)) n ok; shift
  while :; do
    ok=1
    for n in "$@"; do
      [[ "$(kd -n $FNS get "$HRN" "$n" -o json | py -c '
import json, sys
h = json.load(sys.stdin); s = h.get("status", {})
c = next((c for c in s.get("conditions", []) if c["type"] == "Ready"), {})
print(c.get("status") == "True" and c.get("observedGeneration") == h["metadata"]["generation"])')" == True ]] || ok=0
    done
    (( ok )) && { echo True; return; }
    (( SECONDS < end )) || { echo False; return; }
    sleep 2
  done
}
failures() {   # failures <release> <since>: failed installs and upgrades, from helm-controller's events
  kd -n $FNS get events --field-selector "involvedObject.kind=HelmRelease,involvedObject.name=$1" -o json | py -c '
import json, sys
n = sum(e.get("count") or (e.get("series") or {}).get("count") or 1 for e in json.load(sys.stdin)["items"]
        if e["reason"] in ("InstallFailed", "UpgradeFailed") and (e.get("lastTimestamp") or e["eventTime"] or "") >= sys.argv[1])
print(n)' "$2"
}
releases() { py "$SPIKE/hr_gen.py" releases "oci://$E2E_REG_REPO/keelson" "$E2E_CHART_VERSION" "$@"; }
rb() { echo "user-${1//[@.]/-}-clusterrole-edit"; }
del_hr() { kubectl -n $FNS delete "$HRN" "$@" --timeout=300s; }
pvc() {   # a user's PVC in a profile namespace, not made by Helm
  kubectl -n "$1" apply -f - >/dev/null <<Y
{apiVersion: v1, kind: PersistentVolumeClaim, metadata: {name: user-data}, spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Mi}}}}
Y
}

diagnostics() {
  if [[ -n "${E2E_REG_PF:-}" ]]; then kill "$E2E_REG_PF" 2>/dev/null || true; fi
  (( E2E_EXIT_RC != 0 )) || return 0
  echo "::group::diagnostics"; kd -n $FNS get "$KSN" 2>&1 || true; hrs || true
  kd -n $FNS logs deploy/helm-controller --tail=60 2>&1 | cut -c1-900 || true
  kd get events -A --field-selector type=Warning --sort-by=.lastTimestamp 2>&1 | tail -n 40 || true
  kd get profiles.kubeflow.org,ns 2>&1 || true; echo "::endgroup::"
  kd get events -A --sort-by=.lastTimestamp >"$DIAG/events.txt" 2>&1 || true
}
on_exit diagnostics

ARGOCD_NS=$FNS; e2e_registry_push
py "$SPIKE/argo2flux.py" --values "$SCENARIO" --upstream "$(upstream_dir)" --out "$OUT" --insecure --artifact-url oci://unused --artifact-tag x >/dev/null
py "$SPIKE/hr_gen.py" modules "$OUT" >"$OUT/modules.yaml"
log "Modules: $(grep -c '^kind: Kustomization' "$OUT/modules.yaml")"
wait_modules() {
  local t0=$SECONDS
  kubectl -n $FNS wait "$KSN" --all --for=condition=Ready --timeout=900s >/dev/null || fail "modules not Ready"
  log "Modules Ready after $((SECONDS - t0))s"
}
now() { date -u +%FT%TZ; }
A='{"name":"team-a","owner":"a@example.com","contributors":["bob@example.com","carol@example.com"]}'
A_MINUS='{"name":"team-a","owner":"a@example.com","contributors":["carol@example.com"]}'
B='{"name":"team-b","owner":"b@example.com","contributors":["dave@example.com"],"groups":[{"name":"data-science","role":"edit"}]}'

case "$SCEN" in
keep)
  kubectl apply -f "$OUT/modules.yaml" >/dev/null; wait_modules
  log "=== 1. keep on HelmRelease deletion"
  releases split keelson-profiles "[$A]" | kubectl apply -f - >/dev/null
  releases nokeep control "[{\"name\":\"team-control\",\"owner\":\"c@example.com\"}]" | kubectl apply -f - >/dev/null
  expect "both designs Ready" True "$(wait_ready 300 keelson-profiles keelson-profiles-access control control-access)"; hrs
  for ns in team-a team-control; do expect "namespace $ns" present "$(wait_state present 120 ns $ns)"; pvc $ns; done
  # The kept PVC that a release owns (MLflow's case), with a tiny chart.
  mkdir -p "$OUT/probe/templates"; printf 'apiVersion: v2\nname: probe\nversion: 0.1.0\n' >"$OUT/probe/Chart.yaml"
  cat >"$OUT/probe/templates/all.yaml" <<'Y'
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: "{{ .Release.Name }}-data", namespace: "{{ .Release.Namespace }}"}
spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Mi}}}
---
apiVersion: v1
kind: ConfigMap
metadata: {name: "{{ .Release.Name }}-config", namespace: "{{ .Release.Namespace }}"}
Y
  helm package "$OUT/probe" -d "$OUT" >/dev/null
  kubectl -n e2e-registry port-forward svc/registry "$E2E_REG_PORT:5000" >/dev/null 2>&1 & E2E_REG_PF=$!
  for _ in $(seq 30); do curl -fs -o /dev/null "http://localhost:$E2E_REG_PORT/v2/" && break; sleep 1; done
  helm push "$OUT/probe-0.1.0.tgz" "oci://localhost:$E2E_REG_PORT/charts" --plain-http >/dev/null || fail "probe push"
  py "$SPIKE/hr_gen.py" probe "oci://$E2E_REG_REPO/probe" 0.1.0 | py -c '
import sys, yaml
docs = list(yaml.safe_load_all(sys.stdin))
for d in docs:   # a PVC with no consumer never binds here, and that is not what this tests
    if d["kind"] == "HelmRelease":
        d["spec"]["install"]["disableWait"] = True
print(yaml.safe_dump_all(docs))' | kubectl apply -f - >/dev/null
  expect "probe releases Ready" True "$(wait_ready 120 probe-keep probe-control)"
  before="$(uid profiles.kubeflow.org team-a) $(uid ns team-a) $(uid pvc user-data team-a) $(uid pvc probe-keep-data default)"; log "UIDs before: $before"
  binding="$(uid rolebinding "$(rb bob@example.com)" team-a)"
  del_hr keelson-profiles control control-access probe-keep probe-control
  expect "control: Profile without the patch" gone "$(wait_state gone 120 profiles.kubeflow.org team-control)"
  expect "control: its namespace, and the PVC in it" gone "$(wait_state gone 180 ns team-control)"
  expect "control: release-owned PVC without the patch" gone "$(wait_state gone 60 pvc probe-control-data default)"
  expect "probe-keep: ConfigMap, a kind not kept" gone "$(wait_state gone 60 configmap probe-keep-config default)"
  sleep 20
  expect "kept: Profile, namespace, user PVC, release-owned PVC keep their UIDs" "$before" \
    "$(uid profiles.kubeflow.org team-a) $(uid ns team-a) $(uid pvc user-data team-a) $(uid pvc probe-keep-data default)"
  expect "access release untouched: binding UID" "$binding" "$(uid rolebinding "$(rb bob@example.com)" team-a)"

  log "=== 4. suspend, delete, everything stays; without suspend, bindings go"
  releases split keelson-profiles "[$A]" | kubectl apply -f - >/dev/null
  expect "keelson-profiles recreated and Ready" True "$(wait_ready 300 keelson-profiles keelson-profiles-access)"; hrs
  expect "it adopted the kept objects" "$before" "$(uid profiles.kubeflow.org team-a) $(uid ns team-a) $(uid pvc user-data team-a) $(uid pvc probe-keep-data default)"
  acc() { for k in rolebinding authorizationpolicies.security.istio.io; do for u in bob@example.com carol@example.com; do uid $k "$(rb $u)" team-a; done; done | tr '\n' ' '; }
  abefore="$(acc)"
  bash "$SPIKE/adr-suspend-block.sh"
  del_hr keelson-profiles keelson-profiles-access; sleep 30
  expect "suspended: data stays" "$before" "$(uid profiles.kubeflow.org team-a) $(uid ns team-a) $(uid pvc user-data team-a) $(uid pvc probe-keep-data default)"
  expect "suspended: 4 access objects stay" "$abefore" "$(acc)"
  releases split keelson-profiles "[$A]" | kubectl apply -f - >/dev/null
  expect "recreated and Ready" True "$(wait_ready 300 keelson-profiles keelson-profiles-access)"
  del_hr keelson-profiles keelson-profiles-access; sleep 30
  expect "not suspended: data stays" "$before" "$(uid profiles.kubeflow.org team-a) $(uid ns team-a) $(uid pvc user-data team-a) $(uid pvc probe-keep-data default)"
  expect "not suspended: 4 access objects go" "gone gone gone gone " "$(acc)"

  log "=== 3. owner-only profile: an access release with an empty manifest"
  solo='{"name":"team-solo","owner":"s@example.com"}'
  releases split keelson-profiles "[$solo]" | kubectl apply -f - >/dev/null; t0=$SECONDS
  expect "owner-only, fresh: both Ready" True "$(wait_ready 180 keelson-profiles keelson-profiles-access)"; log "after $((SECONDS - t0))s"; hrs
  m="$(helm -n $FNS get manifest keelson-profiles-access 2>&1)" || true
  expect "the access manifest has no object" 0 "$(grep -c '^kind:' <<<"$m" || true)"
  expect "Profile team-solo" present "$(state profiles.kubeflow.org team-solo)"
  expect "namespace team-solo" present "$(wait_state present 60 ns team-solo)"
  solo2='{"name":"team-solo","owner":"s@example.com","contributors":["bob@example.com"]}'
  releases split keelson-profiles "[$solo2]" | kubectl apply -f - >/dev/null
  expect "first contributor added: Ready" True "$(wait_ready 180 keelson-profiles keelson-profiles-access)"
  expect "control: the same release does create objects" present "$(state rolebinding "$(rb bob@example.com)" team-solo)"
  releases split keelson-profiles "[$solo]" | kubectl apply -f - >/dev/null
  expect "last contributor removed (upgrade to empty): Ready" True "$(wait_ready 180 keelson-profiles keelson-profiles-access)"; hrs
  expect "its binding" gone "$(state rolebinding "$(rb bob@example.com)" team-solo)"
  ;;

split|single)
  log "=== 2. mode $SCEN, 2a: releases applied together with the modules"
  t0=$SECONDS
  { cat "$OUT/modules.yaml"; echo ---; releases "$SCEN" keelson-profiles "[$A]"; } | kubectl apply -f - >/dev/null
  rels=(keelson-profiles); [[ "$SCEN" == single ]] || rels+=(keelson-profiles-access)
  expect "fresh install settles" True "$(wait_ready 900 "${rels[@]}")"; log "releases Ready $((SECONDS - t0))s after the first apply"; hrs
  for r in "${rels[@]}"; do log "$r failed tries during the install: $(failures "$r" 0)"; done
  for u in bob@example.com carol@example.com; do expect "binding of $u" present "$(state rolebinding "$(rb $u)" team-a)"; done
  wait_modules
  puid="$(uid profiles.kubeflow.org team-a) $(uid ns team-a)"

  log "=== 2b. one change: add team-b (contributor and group), remove bob from team-a"
  since="$(now)"; t0=$SECONDS
  releases "$SCEN" keelson-profiles "[$A_MINUS,$B]" | kubectl apply -f - >/dev/null
  if [[ "$SCEN" == split ]]; then
    expect "both releases Ready" True "$(wait_ready 420 "${rels[@]}")"; log "settled after $((SECONDS - t0))s"; hrs
    for r in "${rels[@]}"; do log "$r failed tries: $(failures "$r" "$since")"; done
    expect "Profile team-b" present "$(state profiles.kubeflow.org team-b)"
    expect "contributor binding in team-b" present "$(state rolebinding "$(rb dave@example.com)" team-b)"
    expect "contributor policy in team-b" present "$(state authorizationpolicies.security.istio.io "$(rb dave@example.com)" team-b)"
    expect "group binding in team-b" 1 "$(kubectl -n team-b get rolebinding -o json | py -c 'import json,sys;print(sum(any(s["kind"]=="Group" and s["name"]=="data-science" for s in b.get("subjects") or []) for b in json.load(sys.stdin)["items"]))')"
    expect "group RequestAuthentication" present "$(state requestauthentications.security.istio.io keelson-groups team-b)"
    expect "group AuthorizationPolicy" present "$(state authorizationpolicies.security.istio.io keelson-groups team-b)"
    expect "dave may create pods in team-b" yes "$(kubectl auth can-i create pods -n team-b --as dave@example.com 2>/dev/null || true)"
    expect "bob's binding in team-a" gone "$(state rolebinding "$(rb bob@example.com)" team-a)"
    expect "bob's policy in team-a" gone "$(state authorizationpolicies.security.istio.io "$(rb bob@example.com)" team-a)"
    expect "bob may create pods in team-a" no "$(kubectl auth can-i create pods -n team-a --as bob@example.com 2>/dev/null || true)"
    expect "carol's binding stays" present "$(state rolebinding "$(rb carol@example.com)" team-a)"
    expect "team-a not replaced" "$puid" "$(uid profiles.kubeflow.org team-a) $(uid ns team-a)"
    log "=== the ADR's known limit: a namespace that never appears holds back removals elsewhere"
    kubectl -n $FNS patch "$HRN" keelson-profiles --type merge -p '{"spec":{"suspend":true}}' >/dev/null   # so team-c's namespace is not made
    NOC='{"name":"team-a","owner":"a@example.com"}'; C='{"name":"team-c","owner":"c@example.com","contributors":["erin@example.com"]}'
    releases split keelson-profiles "[$NOC,$B,$C]" | py -c 'import sys,yaml;print(yaml.safe_dump_all(d for d in yaml.safe_load_all(sys.stdin) if d["metadata"]["name"]=="keelson-profiles-access"))' | kubectl apply -f - >/dev/null
    expect "access release while team-c has no namespace" False "$(wait_ready 100 keelson-profiles-access)"; hrs
    expect "carol, removed in the same change, still has access" present "$(state rolebinding "$(rb carol@example.com)" team-a)"
    releases split keelson-profiles "[$NOC,$B,$C]" | kubectl apply -f - >/dev/null
    kubectl -n $FNS patch "$HRN" keelson-profiles --type merge -p '{"spec":{"suspend":false}}' >/dev/null; t0=$SECONDS
    expect "once the namespace can appear" True "$(wait_ready 300 "${rels[@]}")"; log "settled after $((SECONDS - t0))s"
    expect "carol's binding" gone "$(state rolebinding "$(rb carol@example.com)" team-a)"
  else
    for i in $(seq 7); do sleep 60; log "[$((SECONDS - t0))s] Profile team-b: $(state profiles.kubeflow.org team-b), bob's binding: $(state rolebinding "$(rb bob@example.com)" team-a)"; hrs; done
    log "failed tries: $(failures keelson-profiles "$since")"
    expect "control: single release is stuck after 7 minutes" False "$(wait_ready 1 keelson-profiles)"
    expect "control: Profile team-b was never made" gone "$(state profiles.kubeflow.org team-b)"
    expect "control: the removed contributor still has access" yes "$(kubectl auth can-i create pods -n team-a --as bob@example.com 2>/dev/null || true)"
    log "=== the same values with two releases, on the same cluster"
    releases split keelson-profiles "[$A_MINUS,$B]" | kubectl apply -f - >/dev/null; t0=$SECONDS
    expect "split settles where single was stuck" True "$(wait_ready 420 keelson-profiles keelson-profiles-access)"; log "after $((SECONDS - t0))s"; hrs
    expect "bob's binding" gone "$(state rolebinding "$(rb bob@example.com)" team-a)"
    for x in "$(rb carol@example.com) team-a" "$(rb dave@example.com) team-b"; do read -r n ns <<<"$x"; expect "binding $n in $ns" present "$(state rolebinding "$n" "$ns")"; done
  fi
  ;;

uninstall)
  log "=== 5. a parent chart that holds the Flux objects: helm install, then helm uninstall"
  mkdir -p "$OUT/parent/templates" "$OUT/parent/files"; printf 'apiVersion: v2\nname: keelson\nversion: 0.0.1\n' >"$OUT/parent/Chart.yaml"
  { cat "$OUT/modules.yaml"; echo ---; releases split keelson-profiles "[$A]"; } >"$OUT/parent/files/all.yaml"
  echo '{{ .Files.Get "files/all.yaml" }}' >"$OUT/parent/templates/all.yaml"
  t0=$SECONDS; helm upgrade --install keelson "$OUT/parent" -n $FNS >/dev/null
  expect "fresh install settles" True "$(wait_ready 900 keelson-profiles keelson-profiles-access)"; log "after $((SECONDS - t0))s"
  wait_modules; expect "namespace team-a" present "$(wait_state present 60 ns team-a)"; pvc team-a; sleep 10
  snap() {   # every object a user would miss, with its UID
    kubectl get deploy,sts,ds,pvc,svc,crd,ns,mutatingwebhookconfigurations,validatingwebhookconfigurations,clusterroles,profiles.kubeflow.org,certificates.cert-manager.io -A -o json \
      | py -c 'import json,sys
for o in json.load(sys.stdin)["items"]:
    m=o["metadata"]; print(o["kind"], m.get("namespace","-"), m["name"], m["uid"], "terminating" if m.get("deletionTimestamp") else "")' | sort; }
  access() { kubectl -n team-a get rolebindings,authorizationpolicies.security.istio.io -l keelson.io/module=keelson-profiles -o json | py -c 'import json,sys;[print(o["kind"],o["metadata"]["name"],o["metadata"]["uid"]) for o in json.load(sys.stdin)["items"]]' | sort; }
  snap >"$OUT/s0"; access >"$OUT/a0"; log "recorded $(wc -l <"$OUT/s0") objects and $(wc -l <"$OUT/a0") access objects"
  expect "access objects before" 4 "$(wc -l <"$OUT/a0")"
  expect "Helm release Secrets in team-a" 0 "$(kubectl -n team-a get secret --field-selector type=helm.sh/release.v1 -o name | wc -l)"
  log "the ADR's suspend block, as text:"; bash "$SPIKE/adr-suspend-block.sh"
  gone_all() { for _ in $(seq 60); do [[ -n "$(kd -n $FNS get "$KSN","$HRN",gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io -o name 2>&1)" ]] || { echo gone; return; }; sleep 5; done; kd -n $FNS get "$KSN","$HRN" -o name | tr '\n' ' '; }
  helm uninstall keelson -n $FNS --timeout 5m; expect "Flux objects after helm uninstall" gone "$(gone_all)"; sleep 30
  snap >"$OUT/s1"; access >"$OUT/a1"
  expect "suspended: objects lost or replaced" 0 "$(comm -23 "$OUT/s0" "$OUT/s1" | tee /dev/stderr | wc -l)"
  expect "suspended: access objects unchanged" "$(cat "$OUT/a0")" "$(cat "$OUT/a1")"
  log "reinstall, then uninstall without a suspend"
  t0=$SECONDS; helm upgrade --install keelson "$OUT/parent" -n $FNS >/dev/null
  expect "reinstall settles" True "$(wait_ready 600 keelson-profiles keelson-profiles-access)"; wait_modules; log "after $((SECONDS - t0))s"; hrs
  snap >"$OUT/s2"; expect "reinstall: objects lost or replaced" 0 "$(comm -23 "$OUT/s0" "$OUT/s2" | tee /dev/stderr | wc -l)"
  helm uninstall keelson -n $FNS --timeout 5m; expect "Flux objects after helm uninstall" gone "$(gone_all)"; sleep 30
  snap >"$OUT/s3"; expect "not suspended: objects lost or replaced" 0 "$(comm -23 "$OUT/s0" "$OUT/s3" | tee /dev/stderr | wc -l)"
  expect "not suspended: access objects left" 0 "$(access | wc -l)"
  ;;
*) fail "unknown scenario $SCEN" ;;
esac
log "scenario $SCEN: $WRONG wrong, in ${SECONDS}s"
(( WRONG == 0 )) || fail "$WRONG expectation(s) did not hold"
