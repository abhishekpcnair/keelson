#!/usr/bin/env bash
# Offline tests for tests/e2e/lib/engine_flux.sh (#391), with a stub kubectl and a stub helm that log
# their arguments. Needs no cluster. Run: tests/e2e/test_engine_flux.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
unset E2E_ENGINE_NS E2E_INSTALL
export E2E_ENGINE=flux
# shellcheck source=tests/e2e/lib.sh
source tests/e2e/lib.sh
# shellcheck source=tests/e2e/lib/root-app.sh
source tests/e2e/lib/root-app.sh
tmp=$(mktemp -d)
# shellcheck disable=SC2016  # expanded at exit, on purpose
on_exit 'rm -rf "$tmp"'
mkdir "$tmp/bin" "$tmp/diag"
export LOG="$tmp/calls.log" STUB_DIR="$tmp"
# stub kubectl: logs "kubectl <args>" and answers from $STUB_DIR. A read of the Flux objects gets the
# first file of objs.d (in name order) and drops it; the last file stays. So a test lines up the
# answers of a wait. With a label selector the stub keeps only the objects that have the label.
cat > "$tmp/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "kubectl $*" >>"$LOG"
[ -z "${STUB_FAIL:-}" ] || { echo "stub: the API server does not answer" >&2; exit 1; }
objs() {
  local f tmp; f="$(ls "$STUB_DIR"/objs.d/* | head -n 1)"
  tmp="$(cat "$f")"
  [ "$(ls "$STUB_DIR"/objs.d | wc -l)" -le 1 ] || rm "$f"
  [[ "$tmp" != *"no answer"* ]] || { echo "stub: the API server does not answer" >&2; exit 1; }
  python3 -c 'import json, sys
key, _, want = sys.argv[1].partition("=")
doc = json.loads(sys.argv[2])
if key:
    doc["items"] = [o for o in doc["items"] if (o["metadata"].get("labels") or {}).get(key) == want]
print(json.dumps(doc))' "${1:-}" "$tmp"
}
flux="kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io"
all="$*"
case "$*" in
  *"get deployment source-controller kustomize-controller helm-controller -o json") [ -e "$STUB_DIR/controllers.json" ] || exit 1; cat "$STUB_DIR/controllers.json" ;;
  *"get $flux -l "*" -o jsonpath="*) printf 'istio\n\ndashboard\nkeelson-profiles\nkeelson-profiles\n' ;;
  *"get $flux -l "*" -o json") sel="${all#* -l }"; objs "${sel%% *}" ;;
  *"get $flux -o json") objs ;;
  *"get $flux,gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson -o json") objs ;;
  *" annotate "*) : ;;
  "apply -f -") cat >"$STUB_DIR/applied.yaml" ;;
  *" get helmreleases.helm.toolkit.fluxcd.io keelson -o jsonpath="*) echo "Ready=False/InstallFailed: stub message" ;;
  *" get gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io,helmcharts.source.toolkit.fluxcd.io -o yaml") echo "sources" ;;
  *" get "*".toolkit.fluxcd.io "*" --ignore-not-found -o wide") echo "NAME READY (${all#* get })" ;;
  *" get "*".toolkit.fluxcd.io "*" --ignore-not-found -o yaml") echo "items" ;;
  *" logs deployment/"*) echo "controller log" ;;
  "apply -f "*/registry.yaml|"-n e2e-registry rollout status "*) : ;;
  "-n e2e-registry port-forward "*) exec sleep 60 ;;   # e2e_registry_push kills it
  *) echo "stub kubectl: unexpected args: $*" >&2; exit 2 ;;
esac
STUB
cat > "$tmp/bin/helm" <<'STUB'
#!/usr/bin/env bash
echo "helm $*" >>"$LOG"
case "$1 $2" in
  "get manifest") cat "$STUB_DIR/manifest.yaml" ;;
  "status keelson") [ -z "${STUB_NO_RELEASE:-}" ] || exit 1 ;;
esac
STUB
chmod +x "$tmp/bin/kubectl" "$tmp/bin/helm"
export PATH="$tmp/bin:$PATH"
sleep() { :; }   # the waits poll a stub

fails=0
# expect <name> <got> <want>
expect() {
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; fails=$((fails + 1)); fi
}
# rc <command...>: the exit code, output dropped. In a subshell, so a `fail` inside does not end the test.
rc() { local r=0; ( "$@" ) >/dev/null 2>&1 || r=$?; echo "$r"; }
last() { tail -n 1 "$LOG"; }
calls() { grep -c -- "$1" "$LOG" || true; }
# obj <kind> <name> <module or -> <Ready status>/<reason> [key=value...]: one Flux object as JSON. Keys:
#   gen=N observed=N   metadata.generation (1) and status.observedGeneration (1)
#   handled=<request>  status.lastHandledReconcileAt
#   hist=<n>           the newest history entry: reconcile number n, or Helm release version n
#   histstatus=<text>  its status (ReconciliationSucceeded, or deployed for a HelmRelease)
#   reconciling=<reason> stalled=1   the Reconciling condition (1: reason Progressing) and Stalled
obj() {
  python3 -c 'import json, sys
kind, name, module, ready = sys.argv[1:5]
o = dict(a.split("=", 1) for a in sys.argv[5:])
status, reason = ready.split("/")
conds = [{"type": "Ready", "status": status, "reason": reason}] if status != "-" else []
if o.get("reconciling"):
    conds.append({"type": "Reconciling", "status": "True", "reason": o["reconciling"].replace("1", "Progressing")})
if o.get("stalled"):
    conds.append({"type": "Stalled", "status": "True"})
st = {"conditions": conds, "observedGeneration": int(o.get("observed", 1))}
if "handled" in o:
    st["lastHandledReconcileAt"] = o["handled"]
if kind == "Kustomization":
    spec = {"patches": [{"target": {"name": name + "-config"}, "patch": "x"}]}
    st["lastAppliedRevision"] = "26.10.0@sha1:abc"
    if "hist" in o:
        st["history"] = [{"digest": "sha256:1", "firstReconciled": "2026-01-01T10:00:00Z", "lastReconciled": "2026-01-01T10:00:00Z",
                          "totalReconciliations": int(o["hist"]), "lastReconciledStatus": o.get("histstatus", "ReconciliationSucceeded")},
                         {"digest": "sha256:0", "firstReconciled": "2026-01-01T09:00:00Z", "lastReconciled": "2026-01-01T09:00:00Z",
                          "totalReconciliations": 9, "lastReconciledStatus": "HealthCheckFailed"}]
else:
    spec = {"postRenderers": [{"kustomize": {"patches": [{"patch": "not a module patch"}]}}]}
    st["lastAttemptedRevision"] = "0.6.0"
    if "hist" in o:
        st["history"] = [{"version": int(o["hist"]), "status": o.get("histstatus", "deployed")}, {"version": 0, "status": "superseded"}]
labels = {"app.kubernetes.io/part-of": "keelson"}
if module != "-":
    labels["keelson.io/module"] = module
print(json.dumps({"kind": kind, "metadata": {"name": name, "generation": int(o.get("gen", 1)), "labels": labels},
                  "spec": spec, "status": st if conds or len(o) else {}}))' "$@"
}
# answers <objects>...: each argument is one answer of the API server: objects as JSON, joined with
# commas, or "no answer" for a failed read. The last answer repeats.
answers() {
  rm -rf "$tmp/objs.d"; mkdir "$tmp/objs.d"
  local n=0 a
  for a in "$@"; do n=$((n + 1)); printf '{"items": [%s]}' "$a" >"$tmp/objs.d/$(printf '%03d' "$n").json"; done
}
join() { local IFS=,; echo "$*"; }

# engine.sh loads the Flux file
expect "E2E_ENGINE=flux loads the Flux adapter" "$(engine_info_check)" "not applicable: Flux objects carry no info rows"
expect "engine_ported: Flux refuses a script on the ArgoCD-only list" "$(rc engine_ported tests/e2e/katib.sh)" 1
expect "engine_ported: Flux runs a ported script" "$(rc engine_ported tests/e2e/dashboard.sh)" 0

# engine_namespace
expect "engine_namespace: default" "$(engine_namespace)" flux-system
expect "engine_namespace: E2E_ENGINE_NS wins" "$(E2E_ENGINE_NS=gitops engine_namespace)" gitops
printf 'gitops:\n  engine: flux\n  flux:\n    namespace: gitops\nargocd:\n  namespace: other\n' >"$tmp/scenario.yaml"
expect "engine_namespace: from the chart values" "$(engine_namespace charts/keelson/values.yaml tests/golden/kind-core/values.yaml)" flux-system
expect "engine_namespace: the scenario wins" "$(engine_namespace charts/keelson/values.yaml "$tmp/scenario.yaml")" gitops

# engine_preflight
controllers() {   # controllers <ready replicas of helm-controller> [version label]
  python3 -c 'import json, sys
def d(name, tag, ready):
    return {"metadata": {"name": name, "generation": 2, "labels": {"app.kubernetes.io/version": sys.argv[2]} if sys.argv[2] else {}},
            "spec": {"template": {"spec": {"containers": [{"image": "ghcr.io/fluxcd/" + name + ":" + tag}]}}},
            "status": {"readyReplicas": ready, "observedGeneration": 2}}
print(json.dumps({"items": [d("source-controller", "v1.10.3", 1), d("kustomize-controller", "v1.10.3", 1),
                            d("helm-controller", "v1.7.3", int(sys.argv[1]))]}))' "$1" "${2:-}" >"$tmp/controllers.json"
}
controllers 1
expect "engine_preflight: Ready, prints the versions" "$(engine_preflight)" \
  "==> Flux version label not set: source-controller v1.10.3, kustomize-controller v1.10.3, helm-controller v1.7.3"
expect "engine_preflight: the read" "$(last)" "kubectl --request-timeout=20s -n flux-system get deployment source-controller kustomize-controller helm-controller -o json"
controllers 1 v2.10.2
expect "engine_preflight: the Flux version label" "$(engine_preflight | cut -d: -f1)" "==> Flux v2.10.2"
controllers 0
expect "engine_preflight: a controller is not Ready" "$(engine_preflight 2>&1 || true)" \
  "e2e: FAIL: Flux is not ready in namespace 'flux-system': helm-controller is not Ready"
rm "$tmp/controllers.json"
expect "engine_preflight: no Flux" "$(engine_preflight 2>&1 || true)" \
  "e2e: FAIL: Flux not found (no source-controller kustomize-controller helm-controller in namespace 'flux-system'); run 'KEELSON_ENGINE=flux make kind-up' (#384)"

# engine_status, engine_ready, engine_modules
unlabelled='{"kind": "Kustomization", "metadata": {"name": "someone-elses", "generation": 1}, "status": {"observedGeneration": 1, "conditions": [{"type": "Ready", "status": "True", "reason": "ReconciliationSucceeded"}]}}'
all="$(join "$(obj Kustomization istio istio True/ReconciliationSucceeded)" \
  "$(obj Kustomization dashboard dashboard False/DependencyNotReady)" \
  "$(obj Kustomization dex dex False/HealthCheckFailed)" \
  "$(obj Kustomization pipelines pipelines True/ReconciliationSucceeded gen=3 observed=2)" \
  "$(obj Kustomization workspaces workspaces Unknown/Progressing reconciling=1)" \
  "$(obj HelmRelease keelson-profiles keelson-profiles True/UpgradeSucceeded)" \
  "$(obj HelmRelease keelson-tls keelson-tls False/InstallFailed stalled=1)" \
  "$(obj HelmRelease new - -/-)" "$unlabelled")"
answers "$all"
expect "engine_status: every Keelson object, both kinds" "$(engine_status)" "dashboard dashboard progress 26.10.0@sha1:abc False/DependencyNotReady
dex dex failed 26.10.0@sha1:abc False/HealthCheckFailed
istio istio ready 26.10.0@sha1:abc True/ReconciliationSucceeded
keelson-profiles keelson-profiles ready 0.6.0 True/UpgradeSucceeded
keelson-tls keelson-tls failed 0.6.0 False/InstallFailed/Stalled
new - progress - Unknown/NoStatus/stale-generation
pipelines pipelines progress 26.10.0@sha1:abc True/ReconciliationSucceeded/stale-generation
workspaces workspaces progress 26.10.0@sha1:abc Unknown/Progressing"
expect "engine_status: the read" "$(last)" \
  "kubectl --request-timeout=20s -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson -o json"
expect "engine_status: the API server does not answer" "$(STUB_FAIL=1 rc engine_status)" 1
expect "engine_status <name>: a HelmRelease" "$(engine_status keelson-tls)" "keelson-tls keelson-tls failed 0.6.0 False/InstallFailed/Stalled"
expect "engine_status <name>: no such object" "$(engine_status gone 2>&1 || true)" "gone: not found"
answers "$(join "$(obj Kustomization twin - True/ReconciliationSucceeded)" "$(obj HelmRelease twin - True/InstallSucceeded)")"
expect "engine_status <name>: one name on both kinds is an error" "$(engine_status twin 2>&1 || true)" \
  "twin: both a Kustomization and a HelmRelease have this name"
answers "$all"
expect "engine_ready: Ready" "$(rc engine_ready istio 0)" 0
expect "engine_ready: not Ready" "$(engine_ready dashboard 0 2>&1 || true)" \
  "engine_ready dashboard: not ready after 0s: dashboard dashboard progress 26.10.0@sha1:abc False/DependencyNotReady"
expect "engine_ready: Ready for a stale generation is not ready" "$(rc engine_ready pipelines 0)" 1
expect "engine_ready: no such object" "$(engine_ready gone 0 2>&1 || true)" "engine_ready gone: not ready after 0s: not found"
answers "$(obj Kustomization dex dex False/DependencyNotReady)" "$(obj Kustomization dex dex Unknown/Progressing)" "$(obj Kustomization dex dex True/ReconciliationSucceeded)"
expect "engine_ready: waits until Ready" "$(rc engine_ready dex 60)" 0
expect "engine_modules: each module once" "$(engine_modules | tr '\n' ' ')" "istio dashboard keelson-profiles "
expect "engine_modules: the API server does not answer" "$(STUB_FAIL=1 rc engine_modules)" 1
expect "engine_ordered: a helm install is ordered" "$(E2E_INSTALL=helm rc engine_ordered)" 0

# engine_sync. The request is "req". The object before it: reconcile number 4, an older request handled.
_flux_request_id() { echo req; }
# sync_case <kind> <answers after the first read...>: engine_sync's message and exit code.
sync_case() {
  local kind="$1" r=0; shift
  : >"$LOG"
  answers "${first:-$(obj "$kind" dashboard dashboard True/Ok handled=old hist=4)}" "$@"
  engine_sync dashboard "${SYNC_SECONDS:-60}" 2>&1 || r=$?
  echo "rc=$r"
}
ks() { obj Kustomization dashboard dashboard "$@"; }
hr() { obj HelmRelease dashboard dashboard "$@"; }
expect "engine_sync: handled, applied and Ready" \
  "$(sync_case Kustomization "$(ks Unknown/Progressing handled=old hist=4 reconciling=1)" "$(ks True/Ok handled=req hist=5)")" "rc=0"
expect "engine_sync: the request, with a field manager that is not kubectl's" "$(grep ' annotate ' "$LOG")" \
  "kubectl --request-timeout=20s -n flux-system annotate kustomizations.kustomize.toolkit.fluxcd.io dashboard reconcile.fluxcd.io/requestedAt=req --overwrite --field-manager=keelson-e2e"
expect "engine_sync: read before the request, and twice after it" "$(grep -n -- ' -o json$\| annotate ' "$LOG" | cut -d: -f1 | tr '\n' ' ')" "1 2 3 4 "
expect "engine_sync: a request that is not handled" "$(SYNC_SECONDS=0 sync_case Kustomization "$(ks True/Ok handled=old hist=5)")" \
  "engine_sync dashboard: not finished after 0s: the controller has not handled the request
rc=1"
expect "engine_sync: handled because a dependency was not ready, nothing applied" \
  "$(SYNC_SECONDS=0 sync_case Kustomization "$(ks False/DependencyNotReady handled=req hist=4)")" \
  "engine_sync dashboard: not finished after 0s: the request was handled, but nothing was applied (False/DependencyNotReady)
rc=1"
expect "engine_sync: handled and Ready, but nothing applied, is not a sync" \
  "$(SYNC_SECONDS=0 sync_case Kustomization "$(ks True/Ok handled=req hist=4)")" \
  "engine_sync dashboard: not finished after 0s: the request was handled, but nothing was applied (True/Ok)
rc=1"
expect "engine_sync: the dependency gets ready later, then the apply counts" \
  "$(sync_case Kustomization "$(ks False/DependencyNotReady handled=req hist=4)" "$(ks True/Ok handled=req hist=5)")" "rc=0"
expect "engine_sync: the apply failed" \
  "$(sync_case Kustomization "$(ks False/HealthCheckFailed handled=req hist=5 histstatus=HealthCheckFailed)")" \
  "engine_sync dashboard: False/HealthCheckFailed
rc=1"
expect "engine_sync: applied, but Ready for an older generation" \
  "$(SYNC_SECONDS=0 sync_case Kustomization "$(ks True/Ok handled=req hist=5 gen=2)")" \
  "engine_sync dashboard: not finished after 0s: applied, but not Ready: True/Ok/stale-generation
rc=1"
expect "engine_sync: the API server stops answering" "$(SYNC_SECONDS=0 sync_case Kustomization "no answer")" \
  "engine_sync dashboard: not finished after 0s: the API server does not answer
rc=1"
expect "engine_sync: a read that fails once is retried" "$(sync_case Kustomization "no answer" "$(ks True/Ok handled=req hist=5)")" "rc=0"
expect "engine_sync: no such object" "$(first="$(obj Kustomization dex dex True/Ok)" sync_case Kustomization)" "dashboard: not found
rc=1"
expect "engine_sync: then it sends no request" "$(calls ' annotate ')" 0
first="$(ks Unknown/Progressing handled=old hist=3 reconciling=1)"
expect "engine_sync: waits for a reconcile that is running; its apply does not count" \
  "$(SYNC_SECONDS=60 sync_case Kustomization "$(ks True/Ok handled=old hist=4)" "$(ks True/Ok handled=req hist=4)" "$(ks True/Ok handled=req hist=5)")" "rc=0"
expect "engine_sync: read until it is over, then annotated" "$(grep -n -- ' -o json$\| annotate ' "$LOG" | cut -d: -f1 | tr '\n' ' ')" "1 2 3 4 5 "
expect "engine_sync: an earlier reconcile never ends" "$(SYNC_SECONDS=0 sync_case Kustomization)" \
  "engine_sync dashboard: an earlier reconcile was still running after 0s (Ready: Unknown/Progressing)
rc=1"
expect "engine_sync: then it sends no request" "$(calls ' annotate ')" 0
# After a failed try the controller keeps Reconciling True with reason ProgressingWithRetry until the
# next try. Nothing runs then, so the request goes out at once.
first="$(ks False/HealthCheckFailed handled=old hist=4 histstatus=HealthCheckFailed reconciling=ProgressingWithRetry)"
expect "engine_sync: an object that waits for its retry is idle" \
  "$(SYNC_SECONDS=0 sync_case Kustomization "$(ks True/Ok handled=req hist=5)")" "rc=0"
expect "engine_sync: so the request is sent after one read" "$(grep -n -- ' -o json$\| annotate ' "$LOG" | cut -d: -f1 | tr '\n' ' ')" "1 2 3 "
unset first
expect "engine_sync: a HelmRelease gets a new release version" \
  "$(sync_case HelmRelease "$(hr True/Ok handled=req hist=4)" "$(hr True/UpgradeSucceeded handled=req hist=5)")" "rc=0"
expect "engine_sync: a HelmRelease is forced, or Helm would do nothing" "$(grep ' annotate ' "$LOG")" \
  "kubectl --request-timeout=20s -n flux-system annotate helmreleases.helm.toolkit.fluxcd.io dashboard reconcile.fluxcd.io/requestedAt=req reconcile.fluxcd.io/forceAt=req --overwrite --field-manager=keelson-e2e"
expect "engine_sync: a HelmRelease upgrade that failed" \
  "$(sync_case HelmRelease "$(hr False/UpgradeFailed handled=req hist=5 histstatus=failed)")" \
  "engine_sync dashboard: False/UpgradeFailed
rc=1"

# engine_module_patches, engine_root_values, engine_settle
answers "$all"
expect "engine_module_patches" "$(engine_module_patches dashboard)" '[{"target": {"name": "dashboard-config"}, "patch": "x"}]'
expect "engine_module_patches: the read" "$(last)" \
  "kubectl --request-timeout=20s -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -l keelson.io/module=dashboard -o json"
expect "engine_module_patches: a module of HelmReleases has none" "$(engine_module_patches keelson-profiles)" '[]'
expect "engine_module_patches: module not installed" "$(engine_module_patches spark 2>&1 || true)" \
  "engine_module_patches: no Kustomization or HelmRelease has the label keelson.io/module=spark"
expect "engine_root_values: Flux has no root install" "$(rc engine_root_values)" 1
expect "engine_module_namespaces: not supported yet" "$(rc engine_module_namespaces mlflow)" 1

# engine_settle, engine_converged, engine_objects_json (#448): a release is its two sources and what reads them
rel() {   # rel <upstream tag> <chart version> <revision of Kustomization dex> <the source dex reads>: one answer
  python3 -c 'import json, sys
tag, chart, rev, reads = sys.argv[1:]
def o(kind, name, spec, **st):
    ready = {"observedGeneration": 1, "conditions": [{"type": "Ready", "status": "True", "reason": "ok"}]}
    return json.dumps({"kind": kind, "metadata": {"name": name, "generation": 1}, "spec": spec, "status": {**ready, **st}})
print(",".join([o("GitRepository", "up-" + tag, {"ref": {"tag": tag}}),
                o("OCIRepository", "chart-" + chart, {"url": "oci://reg/keelson", "ref": {"tag": chart}}),
                o("Kustomization", "dex", {"sourceRef": {"name": reads}}, lastAppliedRevision=rev),
                o("HelmRelease", "keelson-profiles", {"chartRef": {"name": "chart-" + chart}}, lastAttemptedRevision=chart + "+abc")]))' "$@"
}
new=(0.6.1 oci://reg/keelson 26.10.0)
old="$(rel 26.10.0-rc1 0.6.0 26.10.0-rc1@sha1:a up-26.10.0-rc1)"
answers "$old" "$(rel 26.10.0 0.6.1 26.10.0-rc1@sha1:a up-26.10.0)"
expect "engine_settle: waits until every object reads the sources of the release" "$(engine_settle "${new[@]}")" \
  "==> settle: every Keelson Flux object reads the sources of 0.6.1"
expect "engine_objects_json: the read" "$(last)" \
  "kubectl --request-timeout=20s -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io,gitrepositories.source.toolkit.fluxcd.io,ocirepositories.source.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson -o json"
expect "engine_converged: Ready, but on the revision of the other release" "$(engine_converged "${new[@]}"; echo "rc=$?")" \
  "Kustomization/dex has revision 26.10.0-rc1@sha1:a
rc=1"
answers "$old"
expect "engine_settle: the other release is still there" "$(E2E_SETTLE_TIMEOUT=0m engine_settle "${new[@]}" 2>&1 || true)" \
  "e2e: FAIL: settle: the Flux objects are not on the release after 0m; still: no GitRepository of this release no OCIRepository of this release GitRepository/up-26.10.0-rc1 is still there OCIRepository/chart-0.6.0 is still there Kustomization/dex reads up-26.10.0-rc1 HelmRelease/keelson-profiles reads chart-0.6.0"
expect "engine_settle: a check that crashes (no chart version) does not pass" "$(unset E2E_CHART_VERSION; E2E_SETTLE_TIMEOUT=0m engine_settle 2>&1 | tail -n 1)" \
  "e2e: FAIL: settle: the Flux objects are not on the release after 0m; still: the check itself failed"
answers "$(rel 26.10.0 0.6.1 26.10.0@sha1:b up-26.10.0)"
expect "engine_converged: the chart under test and this commit's upstream tag by default" \
  "$(E2E_CHART_VERSION=0.6.1 E2E_REG_REPO=reg engine_converged; echo "rc=$?")" "rc=0"
answers "$(rel 26.10.0 0.6.1 26.10.0@sha1:b up-26.10.0),$(obj Kustomization istio istio False/HealthCheckFailed)"
expect "engine_converged: an object that is not Ready, and reads no source of the release" \
  "$(engine_converged "${new[@]}")" "Kustomization/istio reads None"

# engine_order_check runs lib/flux_order.py on the live Keelson objects
order() {   # order <minute istio first succeeded> <minute dex first succeeded>
  python3 -c 'import json, sys
def k(name, minute, after):
    return {"kind": "Kustomization", "metadata": {"name": name, "namespace": "flux-system", "labels": {"app.kubernetes.io/part-of": "keelson"}},
            "spec": {"dependsOn": [{"name": n} for n in after]},
            "status": {"history": [{"firstReconciled": f"2026-01-01T10:0{minute}:00Z", "lastReconciledStatus": "ReconciliationSucceeded"}]}}
print(json.dumps(k("istio", sys.argv[1], [])) + "," + json.dumps(k("dex", sys.argv[2], ["istio"])))' "$@"
}
answers "$(order 1 3)"
expect "engine_order_check: in order" "$(engine_order_check | tail -n 2)" "checked 1 dependsOn edge(s)
==> dependsOn order holds for every edge"
answers "$(order 4 3)"
expect "engine_order_check: a dependent succeeded first" "$(engine_order_check 2>&1 | tail -n 3)" \
  "ORDER FAIL: Kustomization/dex first succeeded at 10:03:00, before its dependency Kustomization/istio (10:04:00)
checked 1 dependsOn edge(s)
e2e: FAIL: dependsOn order is not respected (see the table above)"
answers "$all"
expect "engine_order_check: no edge is a failure" "$(rc engine_order_check)" 1

# engine_register_registry, engine_self_source_args, engine_install, engine_expected
E2E_CHART_VERSION=0.6.0-e2e.1.gabc RELEASE=keelson CHART=charts/keelson SCENARIO=tests/golden/profiles/values.yaml
: >"$LOG"
engine_register_registry
expect "engine_register_registry: does nothing" "$(wc -l <"$LOG" | tr -d ' ')" 0
# shellcheck disable=SC2329  # e2e_registry_push calls curl
expect "e2e_registry_push: ends well" "$(curl() { :; }; E2E_CACHE="$tmp/cache" rc e2e_registry_push)" 0
expect "e2e_registry_push: applies only the registry, no ArgoCD Secret" "$(grep -c '^kubectl apply' "$LOG") $(grep '^kubectl apply' "$LOG")" \
  "1 kubectl apply -f $E2E_ROOT/tests/e2e/registry.yaml"
expect "engine_self_source_args" "$(engine_self_source_args | tr '\n' ' ')" \
  "--set keelson.selfSource.repoURL=$E2E_REG_REPO --set keelson.selfSource.targetRevision=0.6.0-e2e.1.gabc --set keelson.selfSource.insecure=true "
# The helm call of a component scope (MODULES=profiles), built as run.sh builds it.
: >"$LOG"
mapfile -t self_source < <(engine_self_source_args)
E2E_INSTALL=helm engine_install "${self_source[@]}" --set extra=1
expect "engine_install: helm arguments of scope profiles" "$(last)" \
  "helm upgrade --install keelson charts/keelson -n flux-system -f tests/golden/profiles/values.yaml --set keelson.selfSource.repoURL=registry.e2e-registry.svc:5000/charts --set keelson.selfSource.targetRevision=0.6.0-e2e.1.gabc --set keelson.selfSource.insecure=true --set extra=1 --set gitops.engine=flux"
expect "engine_install: no kubectl call, so no ArgoCD Secret" "$(calls '^kubectl')" 0
expect "engine_install: root-app is not supported yet" "$(E2E_INSTALL=root-app engine_install 2>&1 || true)" \
  "e2e: FAIL: E2E_INSTALL=root-app is not supported yet with E2E_ENGINE=flux; use helm or helmrelease"

# E2E_INSTALL=helmrelease (#441): push the chart, apply the example of docs/flux.md, wait for the HelmRelease.
SCENARIO="$E2E_ROOT/tests/golden/profiles/values.yaml"
# shellcheck disable=SC2329  # e2e_registry_push calls curl
hr_install() { ( curl() { :; }; export E2E_CACHE="$tmp/cache" E2E_INSTALL=helmrelease; engine_install "$@" ) 2>&1; }
answers "$(obj HelmRelease keelson - Unknown/Progressing),$all" "$(obj HelmRelease keelson - True/InstallSucceeded),$all"
: >"$LOG"
out="$(hr_install)"
expect "helmrelease: ends when the HelmRelease is Ready and the Helm release exists" "$(tail -n 1 <<<"$out")" \
  "==> The HelmRelease keelson is Ready and the Helm release keelson exists"
expect "helmrelease: pushes the chart, applies, waits, reads the release" \
  "$(grep -oE '^(helm (push|upgrade|status)|kubectl apply -f -$|kubectl .* get kustomizations[^ ]* -o json)' "$LOG" | awk '{print $1, $2}' | uniq | tr '\n' ' ')" \
  "helm push kubectl apply kubectl --request-timeout=20s helm status "
ver="$(sed -nE 's/^==> Pushed keelson (.*) to the e2e registry$/\1/p' <<<"$out")"
expect "helmrelease: applies the example, at the pushed chart" "$(grep -E '^(kind|  url|    tag|  insecure|  name): ' "$tmp/applied.yaml" | tr -s ' \n' ' ')" \
  "kind: OCIRepository name: keelson url: oci://$E2E_REG_REPO/keelson tag: $ver insecure: true kind: HelmRelease name: keelson "
expect "helmrelease: no targetRevision, as a user leaves it" "$(grep -c targetRevision "$tmp/applied.yaml" || true) $(grep -c "repoURL: $E2E_REG_REPO" "$tmp/applied.yaml")" "0 1"
expect "helmrelease: the log prints the applied objects" "$(grep -c '^  kind: HelmRelease$' <<<"$out")" 1
expect "helmrelease: no helm install" "$(calls '^helm upgrade')" 0
answers "$(obj HelmRelease keelson - False/InstallFailed),$all"
expect "helmrelease: not Ready in time fails with the conditions" "$(E2E_PARENT_READY_S=0 hr_install | tail -n 3)" \
  "engine_ready keelson: not ready after 0s: keelson - failed 0.6.0 False/InstallFailed
Ready=False/InstallFailed: stub message
e2e: FAIL: the HelmRelease keelson in namespace 'flux-system' is not Ready after 0s (conditions above)"
answers "$(obj HelmRelease keelson - True/InstallSucceeded),$all"
expect "helmrelease: Ready without a Helm release fails" "$(STUB_NO_RELEASE=1 hr_install | tail -n 1)" \
  "e2e: FAIL: the HelmRelease keelson is Ready, but there is no Helm release keelson in namespace 'flux-system'"
expect "helmrelease: extra helm arguments are refused" "$(hr_install --set extra=1 | tail -n 1)" \
  "e2e: FAIL: E2E_INSTALL=helmrelease takes no extra helm arguments, got: --set extra=1"
expect "helmrelease: another namespace is refused" "$(E2E_ENGINE_NS=gitops hr_install | tail -n 2 | cut -c1-200)" \
  "engine_flux_parent.py: the example is for namespace flux-system, the Flux controllers of this run are in gitops: another namespace is not tested
e2e: FAIL: could not build the HelmRelease from the example in docs/flux.md"
SCENARIO=tests/golden/profiles/values.yaml
cat >"$tmp/manifest.yaml" <<'YAML'
---
apiVersion: source.toolkit.fluxcd.io/v1
kind: GitRepository
metadata: {name: keelson-upstream-26-10-0, labels: {app.kubernetes.io/part-of: keelson}}
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata: {name: istio, labels: {app.kubernetes.io/part-of: keelson, keelson.io/module: istio}}
spec: {patches: [{patch: "kind: HelmRelease"}]}
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata: {name: keelson-profiles, labels: {app.kubernetes.io/part-of: keelson}}
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata: {name: not-keelson}
---
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
metadata: {name: a-kustomize-file, labels: {app.kubernetes.io/part-of: keelson}}
---
YAML
expect "engine_expected: labelled Kustomizations and HelmReleases of the release" "$(E2E_INSTALL=helm engine_expected --set extra=1)" 2
expect "engine_expected: reads the release" "$(last)" "helm get manifest keelson -n flux-system"

# engine_diagnostics
expect "engine_diagnostics: prints the table of both kinds" "$(engine_diagnostics "$tmp/diag")" \
  "NAME READY (kustomizations.kustomize.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson --ignore-not-found -o wide)
NAME READY (helmreleases.helm.toolkit.fluxcd.io -l app.kubernetes.io/part-of=keelson --ignore-not-found -o wide)"
expect "engine_diagnostics: files" "$(cd "$tmp/diag" && echo *)" \
  "flux-objects.txt flux-sources.yaml helm-controller.log helmreleases.yaml kustomizations.yaml kustomize-controller.log source-controller.log"
expect "engine_diagnostics: helmrelease mode adds the HelmRelease that installs Keelson" \
  "$(E2E_INSTALL=helmrelease engine_diagnostics "$tmp/diag" >/dev/null; cat "$tmp/diag/parent-helmrelease.yaml"; rm "$tmp/diag/parent-helmrelease.yaml"; grep -c 'get helmreleases.helm.toolkit.fluxcd.io keelson --ignore-not-found -o yaml' "$LOG")" "items
1"
expect "engine_diagnostics <names>" "$(engine_diagnostics "$tmp/diag" dex keelson-tls | head -n 1)" \
  "NAME READY (kustomizations.kustomize.toolkit.fluxcd.io dex keelson-tls --ignore-not-found -o wide)"

# engine_cli.sh, for Python tests
answers "$all"
expect "engine_cli.sh engine_status istio" "$(tests/e2e/lib/engine_cli.sh engine_status istio)" "istio istio ready 26.10.0@sha1:abc True/ReconciliationSucceeded"

if (( fails )); then echo "$fails test(s) failed" >&2; exit 1; fi
echo "all Flux engine tests passed"
