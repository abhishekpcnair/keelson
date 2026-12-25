#!/usr/bin/env bash
# scopes: knative:helm@flux
# Flux check (#434, ADR 0012 point 5): spec.ignore leaves the `rules` of the two Knative webhook
# configurations alone, and the Knative webhook can still write them.
#   1. Three forced reconciles of knative-serving change neither object: the resourceVersion and the
#      managedFields entries for `rules` stay the same. The kustomize-controller log shows no write.
#   2. A real apply: break Flux's owner label on each object and reconcile. The label is back, and a
#      watch, open since step 1, saw the runtime `rules` in every event. Upstream ships other rules that
#      are not empty, and Knative repairs an overwrite within seconds, so only the watch can see one.
#   3. Print who owns `rules`. Empty it by hand: Knative fills it with the same rules again.
#      After this step the Knative webhook controller is the only owner of `rules`: Flux owns it no more.
#   4. kustomize-controller has 0 restarts.
# Every exit puts the label and the rules back, because 90-data-safety.sh runs after this check.
# A "STOP" failure is a stop condition of #434: report it, do not work around it.
set -euo pipefail
# shellcheck source=tests/e2e/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

NS="$(engine_namespace)"
KS=knative-serving
OBJECTS=(mutatingwebhookconfiguration/webhook.serving.knative.dev
         validatingwebhookconfiguration/validation.webhook.serving.knative.dev)
OWNER=kustomize.toolkit.fluxcd.io/name   # Flux sets this label on every object it applies
tmp="$(mktemp -d)"
stop() { fail "STOP (#434, ADR 0012 point 5): $*"; }
rules() { kubectl get "$1" -o jsonpath='{.webhooks[0].rules}'; }
same_rules() { [[ "$(rules "$1")" == "$(cat "$tmp/${1%%/*}.rules")" ]]; }   # as saved in step 1
has_rules() { local r; r="$(rules "$1")" && [[ -n "$r" && "$r" != "[]" ]]; }
label() { kubectl get "$1" -o jsonpath="{.metadata.labels['${OWNER//./\\.}']}"; }
set_rules() { kubectl patch "$1" --type=json --field-manager=keelson-e2e -p "[{\"op\":\"add\",\"path\":\"/webhooks/0/rules\",\"value\":$2}]" >/dev/null; }
set_label() { kubectl label "$1" "$OWNER=$2" --overwrite --field-manager=keelson-e2e >/dev/null; }
wait_for() {   # wait_for <seconds> <command...>
  local end=$(( SECONDS + $1 )); shift
  until "$@" >/dev/null 2>&1; do (( SECONDS < end )) || return 1; sleep 2; done
}
# rules_state <object>: its resourceVersion, then each managedFields entry that has `rules`, one per line
rules_state() {
  kubectl get "$1" --show-managed-fields -o json | py -c 'import json, sys
def has(d): return isinstance(d, dict) and ("f:rules" in d or any(has(v) for v in d.values()))
meta = json.load(sys.stdin)["metadata"]
print("resourceVersion", meta["resourceVersion"])
for m in meta.get("managedFields") or []:
    if has(m.get("fieldsV1")):
        print(m["manager"], m["operation"], m.get("time"), json.dumps(m["fieldsV1"], sort_keys=True))'
}
wrote() {   # wrote <object> <since>: true when the kustomize-controller log has an apply of <object> since then
  local out
  out="$(kubectl -n "$NS" logs deployment/kustomize-controller --since-time="$2")" || fail "could not read the kustomize-controller log"
  grep -qiE "\"${1%%/*}/${1#*/}\": ?\"configured\"" <<<"$out"
}
# other_rules <watch file> <rules file>: how many watch events do not have exactly the saved rules
other_rules() {
  sed 's|^[A-Z]* ||' "$1" | grep -cvxF -- "$(cat "$2")" || true
}
events() { [[ "$(wc -l <"$1")" -ge "$2" ]]; }   # events <watch file> <count>: true when it has that many
cleanup() {
  local o
  # shellcheck disable=SC2046  # one argument per PID
  kill $(jobs -p) 2>/dev/null || true
  for o in "${OBJECTS[@]}"; do
    [[ -s "$tmp/${o%%/*}.rules" ]] || continue   # not read yet, so not changed
    same_rules "$o" || set_rules "$o" "$(cat "$tmp/${o%%/*}.rules")" || true
    [[ "$(label "$o")" == "$KS" ]] || set_label "$o" "$KS" || true
  done
  rm -rf "$tmp"
}
on_exit cleanup

log "1/4 Three forced reconciles of $KS leave both webhooks alone"
engine_ready "$KS" 300 || fail "$KS is not Ready before the check"
for o in "${OBJECTS[@]}"; do
  has_rules "$o" || stop "$o has no rules after the install"
  [[ "$(label "$o")" == "$KS" ]] || fail "$o does not have the label $OWNER=$KS"
  rules "$o" >"$tmp/${o%%/*}.rules"
  rules_state "$o" >"$tmp/${o%%/*}.before"
  # One line per watch event. It returns when the watch has printed the object as it is now.
  kubectl get "$o" --watch --output-watch-events -o jsonpath='{.type} {.object.webhooks[0].rules}{"\n"}' >"$tmp/${o%%/*}.watch" 2>/dev/null &
  wait_for 30 test -s "$tmp/${o%%/*}.watch" || fail "the watch on $o did not start"
done
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
for round in 1 2 3; do
  engine_sync "$KS" 300 || fail "round $round: forced reconcile of $KS failed"
  for o in "${OBJECTS[@]}"; do
    rules_state "$o" | diff "$tmp/${o%%/*}.before" - || stop "forced reconcile $round of 3 changed $o (diff above)"
  done
done
for o in "${OBJECTS[@]}"; do ! wrote "$o" "$since" || stop "the kustomize-controller log shows a write to $o"; done
log "resourceVersion and managedFields for rules are the same after 3 forced reconciles, and the log shows no write"

log "2/4 A real apply keeps the rules"
for o in "${OBJECTS[@]}"; do set_label "$o" keelson-e2e-broken; done
engine_sync "$KS" 300 || fail "reconcile of $KS failed after its label was changed"
for o in "${OBJECTS[@]}"; do
  [[ "$(label "$o")" == "$KS" ]] || fail "$o was not applied again: its label $OWNER is not $KS"
  wrote "$o" "$since" || fail "the log does not show the apply of $o: the log check of step 1 proves nothing"
  # ADDED, the broken label, the label that Flux put back
  wait_for 30 events "$tmp/${o%%/*}.watch" 3 || fail "the watch on $o saw $(wc -l <"$tmp/${o%%/*}.watch") event(s), want at least 3"
done
(( $(jobs -pr | wc -l) == ${#OBJECTS[@]} )) || fail "a watch ended early"
# shellcheck disable=SC2046  # one argument per PID
kill $(jobs -p) 2>/dev/null || true
for o in "${OBJECTS[@]}"; do
  bad="$(other_rules "$tmp/${o%%/*}.watch" "$tmp/${o%%/*}.rules")"
  (( bad == 0 )) || stop "$o did not have its runtime rules in $bad of $(wc -l <"$tmp/${o%%/*}.watch") watch events"
  same_rules "$o" || stop "the rules of $o changed on a real apply"
  log "$o: $(wc -l <"$tmp/${o%%/*}.watch") watch event(s), the runtime rules were there in each"
done

log "3/4 Knative can still write the rules"
for o in "${OBJECTS[@]}"; do
  echo "  $o rules: $(rules_state "$o" | awk 'NR > 1 {print $1 " (" $2 ")"}' | paste -sd, -)"
  set_rules "$o" '[]'
  wait_for 180 has_rules "$o" || stop "Knative did not write the rules of $o again in 180s"
  same_rules "$o" || stop "Knative wrote other rules to $o than before"
  echo "  $o rules after Knative wrote them: $(rules_state "$o" | awk 'NR > 1 {print $1 " (" $2 ")"}' | paste -sd, -)"
done
engine_sync "$KS" 300 || fail "$KS is not Ready at the end"

log "4/4 kustomize-controller has not restarted"
restarts="$(kubectl -n "$NS" get pods -l app=kustomize-controller -o jsonpath='{.items[*].status.containerStatuses[*].restartCount}')"
[[ "$restarts" == 0 ]] || fail "want one kustomize-controller container with 0 restarts, got '$restarts'"
log "Flux ignore check for Knative: OK"
