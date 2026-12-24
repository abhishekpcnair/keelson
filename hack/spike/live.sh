# shellcheck shell=bash
# SPIKE (#369): live questions, sourced by e2e.sh. Each line that answers one starts with "OBSERVED".
# These record what Flux does, good or bad; they do not decide the run's result.
observed() { log "OBSERVED $*"; }
ks_ready() { kd -n $FNS get "$KSN" "$1" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}{" "}{.status.conditions[?(@.type=="Ready")].reason}{": "}{.status.conditions[?(@.type=="Ready")].message}' 2>&1 | tr '\n' ' ' | cut -c1-500; }
# reconcile_now <name...>: request a reconcile and wait (420s) until each one really applied and is Ready again.
# lastHandledReconcileAt alone is no proof: the controller also sets it when it only found a dependency not ready.
reconcile_now() {
  local at n; sleep 1; at="$(date -u +%FT%TZ)"; RECONCILED_AT="$at"
  for n in "$@"; do kubectl -n $FNS annotate "$KSN" "$n" "reconcile.fluxcd.io/requestedAt=$at" --overwrite --field-manager=keelson-e2e >/dev/null; done
  for n in "$@"; do
    for _ in $(seq 210); do
      [[ "$(changed_since "$n" "$at")" != "NO APPLY SEEN" && "$(ks_ready "$n")" == True* ]] && continue 2; sleep 2
    done
    log "reconcile_now: $n did not finish in 420s: $(ks_ready "$n")"
  done
}
# changed_since <name> <time>: what the controller changed, from its log.
changed_since() { py "$SPIKE/flux_checks.py" changed "$CLOG" "$1" "$2"; }
runtime_fields() {   # the fields other controllers own, as one hash per object
  { kubectl get clusterrole kubeflow-admin kubeflow-edit kubeflow-view kubeflow-istio-admin poddefaults-webhook-kubeflow-poddefaults-admin \
      poddefaults-webhook-kubeflow-poddefaults-edit kubeflow-pipelines-edit kubeflow-pipelines-view kubeflow-workspaces-admin \
      kubeflow-workspaces-edit kubeflow-workspaces-view -o json
    kubectl get mutatingwebhookconfiguration poddefaults-webhook-mutating-webhook-configuration -o json
    kubectl get validatingwebhookconfiguration istio-validator-istio-system -o json; } | py "$SPIKE/flux_checks.py" fields
}

live_ignore_rules() {
  local before after i n mods=(istio kubeflow-roles kubeflow-istio-resources dashboard pipelines workspaces)
  before="$(runtime_fields)"; log "runtime-owned fields:"; sed 's/^/  /' <<<"$before"
  for i in 1 2 3 4 5; do
    reconcile_now "${mods[@]}"
    for n in "${mods[@]}"; do log "  round $i $n changed: $(changed_since "$n" "$RECONCILED_AT")"; done
  done
  after="$(runtime_fields)"
  [[ "$before" == "$after" ]] && observed "(c) 5 reconciles: the ignored fields did not move" || { observed "(c) 5 reconciles: ignored fields MOVED"; diff <(echo "$before") <(echo "$after") || true; }
  # A real apply of the same objects: break Flux's owner label first, so the controller must write them.
  kubectl label clusterrole kubeflow-admin kubeflow-edit kubeflow-view kustomize.toolkit.fluxcd.io/name=x --overwrite >/dev/null
  kubectl label mutatingwebhookconfiguration poddefaults-webhook-mutating-webhook-configuration kustomize.toolkit.fluxcd.io/name=x --overwrite >/dev/null
  kubectl label validatingwebhookconfiguration istio-validator-istio-system kustomize.toolkit.fluxcd.io/name=x --overwrite >/dev/null
  reconcile_now istio kubeflow-roles dashboard
  for n in istio kubeflow-roles dashboard; do log "  forced apply, $n changed: $(changed_since "$n" "$RECONCILED_AT")"; done
  after="$(runtime_fields)"
  [[ "$before" == "$after" ]] && observed "(c) forced apply: the ignored fields survived" || { observed "(c) forced apply: ignored fields MOVED"; diff <(echo "$before") <(echo "$after") || true; }
  # Control: the same modules without spec.ignore. Is the rule needed at all? (root is suspended, so it does not put it back)
  for n in istio kubeflow-roles dashboard; do kubectl -n $FNS patch "$KSN" $n --type json -p '[{"op":"remove","path":"/spec/ignore"}]' >/dev/null; done
  for i in 1 2 3; do
    reconcile_now istio kubeflow-roles dashboard
    log "  fields right after round $i:"; runtime_fields | grep -E '^(kubeflow-(admin|edit|view)|poddef|istio-val)' | sed 's/^/    /'
    for n in istio kubeflow-roles dashboard; do observed "(c) control without spec.ignore, round $i, $n changed: $(changed_since "$n" "$RECONCILED_AT")"; done
    sleep 5
  done
  log "runtime-owned fields after the control:"; runtime_fields | sed 's/^/  /'
}

live_one_unit() {   # Profile and its RoleBinding in one Kustomization
  local i t0=$SECONDS
  kubectl apply -f "$OUT/live-one-unit.yaml" >/dev/null
  for i in $(seq 36); do sleep 5; [[ "$(ks_ready one-unit)" != True* ]] || break; done
  observed "(d) Profile + RoleBinding in one Kustomization after $(( SECONDS - t0 ))s: $(ks_ready one-unit)"
  observed "(d) Profile spike-one-unit exists: $(kubectl get profiles.kubeflow.org spike-one-unit -o name 2>&1 | head -1)"
  kubectl -n $FNS delete "$KSN" one-unit --timeout=120s >/dev/null 2>&1 || true
}

# survivors <name>: count the inventory of a Kustomization per kind, before and after deleting it.
delete_and_count() {
  local name="$1" policy="$2" inv="$OUT/inventory-$1.json"
  kubectl -n $FNS patch "$KSN" "$name" --type merge -p "{\"spec\":{\"deletionPolicy\":\"$policy\"}}" >/dev/null
  reconcile_now "$name"
  kubectl -n $FNS get "$KSN" "$name" -o json >"$inv"
  kubectl -n $FNS delete "$KSN" "$name" --timeout=300s >/dev/null 2>&1 || log "delete of $name timed out"
  sleep 45
  py - "$inv" "$name" "$policy" <<'PY'
import collections, json, subprocess, sys
inv, res = json.load(open(sys.argv[1]))["status"]["inventory"]["entries"], collections.defaultdict(lambda: [0, 0])
for e in inv:
    ns, name, group, kind = e["id"].split("_")
    name = name.replace("__", ":")
    r = subprocess.run(["kubectl", "get", f"{kind}.{e['v']}.{group}" if group else kind, name] + (["-n", ns] if ns else []) + ["-o", "json"],
                       capture_output=True, text=True)
    res[kind][0] += 1
    res[kind][1] += r.returncode == 0 and not json.loads(r.stdout)["metadata"].get("deletionTimestamp")
print(f"==> OBSERVED (e) delete {sys.argv[2]} with deletionPolicy {sys.argv[3]}: {sum(v[1] for v in res.values())} of {len(inv)} objects survive")
for k, (n, left) in sorted(res.items()):
    print(f"      {k}: {left}/{n}")
PY
}

live_hr() {   # (d)/(f): where the three HelmReleases of live-hr.yaml ended
  kd -n $FNS get helmreleases.helm.toolkit.fluxcd.io -o json | py "$SPIKE/flux_checks.py" releases | sed 's/^/==> OBSERVED (f) at the end: /'
  observed "(d) Profile hr-rb: $(kubectl get profiles.kubeflow.org hr-rb -o name 2>&1 | head -1); its RoleBinding: $(kubectl -n hr-rb get rolebinding user-bob-example-com-clusterrole-edit -o name 2>&1 | head -1)"
}
