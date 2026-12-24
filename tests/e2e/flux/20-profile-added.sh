#!/usr/bin/env bash
# scopes: profiles:helm@flux
# A profile added to a running install settles (#395, ADR 0012 point 6). One `helm upgrade` adds a second
# profile with a contributor and a group, and removes the contributor of the first profile.
# The access release must really retry: on a fast cluster the new namespace is there before its first
# try, and the check would pass without one. So keelson-profiles is suspended first. The access release
# then fails, because the namespace cannot appear. After the resume both releases must be Ready within
# 5 minutes, the new access objects must exist and the removed binding must be gone.
# It prints how many times the access release failed, and the time from the resume to Ready.
# Usage: E2E_ENGINE=flux tests/e2e/flux/20-profile-added.sh  (after `make e2e MODULES=profiles`)
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

NS="$(engine_namespace)"
HR=helmreleases.helm.toolkit.fluxcd.io
P1=kubeflow-user-example-com P2=keelson-e2e-added
BOB="user-bob-example-com-clusterrole-edit"
RB=rolebindings.rbac.authorization.k8s.io AP=authorizationpolicies.security.istio.io
LIMIT=300
W="$(mktemp -d)"
k() { kubectl --request-timeout=60s "$@"; }
state() { engine_status "$1" 2>/dev/null | awk '{print $3, $5}'; }   # "<ready|progress|failed> <Ready status>/<reason>"
conditions() { k -n "$NS" get "$HR" -o jsonpath='{range .items[*]}{.metadata.name}{": "}{range .status.conditions[*]}{.type}={.status}/{.reason} {.message}{"; "}{end}{"\n"}{end}' || true; }
on_failure() {  # registered with on_exit: the issue's stop condition asks for the conditions and the helm-controller log
  if (( E2E_EXIT_RC != 0 )); then
    conditions
    mkdir -p "$E2E_CACHE/diagnostics/flux-profile-added"
    engine_diagnostics "$E2E_CACHE/diagnostics/flux-profile-added" keelson-profiles keelson-profiles-access || true
  fi
  rm -rf "$W"
}
on_exit on_failure
# there <resource> <namespace or ""> <name>: yes or no; it fails on an API error, so an error is never read as "gone"
there() {
  local out
  out="$(k get "$1" ${2:+-n "$2"} "$3" --ignore-not-found -o name)" || fail "could not read $1 ${2:+$2/}$3"
  if [[ -n "$out" ]]; then echo yes; else echo no; fi
}
want() { [[ "$2" == "$3" ]] || fail "$1: got '$2', want '$3'"; }   # want <what> <got> <want>
# failures: failed installs and upgrades of the access release since this check started, from helm-controller's events
failures() {
  k -n "$NS" get events --field-selector involvedObject.kind=HelmRelease,involvedObject.name=keelson-profiles-access -o json \
    | py -c 'import json, sys
print(sum(e.get("count") or (e.get("series") or {}).get("count") or 1 for e in json.load(sys.stdin)["items"]
          if e["reason"] in ("InstallFailed", "UpgradeFailed") and (e.get("lastTimestamp") or e.get("eventTime") or "") >= sys.argv[1]))' "$SINCE"
}

[[ "$E2E_ENGINE" == flux ]] || fail "this check needs E2E_ENGINE=flux"
SINCE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
helm get values keelson -n "$NS" -o yaml >"$W/installed.yaml" || fail "could not read the values of release keelson"
for r in keelson-profiles keelson-profiles-access; do engine_ready "$r" 300 || fail "$r is not Ready before the check"; done
want "the contributor's RoleBinding before the change" "$(there "$RB" "$P1" "$BOB")" yes
want "bob may create pods in $P1 before the change" "$(kubectl auth can-i create pods -n "$P1" --as bob@example.com 2>/dev/null || true)" yes
want "Profile $P2 before the change" "$(there profiles.kubeflow.org "" "$P2")" no
want "namespace $P2 before the change" "$(there namespaces "" "$P2")" no

log "1/3 Suspend keelson-profiles, then one helm upgrade: add $P2 (a contributor, a group), remove bob from $P1"
k -n "$NS" patch "$HR" keelson-profiles --type merge -p '{"spec":{"suspend":true}}' >/dev/null
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'kubectl -n "$NS" patch "$HR" keelson-profiles --type merge -p "{\"spec\":{\"suspend\":false}}" >/dev/null 2>&1'   # never leave it suspended
cat >"$W/change.yaml" <<EOF
profiles:
  - {name: $P1, owner: user@example.com}
  - {name: $P2, owner: owner@example.com, contributors: [carol@example.com], groups: [{name: keelson-e2e-team}]}
EOF
helm upgrade keelson "$E2E_ROOT/charts/keelson" -n "$NS" -f "$W/installed.yaml" -f "$W/change.yaml" >/dev/null || fail "helm upgrade failed"

log "2/3 The access release must fail while the namespace $P2 cannot appear"
end=$(( SECONDS + 180 ))
until [[ "$(state keelson-profiles-access)" == "failed False/"*Failed ]]; do
  [[ "$(state keelson-profiles-access)" != ready* ]] || fail "the access release is Ready although the namespace $P2 cannot exist"
  (( SECONDS < end )) || { conditions; fail "the access release did not fail in 180s: the retry is not tested"; }
  sleep 5
done
conditions
failed_before="$(failures)"
(( failed_before >= 1 )) || fail "helm-controller reported no failed upgrade of the access release"
want "Profile $P2 while keelson-profiles is suspended" "$(there profiles.kubeflow.org "" "$P2")" no
# ADR 0012 point 6, the known limit: a removal in the same change waits for the namespace.
log "  failed $failed_before time(s) so far; the removed contributor's binding is still there: $(there "$RB" "$P1" "$BOB")"

log "3/3 Resume keelson-profiles: both releases must be Ready within ${LIMIT}s"
k -n "$NS" patch "$HR" keelson-profiles --type merge -p '{"spec":{"suspend":false}}' >/dev/null
t0=$SECONDS
engine_ready keelson-profiles "$LIMIT" || fail "keelson-profiles is not Ready ${LIMIT}s after the resume"
engine_ready keelson-profiles-access "$(( LIMIT - (SECONDS - t0) ))" || fail "keelson-profiles-access is not Ready ${LIMIT}s after the resume"
settled=$(( SECONDS - t0 ))
want "namespace $P2" "$(there namespaces "" "$P2")" yes
manifest="$(helm get manifest keelson-profiles-access -n "$NS")" || fail "could not read the manifest of keelson-profiles-access"
py -c 'import sys, yaml
for d in yaml.safe_load_all(sys.stdin):
    if d:
        group, _, version = d["apiVersion"].rpartition("/")
        print(d["kind"] + "." + version + "." + group, d["metadata"]["namespace"], d["metadata"]["name"])' <<<"$manifest" >"$W/access" \
  || fail "could not parse the manifest of keelson-profiles-access"
cat "$W/access"
# 2 for the contributor (RoleBinding, AuthorizationPolicy), 3 for the group (RoleBinding, AuthorizationPolicy, RequestAuthentication)
want "the access objects of the release, per kind" "$(cut -d. -f1 "$W/access" | sort | uniq -c | awk '{printf "%s:%s ", $1, $2}')" \
  "2:AuthorizationPolicy 1:RequestAuthentication 2:RoleBinding "
want "the access objects outside $P2" "$(grep -vc " $P2 " "$W/access" || true)" 0
while read -r r n name; do want "$r $n/$name" "$(there "$r" "$n" "$name")" yes; done <"$W/access"
want "carol may create pods in $P2" "$(kubectl auth can-i create pods -n "$P2" --as carol@example.com 2>/dev/null || true)" yes
want "the removed contributor's RoleBinding" "$(there "$RB" "$P1" "$BOB")" no
want "the removed contributor's AuthorizationPolicy" "$(there "$AP" "$P1" "$BOB")" no
want "bob may create pods in $P1" "$(kubectl auth can-i create pods -n "$P1" --as bob@example.com 2>/dev/null || true)" no
log "profile added: OK. keelson-profiles-access failed $(failures) time(s) ($failed_before before the resume); both releases Ready ${settled}s after the resume"
