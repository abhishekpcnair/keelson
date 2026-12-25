#!/usr/bin/env bash
# scopes: private:helm@flux
# The logins of the two Flux sources (#445, ADR 0012 point 2). run.sh (MODULES=private) made both Secrets,
# showed that the registry answers 401 without a login, and installed Keelson with the Secrets named.
#   Registry: the OCIRepository is Ready, so Flux used the Secret. With a wrong password it fails, and the
#     profile releases still reconcile from the chart that Flux has.
#   Git: upstream's repository is public, so a Ready GitRepository does not prove that the login is needed.
#     This proves two things only: Flux reads the Secret that Keelson names, and a wrong one fails the source.
# It puts the right Secrets back. At the end it looks for both passwords in its own output and in the diagnostics.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
# shellcheck source=tests/e2e/lib/private_sources.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib/private_sources.sh"

OCI=ocirepositories.source.toolkit.fluxcd.io GIT=gitrepositories.source.toolkit.fluxcd.io
ns="$(engine_namespace)"
k() { kubectl --request-timeout=20s -n "$ns" "$@"; }
field() { k get "$1" "$2" -o jsonpath="$3"; }   # field <kind> <name> <jsonpath>
ready() { field "$1" "$2" "{.status.conditions[?(@.type==\"Ready\")].$3}"; }   # ready <kind> <name> <status|reason|message>

# reconcile <kind> <name> <True|False>: ask for a reconcile, then wait until it was handled and Ready has this status.
reconcile() {
  local deadline=$(( SECONDS + 240 )) request
  request="$(date -u +%FT%TZ)-$RANDOM"
  k annotate "$1" "$2" "reconcile.fluxcd.io/requestedAt=$request" --overwrite --field-manager=keelson-e2e >/dev/null
  until [[ "$(field "$1" "$2" '{.status.lastHandledReconcileAt}' || true)" == "$request" && "$(ready "$1" "$2" status || true)" == "$3" ]]; do
    (( SECONDS < deadline )) || fail "$2: Ready is not $3 after 240s, but $(ready "$1" "$2" status): $(ready "$1" "$2" message)"
    sleep 5
  done
  log "$2: Ready=$3, $(ready "$1" "$2" reason): $(ready "$1" "$2" message)"
}

# named_source <kind> <secret>: the name of the one Keelson source of this kind. It must be Ready and name the Secret.
named_source() {
  local name got
  name="$(k get "$1" -l app.kubernetes.io/part-of=keelson -o jsonpath='{.items[*].metadata.name}')"
  [[ -n "$name" && "$name" != *" "* ]] || fail "want one Keelson $1, got '$name'"
  got="$(field "$1" "$name" '{.spec.secretRef.name}')"
  [[ "$got" == "$2" ]] || fail "$name: spec.secretRef.name is '$got', want '$2'"
  [[ "$(ready "$1" "$name" status)" == True ]] || fail "$name is not Ready: $(ready "$1" "$name" message)"
  echo "$name"
}

# refused <kind> <name> <secret>: with a wrong password in the Secret, the source fails with a login error and keeps its artifact.
refused() {
  local before after msg
  before="$(field "$1" "$2" '{.status.artifact.revision}')"
  GIT_PASSWORD="$WRONG" REG_PASSWORD="$WRONG" private_secrets "$3" | private_apply
  reconcile "$1" "$2" False
  msg="$(ready "$1" "$2" message)"
  grep -qiE 'unauthori[sz]ed|authenticat|invalid (username|credentials)' <<<"$msg" || fail "$2 failed, but not with a login error: $msg"
  after="$(field "$1" "$2" '{.status.artifact.revision}')"
  [[ -n "$before" && "$after" == "$before" ]] || fail "$2: the artifact changed from '$before' to '$after'"
  log "$2 still has its artifact $after"
}

checks() {
  local oci git release not_ready
  oci="$(named_source "$OCI" "$E2E_REG_SECRET")"
  git="$(named_source "$GIT" "$E2E_GIT_SECRET")"
  log "Both sources are Ready and name their Secret: $oci has $(field "$OCI" "$oci" '{.status.artifact.revision}'), $git has $(field "$GIT" "$git" '{.status.artifact.revision}')"

  log "Registry: a wrong password"
  refused "$OCI" "$oci" "$E2E_REG_SECRET"
  for release in keelson-profiles keelson-profiles-access; do
    engine_ready "$release" 0 || fail "$release is not Ready after its chart source failed"
    engine_sync "$release" 300 || fail "$release can't reconcile while its chart source fails"   # forces a Helm upgrade
    log "$release ran a forced upgrade from the chart that Flux has, and is Ready"
  done
  private_apply <"$tmp/good.json"
  reconcile "$OCI" "$oci" True

  log "Git: a wrong password"
  refused "$GIT" "$git" "$E2E_GIT_SECRET"
  engine_sync kubeflow-namespace 300 || fail "kubeflow-namespace can't reconcile while its source fails"
  log "kubeflow-namespace reconciled from the manifests that Flux has, and is Ready"
  private_apply <"$tmp/good.json"
  reconcile "$GIT" "$git" True

  not_ready="$(engine_status | awk '$3 != "ready"')"
  [[ -z "$not_ready" ]] || fail "not Ready at the end: $not_ready"
  log "Both sources and every Keelson object are Ready with the right Secrets"
}

tmp="$(mktemp -d)"   # 0700
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
WRONG="wrong-$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
k get secret "$E2E_GIT_SECRET" "$E2E_REG_SECRET" -o json | py -c 'import json, sys
print(json.dumps({"apiVersion": "v1", "kind": "List", "items": [
    {"apiVersion": "v1", "kind": "Secret", "type": s["type"], "data": s["data"],
     "metadata": {k: s["metadata"][k] for k in ("name", "namespace")}} for s in json.load(sys.stdin)["items"]]}))' >"$tmp/good.json" \
  || fail "could not read the two Secrets that run.sh made"
private_patterns <"$tmp/good.json" >"$tmp/patterns" || fail "could not make the scan patterns"
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'private_apply <"$tmp/good.json"'   # also after a failure in the middle

# Everything goes to $tmp first. The job uploads $E2E_CACHE/diagnostics, also when it is cancelled.
diag="$tmp/diagnostics" upload="$E2E_CACHE/diagnostics/private-sources"
mkdir "$diag"
set +e   # not `|| rc=$?`: that would turn set -e off inside checks
( set -e; checks ) >"$diag/output.log" 2>&1
rc=$?
set -e
engine_diagnostics "$diag" >/dev/null 2>&1 || true
k get events --sort-by=.lastTimestamp >"$diag/events.txt" 2>&1 || true
# Scan first, print afterwards: a password never reaches the job log.
private_publish "$tmp/patterns" "$diag" "$upload" || fail "a password is in the output or the diagnostics, or the scan did not run. Both are deleted"
cat "$upload/output.log"
(( rc == 0 )) || fail "private sources: a check failed (above)"
log "private sources: OK"
