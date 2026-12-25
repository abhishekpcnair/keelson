#!/usr/bin/env bash
# The ArgoCD side of the engine interface (#383). Sourced by lib/engine.sh; don't run it.
# This file and the scripts in lib/argocd_only.txt are the only ones that read ArgoCD Applications.
# Needs: log, fail, py, E2E_ROOT. engine_install and engine_expected also need RELEASE, CHART,
# SCENARIO and E2E_INSTALL from run.sh, and root_app_install from lib/root-app.sh.
_ARGO_KEELSON=(-l app.kubernetes.io/part-of=keelson)
_argo_apps() { kubectl --request-timeout=20s -n "$(engine_namespace)" get applications.argoproj.io "$@"; }

# engine_namespace [values file...]: the namespace of the Keelson release and its Applications.
# With files: argocd.namespace, the last file that sets it wins (run.sh exports the answer as
# E2E_ENGINE_NS). Without: E2E_ENGINE_NS, else ARGOCD_NS (scripts not yet ported set it), else argocd.
# shellcheck disable=SC2120  # run.sh passes the files
engine_namespace() {
  if (( $# == 0 )); then printf '%s\n' "${E2E_ENGINE_NS:-${ARGOCD_NS:-argocd}}"; return 0; fi
  py -c 'import sys, yaml
ns = None
for f in sys.argv[1:]:
    ns = ((yaml.safe_load(open(f)) or {}).get("argocd") or {}).get("namespace", ns)
print(ns)' "$@"
}

engine_preflight() {
  local ns; ns="$(engine_namespace)"
  kubectl -n "$ns" get deployment argocd-server >/dev/null 2>&1 \
    || fail "ArgoCD not found (no argocd-server in namespace '$ns'); run 'make kind-up' (#3)"
}

# engine_install [helm args...]: install the chart under test the E2E_INSTALL way.
engine_install() {
  [[ "$E2E_INSTALL" != helmrelease ]] || fail "E2E_INSTALL=helmrelease needs E2E_ENGINE=flux; with argocd use helm or root-app"
  if [[ "$E2E_INSTALL" == root-app ]]; then root_app_install; return; fi
  helm upgrade --install "$RELEASE" "$CHART" -n "$(engine_namespace)" -f "$SCENARIO" "$@" >/dev/null
}

# engine_expected [helm args...]: how many objects engine_status must list once all are there.
engine_expected() {
  if [[ "$E2E_INSTALL" == root-app ]]; then
    helm template "$RELEASE" "$CHART" -n "$(engine_namespace)" -f "$SCENARIO" "$@" | grep -c '^kind: Application$' || true
  else
    helm get manifest "$RELEASE" -n "$(engine_namespace)" | grep -c '^kind: Application$' || true
  fi
}

# engine_status [name]: one line per Keelson Application, or only <name>: "name module state
# revision detail", sorted by name. state: ready (Synced and Healthy), failed (Degraded, or the last
# operation failed) or progress. detail: <sync>/<health>. module and revision are "-" when unknown.
# Fails when the API server does not answer or <name> does not exist.
engine_status() {
  local json
  if (( $# )); then json="$(_argo_apps "$1" -o json)" || return 1
  else json="$(_argo_apps "${_ARGO_KEELSON[@]}" -o json)" || return 1; fi
  py -c 'import json, sys
doc = json.load(sys.stdin)
for a in sorted(doc["items"] if "items" in doc else [doc], key=lambda a: a["metadata"]["name"]):
    st = a.get("status") or {}
    sync, health = st.get("sync") or {}, (st.get("health") or {}).get("status", "Unknown")
    detail = sync.get("status", "Unknown") + "/" + health
    state = "progress"
    if detail == "Synced/Healthy":
        state = "ready"
    elif health == "Degraded" or (st.get("operationState") or {}).get("phase") in ("Failed", "Error"):
        state = "failed"
    print(a["metadata"]["name"], (a["metadata"].get("labels") or {}).get("keelson.io/module", "-"), state,
          sync.get("revision") or ",".join(sync.get("revisions") or []) or "-", detail)' <<<"$json"
}

# engine_ready <name> <seconds>: wait until <name> is ready.
engine_ready() {
  local deadline=$((SECONDS + $2)) line
  while :; do
    line="$(engine_status "$1" 2>/dev/null)" || line=""
    if [[ "$line" == "$1 "*" ready "* ]]; then return 0; fi
    (( SECONDS < deadline )) || { echo "engine_ready $1: not ready after $2s: ${line:-not found}" >&2; return 1; }
    sleep 5
  done
}

# engine_sync <name> <seconds>: force a sync of <name> at its target revision, with its own
# syncOptions as `argocd app sync` does (without ServerSideApply=true, two Spark CRDs are too big to
# apply), and return when this request has finished: 0 for Succeeded, 1 for Failed, Error or no result in time. An operation left
# by someone else does not count: the user and a new start time must match.
engine_sync() {
  local name="$1" deadline=$((SECONDS + $2)) user=keelson-e2e before json request who started phase
  local op='.status.operationState'
  while [[ "$(_argo_apps "$name" -o "jsonpath={$op.phase}")" == Running ]]; do
    (( SECONDS < deadline )) || { echo "engine_sync $name: an earlier operation was still running after $2s" >&2; return 1; }
    sleep 5
  done
  before="$(_argo_apps "$name" -o "jsonpath={$op.startedAt}")" || return 1
  json="$(_argo_apps "$name" -o json)" || return 1
  request="$(py -c 'import json, sys
spec = json.load(sys.stdin)["spec"]
print(json.dumps({"operation": {"initiatedBy": {"username": sys.argv[1]}, "sync": {
    "revision": spec["source"]["targetRevision"],
    "syncOptions": (spec.get("syncPolicy") or {}).get("syncOptions") or []}}}))' "$user" <<<"$json")" || return 1
  kubectl --request-timeout=20s -n "$(engine_namespace)" patch applications.argoproj.io "$name" --type merge \
    -p "$request" >/dev/null || return 1
  while :; do
    read -r who started phase <<<"$(_argo_apps "$name" -o "jsonpath={$op.operation.initiatedBy.username} {$op.startedAt} {$op.phase}" || true)" || true
    if [[ "$who" == "$user" && -n "$started" && "$started" != "$before" ]]; then
      case "$phase" in
        Succeeded) return 0 ;;
        Failed|Error) echo "engine_sync $name: $phase" >&2; return 1 ;;
      esac
    fi
    (( SECONDS < deadline )) || { echo "engine_sync $name: not finished after $2s" >&2; return 1; }
    sleep 5
  done
}

# engine_modules: the keelson.io/module label of every Keelson Application, one per line.
engine_modules() {
  _argo_apps "${_ARGO_KEELSON[@]}" -o jsonpath='{range .items[*]}{.metadata.labels.keelson\.io/module}{"\n"}{end}'
}

# engine_objects_json: every Keelson Application, as a JSON list (the upgrade snapshot).
engine_objects_json() { _argo_apps "${_ARGO_KEELSON[@]}" -o json; }
# engine_module_namespaces <module>: the destination namespace of each of the module's Applications, on one line.
engine_module_namespaces() { _argo_apps -l "keelson.io/module=$1" -o jsonpath='{.items[*].spec.destination.namespace}'; }

# engine_ordered: true when the engine orders this install, so every pod starts after istiod.
# Under ArgoCD a helm install is not: sync waves do nothing between its Applications. A root Application is.
engine_ordered() { [[ "${E2E_INSTALL:-}" != helm ]]; }

# engine_module_patches <module>: the kustomize patches the engine applies to the module, as a JSON
# list of {target, patch}. Fails when the module is not installed.
engine_module_patches() {
  local json
  json="$(_argo_apps -l "keelson.io/module=$1" -o json)" || return 1
  py -c 'import json, sys
apps = json.load(sys.stdin)["items"]
if not apps:
    sys.exit(f"engine_module_patches: no Application has the label keelson.io/module={sys.argv[1]}")
out = []
for a in apps:
    spec = a.get("spec") or {}
    for s in [spec.get("source") or {}] + (spec.get("sources") or []):
        out += (s.get("kustomize") or {}).get("patches") or []
print(json.dumps(out))' "$1" <<<"$json"
}

# engine_root_values: the values of a root install (the root Application keelson-root), as JSON.
# Fails when there is none. A helm install keeps its values in the release instead.
engine_root_values() {
  local json
  json="$(kubectl -n "$(engine_namespace)" get applications.argoproj.io keelson-root -o json)" || return 1
  py -c 'import json, sys
spec = json.load(sys.stdin).get("spec") or {}
print(json.dumps(((spec.get("source") or {}).get("helm") or {}).get("valuesObject") or {}))' <<<"$json"
}

# engine_info_check: every Application shows its Docs, Troubleshooting and Stability rows (#214).
engine_info_check() {
  _argo_apps "${_ARGO_KEELSON[@]}" -o json | py "$E2E_ROOT/tests/e2e/lib/app_info.py"
}

# engine_order_check: no Application in wave N may start its first deploy before every Application
# in a lower wave has finished its first deploy. Uses the history entry with the lowest id, so a
# later self-heal sync cannot cause a false failure. Prints a table, then fails on any violation.
engine_order_check() {
  if ! engine_ordered; then echo "not applicable: only a root Application orders the install by sync wave"; return 0; fi
  local json
  json="$(_argo_apps "${_ARGO_KEELSON[@]}" -o json)" || fail "could not read the Applications for the wave-order check"
  py "$E2E_ROOT/tests/e2e/lib/wave_order.py" <<<"$json" || fail "sync-wave order is not respected (see the table above)"
  log "Sync-wave order holds for every wave pair"
}

# engine_register_registry: let the engine pull from the e2e registry (E2E_REG_REPO, lib/root-app.sh).
# A test-only repository Secret: ArgoCD reads the in-cluster registry over plain HTTP.
engine_register_registry() {
  kubectl apply -f - >/dev/null <<EOS || fail "could not create the e2e registry repository Secret"
apiVersion: v1
kind: Secret
metadata:
  name: e2e-registry-repo
  namespace: $(engine_namespace)
  labels:
    argocd.argoproj.io/secret-type: repository
stringData:
  type: helm
  name: e2e-registry
  url: $E2E_REG_REPO
  enableOCI: "true"
  insecureOCIForceHttp: "true"
EOS
}

# engine_self_source_args: the helm arguments that point component Applications (ADR 0004) at the
# chart e2e_registry_push pushed, one argument per line.
engine_self_source_args() {
  printf '%s\n' --set "keelson.selfSource.repoURL=$E2E_REG_REPO" --set "keelson.selfSource.targetRevision=$E2E_CHART_VERSION"
}

# engine_settle: after an upgrade (tests/e2e/upgrade.sh), wait until ArgoCD works on the new chart,
# so the ready wait can't pass on the old release's status. One budget, E2E_SETTLE_TIMEOUT (default 20m).
# _argo_wait_until <what> <command...>: rerun the command every 10s until it prints nothing.
_argo_wait_until() {
  local what="$1" out
  shift
  while out="$("$@" 2>&1)"; [[ -n "$out" ]]; do
    (( SECONDS < settle_deadline )) || fail "settle: no $what after $E2E_SETTLE_TIMEOUT; still: $out"
    sleep 10
  done
  log "settle: $what"
}
_argo_root_pending() {   # the root Application synced the new chart, and the sync succeeded
  local got
  got="$(_argo_apps keelson-root \
    -o jsonpath='{.status.sync.revision}/{.status.operationState.phase}/{.status.operationState.syncResult.revision}')"
  [[ "$got" == "$E2E_CHART_VERSION/Succeeded/$E2E_CHART_VERSION" ]] || echo "keelson-root revision/phase/synced: $got"
}
_argo_components_pending() {   # Keelson components pull the new chart
  _argo_apps "${_ARGO_KEELSON[@]}" -o jsonpath='{range .items[*]}{.metadata.name} {.spec.source.repoURL} {.spec.source.targetRevision}{"\n"}{end}' \
    | awk -v repo="$E2E_REG_REPO" -v ver="$E2E_CHART_VERSION" '$2 == repo && $3 != ver {printf "%s=%s ", $1, $3}'
}
_argo_refresh_pending() {   # ArgoCD removes the refresh annotation once it has compared the Application again
  _argo_apps "${_ARGO_KEELSON[@]}" -o json | py -c 'import json, sys
print(" ".join(a["metadata"]["name"] for a in json.load(sys.stdin)["items"]
               if "argocd.argoproj.io/refresh" in (a["metadata"].get("annotations") or {})))'
}
engine_settle() {
  E2E_SETTLE_TIMEOUT="${E2E_SETTLE_TIMEOUT:-20m}"
  [[ "$E2E_SETTLE_TIMEOUT" =~ ^([0-9]+)m$ ]] || fail "E2E_SETTLE_TIMEOUT '$E2E_SETTLE_TIMEOUT' is not minutes, like 20m"
  settle_deadline=$(( SECONDS + BASH_REMATCH[1] * 60 ))
  if [[ "$E2E_INSTALL" == root-app ]]; then
    _argo_wait_until "keelson-root sync of chart $E2E_CHART_VERSION" _argo_root_pending
  fi
  if [[ -n "${E2E_CHART_VERSION:-}" ]]; then
    _argo_wait_until "component Applications on chart $E2E_CHART_VERSION" _argo_components_pending
  fi
  kubectl --request-timeout=20s -n "$(engine_namespace)" annotate applications.argoproj.io "${_ARGO_KEELSON[@]}" \
    argocd.argoproj.io/refresh=normal --overwrite >/dev/null || fail "could not ask ArgoCD to refresh the Applications"
  _argo_wait_until "refresh of every Keelson Application" _argo_refresh_pending
}

# engine_diagnostics <dir> [name...]: write the Applications (all Keelson ones, or the named ones)
# and the controller log into <dir>, best effort. Prints the Application table.
engine_diagnostics() {
  local dir="$1"; shift
  local -a sel=("${_ARGO_KEELSON[@]}")
  if (( $# )); then sel=("$@"); fi
  _argo_apps "${sel[@]}" -o wide >"$dir/applications.txt" 2>&1 || true
  _argo_apps "${sel[@]}" -o yaml >"$dir/applications.yaml" 2>&1 || true
  kubectl --request-timeout=20s -n "$(engine_namespace)" logs statefulset/argocd-application-controller --tail=500 \
    >"$dir/argocd-application-controller.log" 2>&1 || true
  cat "$dir/applications.txt"
}
