#!/usr/bin/env bash
# The Flux side of the engine interface (#391, ADR 0012). Sourced by lib/engine.sh; don't run it.
# This file is the only one that reads Flux Kustomizations and HelmReleases.
# Needs: log, fail, py, E2E_ROOT. engine_install and engine_expected also need RELEASE, CHART,
# SCENARIO and E2E_INSTALL from run.sh.
_FLUX_KEELSON=(-l app.kubernetes.io/part-of=keelson)
_FLUX_KS=kustomizations.kustomize.toolkit.fluxcd.io
_FLUX_HR=helmreleases.helm.toolkit.fluxcd.io
_FLUX_SOURCES=gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io
_FLUX_CONTROLLERS=(source-controller kustomize-controller helm-controller)
_flux_k() { kubectl --request-timeout=20s -n "$(engine_namespace)" "$@"; }
# _flux_get [kubectl get args...]: Kustomizations and HelmReleases together. kubectl takes no object
# name with two kinds, so a read by name lists both kinds and _flux_py picks the object.
_flux_get() { _flux_k get "$_FLUX_KS,$_FLUX_HR" "$@"; }

# _flux_py <command> [args...]: the Python part. Reads a `kubectl get -o json` list on stdin.
#   status [name]             the lines of engine_status
#   patches <module>          the JSON of engine_module_patches
#   mark <name>               "<kind> <busy|idle> <mark> <detail>". The mark names the newest
#                             status.history entry and changes whenever a reconcile gets as far as an
#                             apply. busy: a reconcile is running now. detail: as in engine_status.
#   synced <name> <request> <mark>   "done", "wait <why>" or "failed <why>" for engine_sync
#   on <spec|status> <chart version> <chart url> <upstream tag>   what is not yet on that release, on one
#                             line; nothing when all is. The list on stdin also has the sources. spec: both
#                             sources exist, every Keelson object reads them, no other Keelson source is left.
#                             status: also every source and object is Ready, and every Kustomization has
#                             applied "<upstream tag>@..." and every HelmRelease chart "<chart version>+...".
# shellcheck disable=SC2016  # Python, not shell
_FLUX_PY='import json, sys
cmd, args = sys.argv[1], sys.argv[2:]
everything = json.load(sys.stdin).get("items") or []
items = [o for o in everything if o.get("kind") in ("Kustomization", "HelmRelease")]

def cond(o, kind):
    return next((c for c in (o.get("status") or {}).get("conditions") or [] if c.get("type") == kind), {})

def state(o):
    st, ready = o.get("status") or {}, cond(o, "Ready")
    stale = st.get("observedGeneration") != o["metadata"].get("generation")
    detail = ready.get("status", "Unknown") + "/" + ready.get("reason", "NoStatus") + ("/stale-generation" if stale else "")
    if ready.get("status") == "True" and not stale:
        return "ready", detail
    if cond(o, "Stalled").get("status") == "True":
        return "failed", detail + "/Stalled"
    failed = ready.get("status") == "False" and ready.get("reason", "").endswith("Failed") and not stale
    return ("failed" if failed else "progress"), detail

def one(name):
    found = [o for o in items if o["metadata"]["name"] == name]
    if len(found) != 1:
        sys.exit(f"{name}: " + ("not found" if not found else "both a Kustomization and a HelmRelease have this name"))
    return found[0]

def mark(o):
    # kustomize-controller writes an entry after each apply, failed or not, and none when a dependency
    # was not ready. helm-controller adds a release version for each Helm action.
    hist = (o.get("status") or {}).get("history") or []
    if not hist:
        return "none"
    if o["kind"] == "HelmRelease":
        h = max(hist, key=lambda h: h.get("version", 0))
        return str(h.get("version")) + "/" + str(h.get("status"))
    h = max(hist, key=lambda h: h.get("lastReconciled", ""))
    return "/".join(str(h.get(k)) for k in ("digest", "lastReconciled", "totalReconciliations", "lastReconciledStatus"))

if cmd == "status":
    for o in sorted([one(args[0])] if args else items, key=lambda o: (o["metadata"]["name"], o["kind"])):
        st, labels = o.get("status") or {}, o["metadata"].get("labels") or {}
        revision = st.get("lastAppliedRevision") or st.get("lastAttemptedRevision") or "-"
        print(o["metadata"]["name"], labels.get("keelson.io/module", "-"), state(o)[0], revision, state(o)[1])
elif cmd == "patches":
    if not items:
        sys.exit(f"engine_module_patches: no Kustomization or HelmRelease has the label keelson.io/module={args[0]}")
    print(json.dumps([p for o in items if o["kind"] == "Kustomization" for p in (o.get("spec") or {}).get("patches") or []]))
elif cmd == "mark":
    o = one(args[0])
    # ProgressingWithRetry: the last try failed and the controller waits for the next one. Nothing runs.
    rec = cond(o, "Reconciling")
    busy = rec.get("status") == "True" and rec.get("reason") != "ProgressingWithRetry"
    print(o["kind"], "busy" if busy else "idle", mark(o), state(o)[1])
elif cmd == "synced":
    o, request, before = one(args[0]), args[1], args[2]
    now, detail = state(o)
    if (o.get("status") or {}).get("lastHandledReconcileAt") != request:
        print("wait the controller has not handled the request")
    elif mark(o) == before:   # handled without an apply: a dependency was not ready, or nothing ran yet
        print(f"wait the request was handled, but nothing was applied ({detail})")
    elif now == "ready":
        print("done")
    else:
        print(("failed " if now == "failed" else "wait applied, but not Ready: ") + detail)
elif cmd == "on":
    mode, version, url, tag = args
    want = {"GitRepository": lambda s: (s.get("ref") or {}).get("tag") == tag,
            "OCIRepository": lambda s: s.get("url") == url and (s.get("ref") or {}).get("tag") == version}
    names = {o["metadata"]["name"] for o in everything if want.get(o["kind"], lambda s: False)(o.get("spec") or {})}
    out = [f"no {kind} of this release" for kind in want
           if not any(o["kind"] == kind and o["metadata"]["name"] in names for o in everything)]
    out += [] if items else ["no Kustomization or HelmRelease"]
    for o in everything:
        name, spec, st = o["kind"] + "/" + o["metadata"]["name"], o.get("spec") or {}, o.get("status") or {}
        if o["kind"] in want and o["metadata"]["name"] not in names:
            out.append(name + " is still there")
            continue
        reads = (spec.get("sourceRef") or spec.get("chartRef") or {}).get("name")
        revision = {"Kustomization": (st.get("lastAppliedRevision", ""), tag + "@"),
                    "HelmRelease": (st.get("lastAttemptedRevision", ""), version + "+")}.get(o["kind"])
        if o["kind"] not in want and reads not in names:
            out.append(f"{name} reads {reads}")
        elif mode == "status" and state(o)[0] != "ready":
            out.append(name + "=" + state(o)[1])
        elif mode == "status" and revision and not revision[0].startswith(revision[1]):
            out.append(f"{name} has revision {revision[0] or None}")
    print(" ".join(out))
else:
    sys.exit(f"_flux_py: unknown command {cmd}")'
_flux_py() { py -c "$_FLUX_PY" "$@"; }

# engine_namespace [values file...]: the namespace of the Flux controllers, the Keelson release and
# its Flux objects. With files: gitops.flux.namespace, the last file that sets it wins (run.sh exports
# the answer as E2E_ENGINE_NS). Without: E2E_ENGINE_NS, else flux-system.
# shellcheck disable=SC2120  # run.sh passes the files
engine_namespace() {
  if (( $# == 0 )); then printf '%s\n' "${E2E_ENGINE_NS:-flux-system}"; return 0; fi
  py -c 'import sys, yaml
ns = "flux-system"
for f in sys.argv[1:]:
    ns = (((yaml.safe_load(open(f)) or {}).get("gitops") or {}).get("flux") or {}).get("namespace", ns)
print(ns)' "$@"
}

# engine_preflight: the three controllers Keelson needs are Ready. Prints their versions: the
# release's install.yaml sets no Flux version label, so the label is shown only when it is there.
engine_preflight() {
  local ns json versions
  ns="$(engine_namespace)"
  json="$(_flux_k get deployment "${_FLUX_CONTROLLERS[@]}" -o json 2>/dev/null)" \
    || fail "Flux not found (no ${_FLUX_CONTROLLERS[*]} in namespace '$ns'); run 'KEELSON_ENGINE=flux make kind-up' (#384)"
  versions="$(py -c 'import json, sys
out, flux = [], set()
for d in json.load(sys.stdin)["items"]:
    name, st = d["metadata"]["name"], d.get("status") or {}
    if not st.get("readyReplicas") or st.get("observedGeneration") != d["metadata"].get("generation"):
        sys.exit(name + " is not Ready")
    flux.add((d["metadata"].get("labels") or {}).get("app.kubernetes.io/version", "version label not set"))
    out.append(name + " " + d["spec"]["template"]["spec"]["containers"][0]["image"].rsplit(":", 1)[-1])
print("Flux " + "/".join(sorted(flux)) + ": " + ", ".join(out))' <<<"$json" 2>&1)" \
    || fail "Flux is not ready in namespace '$ns': $versions"
  log "$versions"
}

# engine_install [helm args...]: install the chart under test with engine flux, the E2E_INSTALL way:
# a helm install, or the HelmRelease of docs/flux.md (helmrelease, #441).
engine_install() {
  [[ "$E2E_INSTALL" != root-app ]] || fail "E2E_INSTALL=root-app is not supported yet with E2E_ENGINE=flux; use helm or helmrelease"
  if [[ "$E2E_INSTALL" == helmrelease ]]; then _flux_parent_install "$@"; return; fi
  helm upgrade --install "$RELEASE" "$CHART" -n "$(engine_namespace)" -f "$SCENARIO" "$@" --set gitops.engine=flux >/dev/null
}

# _flux_parent_install: push the chart under test and apply the example of docs/flux.md, as
# lib/engine_flux_parent.py changes it for the e2e registry: url, ref.tag, insecure and values. The
# values are the scenario plus keelson.selfSource.repoURL and insecure. targetRevision stays empty,
# as a user leaves it. Returns when the HelmRelease is Ready and the Helm release exists. With
# disableWait that means: applied. run.sh then waits for the Keelson objects.
# E2E_PARENT_READY_S: how long to wait for the HelmRelease, in seconds (default 600).
_flux_parent_install() {
  local ns objs wait_s="${E2E_PARENT_READY_S:-600}"
  ns="$(engine_namespace)"
  (( $# == 0 )) || fail "E2E_INSTALL=helmrelease takes no extra helm arguments, got: $*"
  e2e_registry_push
  objs="$(py "$E2E_ROOT/tests/e2e/lib/engine_flux_parent.py" e2e "$E2E_ROOT/docs/flux.md" "$SCENARIO" "$E2E_REG_REPO" "$E2E_CHART_VERSION" "$ns")" \
    || fail "could not build the HelmRelease from the example in docs/flux.md"
  log "Applying the example of docs/flux.md. Changed for the e2e registry: url, ref.tag, insecure, values"
  sed 's/^/  /' <<<"$objs"
  kubectl apply -f - <<<"$objs" >/dev/null || fail "could not apply the OCIRepository and the HelmRelease $RELEASE"
  if ! engine_ready "$RELEASE" "$wait_s"; then
    _flux_k get "$_FLUX_HR" "$RELEASE" -o jsonpath='{range .status.conditions[*]}{.type}={.status}/{.reason}: {.message}{"\n"}{end}' >&2 || true
    fail "the HelmRelease $RELEASE in namespace '$ns' is not Ready after ${wait_s}s (conditions above)"
  fi
  helm status "$RELEASE" -n "$ns" >/dev/null || fail "the HelmRelease $RELEASE is Ready, but there is no Helm release $RELEASE in namespace '$ns'"
  log "The HelmRelease $RELEASE is Ready and the Helm release $RELEASE exists"
}

# engine_expected: how many objects engine_status must list once all are there: the Kustomizations
# and HelmReleases of the release that have the Keelson label.
engine_expected() {
  local manifest
  manifest="$(helm get manifest "$RELEASE" -n "$(engine_namespace)")" || return 1
  py -c 'import sys, yaml
print(sum(1 for d in yaml.safe_load_all(sys.stdin) if isinstance(d, dict)
          and d.get("kind") in ("Kustomization", "HelmRelease") and ".toolkit.fluxcd.io/" in d.get("apiVersion", "")
          and ((d.get("metadata") or {}).get("labels") or {}).get("app.kubernetes.io/part-of") == "keelson"))' <<<"$manifest"
}

# engine_status [name]: one line per Keelson Kustomization and HelmRelease, or only <name>: "name
# module state revision detail", sorted by name. state: ready (Ready is True for the current
# generation), failed (Stalled, or Ready is False with a reason that ends in Failed) or progress.
# detail: <Ready status>/<reason>, with /stale-generation when the controller has not seen the
# current generation. module and revision are "-" when unknown.
# Fails when the API server does not answer or <name> does not exist.
engine_status() {
  local json
  if (( $# )); then json="$(_flux_get -o json)" || return 1
  else json="$(_flux_get "${_FLUX_KEELSON[@]}" -o json)" || return 1; fi
  _flux_py status "$@" <<<"$json"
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

# _flux_request_id: a new value for the reconcile request. Any text that differs from the last one works.
_flux_request_id() { printf '%s-%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$RANDOM"; }

# engine_sync <name> <seconds>: ask for a reconcile of <name> now, and return when this request was
# handled, something was applied for it, and <name> is Ready: 0 then, 1 when the apply failed or
# nothing of this happened in time.
# - status.lastHandledReconcileAt alone proves nothing: the controller also sets it when a
#   dependency was not ready and it applied nothing. So the newest status.history entry must change too.
# - A HelmRelease in sync runs no Helm action on a plain request, so it also gets
#   reconcile.fluxcd.io/forceAt, which forces one upgrade.
# - The field manager is not kubectl's: a parent Kustomization removes what a manager named
#   kubectl* wrote to its children.
# It first waits for a reconcile that is running, so that one cannot be taken for this request. An
# object that waits for its next try after a failure (Reconciling with reason ProgressingWithRetry)
# is not running one.
engine_sync() {
  local name="$1" deadline=$((SECONDS + $2)) json kind busy before detail request res
  local -a annotations
  while :; do
    json="$(_flux_get -o json)" || return 1
    read -r kind busy before detail <<<"$(_flux_py mark "$name" <<<"$json" || echo FAILED)"
    [[ "$kind" != FAILED ]] || return 1
    [[ "$busy" == busy ]] || break
    (( SECONDS < deadline )) || { echo "engine_sync $name: an earlier reconcile was still running after $2s (Ready: $detail)" >&2; return 1; }
    sleep 5
  done
  request="$(_flux_request_id)"
  annotations=("reconcile.fluxcd.io/requestedAt=$request")
  if [[ "$kind" == HelmRelease ]]; then kind="$_FLUX_HR"; annotations+=("reconcile.fluxcd.io/forceAt=$request"); else kind="$_FLUX_KS"; fi
  _flux_k annotate "$kind" "$name" "${annotations[@]}" --overwrite --field-manager=keelson-e2e >/dev/null || return 1
  while :; do
    res="wait the API server does not answer"
    if json="$(_flux_get -o json 2>/dev/null)"; then res="$(_flux_py synced "$name" "$request" "$before" <<<"$json")" || return 1; fi
    case "$res" in
      done) return 0 ;;
      failed*) echo "engine_sync $name: ${res#failed }" >&2; return 1 ;;
    esac
    (( SECONDS < deadline )) || { echo "engine_sync $name: not finished after $2s: ${res#wait }" >&2; return 1; }
    sleep 5
  done
}

# engine_modules: the keelson.io/module label of the Keelson objects, each module once, one per line.
engine_modules() {
  local out
  out="$(_flux_get "${_FLUX_KEELSON[@]}" -o jsonpath='{range .items[*]}{.metadata.labels.keelson\.io/module}{"\n"}{end}')" || return 1
  awk 'NF && !seen[$0]++' <<<"$out"
}

# engine_ordered: true. Flux orders a plain helm install too (dependsOn), so every pod starts after
# istiod and a pod without a sidecar is a failure, not a restart.
engine_ordered() { return 0; }

# engine_module_patches <module>: spec.patches of the module's Kustomizations, as a JSON list of
# {target, patch}. Fails when the module is not installed.
engine_module_patches() {
  local json
  json="$(_flux_get -l "keelson.io/module=$1" -o json)" || return 1
  _flux_py patches "$1" <<<"$json"
}

# engine_root_values: there is no root install under Flux, so this fails. The values are in the release.
engine_root_values() { echo "engine_root_values: Flux has no root install; read the values of the release" >&2; return 1; }

engine_info_check() { echo "not applicable: Flux objects carry no info rows"; }

# engine_order_check: no object first succeeded before a dependsOn dependency did (lib/flux_order.py).
# Call it right after the wait: status.history keeps five entries.
engine_order_check() {
  local json
  json="$(_flux_get "${_FLUX_KEELSON[@]}" -o json)" || fail "could not read the Flux objects for the order check"
  py "$E2E_ROOT/tests/e2e/lib/flux_order.py" <<<"$json" || fail "dependsOn order is not respected (see the table above)"
  log "dependsOn order holds for every edge"
}

# engine_register_registry: nothing to do. Flux needs no repository Secret; the chart source reads
# the plain-HTTP e2e registry through keelson.selfSource.insecure (engine_self_source_args).
engine_register_registry() { :; }

# engine_self_source_args: the helm arguments that point component HelmReleases (ADR 0004) at the
# chart e2e_registry_push pushed, one argument per line.
engine_self_source_args() {
  printf '%s\n' --set "keelson.selfSource.repoURL=$E2E_REG_REPO" --set "keelson.selfSource.targetRevision=$E2E_CHART_VERSION" \
    --set keelson.selfSource.insecure=true
}

# engine_objects_json: every Keelson Kustomization, HelmRelease and source, as a JSON list.
engine_objects_json() { _flux_k get "$_FLUX_KS,$_FLUX_HR,$_FLUX_SOURCES" "${_FLUX_KEELSON[@]}" -o json; }
# engine_module_namespaces <module>: not there yet. Only the MLflow upgrade test asks, and it is not ported.
engine_module_namespaces() { echo "engine_module_namespaces is not supported yet with E2E_ENGINE=flux" >&2; return 1; }

# _flux_on <spec|status> [chart version] [chart url] [upstream tag]: `_flux_py on` for a release. The
# default is the chart under test: E2E_CHART_VERSION in E2E_REG_REPO, with the upstream tag of this commit.
_flux_on() {
  local json tag
  tag="${4:-$(sed -n 's/^  manifestsRef: *"\{0,1\}\([^" ]*\).*/\1/p' "$E2E_ROOT/charts/keelson/values.yaml")}"
  json="$(engine_objects_json)" || { echo "the API server does not answer"; return 0; }
  _flux_py on "$1" "${2:-${E2E_CHART_VERSION:?}}" "${3:-oci://${E2E_REG_REPO:?}/keelson}" "$tag" <<<"$json"
}

# engine_settle [chart version] [chart url] [upstream tag]: after `helm upgrade`, wait until the
# sources of that release exist, every Keelson object reads them and the sources of the other release
# are gone, so a Ready wait can't pass on the status of the other release. E2E_SETTLE_TIMEOUT (default 5m).
engine_settle() {
  local limit="${E2E_SETTLE_TIMEOUT:-5m}" deadline out
  [[ "$limit" =~ ^([0-9]+)m$ ]] || fail "E2E_SETTLE_TIMEOUT '$limit' is not minutes, like 5m"
  deadline=$(( SECONDS + BASH_REMATCH[1] * 60 ))
  while out="$(_flux_on spec "$@")" || out="the check itself failed"; [[ -n "$out" ]]; do
    (( SECONDS < deadline )) || fail "settle: the Flux objects are not on the release after $limit; still: $out"
    sleep 10
  done
  log "settle: every Keelson Flux object reads the sources of ${1:-$E2E_CHART_VERSION}"
}

# engine_converged [chart version] [chart url] [upstream tag]: true when the cluster runs that release:
# settled as above, everything Ready, and each object reports the revision of its source. If not, it
# prints what is missing. Flux only.
engine_converged() {
  local out
  out="$(_flux_on status "$@")" || return 1
  [[ -z "$out" ]] || { echo "$out"; return 1; }
}

# engine_diagnostics <dir> [name...]: write the Kustomizations and HelmReleases (all Keelson ones, or
# the named ones), the sources and the three controller logs into <dir>, best effort. Prints the
# object table. With E2E_INSTALL=helmrelease also the HelmRelease that installs Keelson.
engine_diagnostics() {
  local dir="$1" kind c; shift
  local -a sel=("${_FLUX_KEELSON[@]}")
  if (( $# )); then sel=("$@"); fi
  : >"$dir/flux-objects.txt"
  for kind in "$_FLUX_KS" "$_FLUX_HR"; do
    _flux_k get "$kind" "${sel[@]}" --ignore-not-found -o wide >>"$dir/flux-objects.txt" 2>&1 || true
    _flux_k get "$kind" "${sel[@]}" --ignore-not-found -o yaml >"$dir/${kind%%.*}.yaml" 2>&1 || true
  done
  _flux_k get gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io,helmcharts.source.toolkit.fluxcd.io \
    -o yaml >"$dir/flux-sources.yaml" 2>&1 || true
  for c in "${_FLUX_CONTROLLERS[@]}"; do
    _flux_k logs "deployment/$c" --tail=500 >"$dir/$c.log" 2>&1 || true
  done
  # The HelmRelease that installs Keelson has no Keelson label: the user owns it (#441).
  if [[ "${E2E_INSTALL:-}" == helmrelease ]]; then
    _flux_k get "$_FLUX_HR" "${RELEASE:-keelson}" --ignore-not-found -o yaml >"$dir/parent-helmrelease.yaml" 2>&1 || true
  fi
  cat "$dir/flux-objects.txt"
}
